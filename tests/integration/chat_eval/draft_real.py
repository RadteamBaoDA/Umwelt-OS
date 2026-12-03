"""Draft real-data chat eval questions from a frozen collection snapshot, for owner review.

Usage: ``python -m tests.integration.chat_eval.draft_real <snapshot-dir> [--per-source 3] [--rpm 20]
[--matrix] [--extra edge_cases.csv]``.

It reads the live collection DB (``EVAL_COLLECT_DSN``) that ``snapshot_meta`` described and drafts
``--per-source`` questions for EVERY source with data from that source's own rows, plus cross-source
(multi_source, empty) sets. Aggregate figures must equal SQL-exact fact-sheet numbers
(``draft_facts``); other figures are validated against the sampled rows. It writes ``questions.csv``
(utf-8-sig, every row ``decision=accept``) and ``coverage.json``, and exits non-zero when a source
with data ends with no accepted question of its own. Nothing is graded here.

``--matrix`` drafts one question per fitting category for every source (``draft_matrix``) and also
exits non-zero when any planned (source, category) ends with none; ``--extra`` appends validated rows
from another CSV (ids deduplicated) so ``questions.csv`` is the matrix rows plus the hand-written ones.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import io
import json
import math
import os
import random
import re
import sys
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from tests.integration.chat_eval.draft_facts import (
    AGGREGATE_CATS,
    FactSheet,
    coverage_report,
    fact_reasons,
    load_fact_sheets,
    plan_quota,
    ranking_reasons,
    superlative_reasons,
)
from tests.integration.chat_eval.draft_matrix import (
    MATRIX_EMPTY,
    MATRIX_MULTI,
    merge_extra,
    plan_matrix,
    split_for,
)
from tests.integration.chat_eval.hybrid import mask_secrets
from tests.integration.chat_eval.judge import load_env_file
from tests.integration.chat_eval.pacing import StartPacer
from tests.integration.chat_eval.snapshot_meta import DEFAULT_DSN, TZ_NAME, source_key

REPO_ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = REPO_ROOT / ".env.e2e-real"
TIMEOUT_S = 120.0
SMALL_SOURCE_ROWS = 60  # a source with at most this many rows is shown whole
SOURCE_SAMPLE = 40  # rows shown for a larger source: newest first, then spread across days
NEWEST_FIRST = 10
EXCERPT_CHARS = 400  # row text shown to the model per row
RETRIES = 2  # extra model calls per batch when too few drafts survive validation
PREVIEW_CHARS = 300
REL_TOL = 0.005  # a drafted figure must sit within 0.5% of a sampled value
CSV_COLUMNS = (
    "decision",
    "id",
    "cat",
    "lang",
    "q",
    "gold_keys",
    "gold_obs",
    "gold_facts",
    "nums",
    "texts",
    "empty",
    "source_scope",
    "min_recall",
    "evidence_preview",
    "history",
    "split",
)

# Category hints go into the prompt verbatim (the number is a legacy base share, unused by the matrix).
CATEGORIES: dict[str, tuple[int, str]] = {
    "latest_value": (20, "the most recent value of one series; name the series and the time"),
    "range_aggregate": (20, "a min, max, average or count over a time window inside the rows"),
    "paraphrase": (20, "the same fact asked in different words than the row title"),
    "cross_lingual": (
        20,
        "alternate lang: Vietnamese questions over English rows and English over Vietnamese rows",
    ),
    "attribute_filter": (
        15,
        "filter on one attribute: quake magnitude, air-quality value or a fire detection",
    ),
    "multi_source": (
        15,
        "needs rows from two different sources (a comparison or a ranking across both); "
        "list both in source_scope",
    ),
    "ranking": (
        10,
        "top-3, highest or lowest of one ranked label named in a 'ranking' line of the fact sheet; "
        "gold rows are the listed ranked rows (shown in Rows), nums are their ranking values",
    ),
    "empty": (
        15,
        "no-data answers: a date before the first collection, or a symbol or provider "
        "absent from the rows; set empty=true and give no gold",
    ),
    "relative_time": (15, "relative time words (today, yesterday, last 3 days)"),
}


@dataclass(frozen=True)
class Draft:
    """One model-drafted question before validation. Gold fields name sampled row keys only."""

    cat: str
    lang: str
    q: str
    gold_keys: tuple[str, ...]
    gold_obs: tuple[str, ...]
    gold_facts: tuple[str, ...]
    nums: tuple[float, ...]
    texts: tuple[str, ...]
    empty: bool
    source_scope: tuple[str, ...]


@dataclass(frozen=True)
class Sample:
    """One collected row shown to the model: its gold key, stratum, evidence text and numbers.

    ``value`` is the observation's own numeric value (None for documents); aggregate figures are
    computed from it, not from every digit in the text.
    """

    key: str
    source_key: str
    day: str
    kind: str  # "doc" | "obs"
    text: str
    numbers: tuple[float, ...]
    value: float | None = None


def extract_numbers(text_value: str) -> tuple[float, ...]:
    """Every unsigned decimal in ``text_value`` as a float, in order (pure).

    Used to build the set of figures a drafted question may cite. Signs are dropped on purpose:
    the validator compares magnitudes, and sampled values are also stored with their sign.
    """
    return tuple(float(m) for m in re.findall(r"\d+(?:\.\d+)?", text_value))


def number_matches(value: float, numbers: Sequence[float], rel_tol: float = REL_TOL) -> bool:
    """True when ``value`` is within ``rel_tol`` (relative) of any sampled number (pure).

    A NaN value (an unparseable figure from the model) never matches.
    """
    return any(abs(value - n) <= rel_tol * abs(n) for n in numbers)


def aggregate_figures(rows: Sequence[Sample]) -> tuple[float, ...]:
    """Figures a correct aggregate answer may state over ``rows``: count, and min, max, sum, mean
    of their observation values when any row has one (pure).

    The count is the number of rows, whatever their kind. Rows without a value contribute nothing
    to min, max, sum or mean.
    """
    figures = [float(len(rows))]
    values = [s.value for s in rows if s.value is not None]
    if values:
        figures += [min(values), max(values), sum(values), sum(values) / len(values)]
    return tuple(figures)


def strip_question_numbers(draft: Draft) -> Draft:
    """``draft`` without the figures its own question text already contains (pure).

    A question such as "the last 3 days" puts a parameter in ``nums``; that is not a figure the
    answer states, so it is removed instead of failing the whole item.
    """
    asked = set(extract_numbers(draft.q))
    return replace(draft, nums=tuple(v for v in draft.nums if abs(v) not in asked))


VI_MARKS = frozenset("ăâđêôơưĂÂĐÊÔƠƯ")


def is_vietnamese(text_value: str) -> bool:
    """True when ``text_value`` carries a Vietnamese-only letter (pure).

    Detects the marks that never occur in English: the Vietnamese letters with horn, circumflex,
    breve or stroke, and the tone-marked letters in U+1EA0-U+1EF9. Plain acute or grave accents
    (also used in French) do not count, so a Vietnamese text with only those is missed.
    """
    return any(c in VI_MARKS or "Ạ" <= c <= "ỹ" for c in text_value)


def row_aliases(samples: Sequence[Sample]) -> dict[str, Sample]:
    """Short prompt labels ``R1``, ``R2``... for ``samples`` in order (pure).

    The model sees only these labels, never external ids: the LLM router redacts long digit runs,
    which corrupts real keys such as ``alternative_me/fng:<digits>``.
    """
    return {f"R{i}": s for i, s in enumerate(samples, start=1)}


def resolve_gold(draft: Draft, table: Mapping[str, Sample]) -> tuple[Draft, list[str]]:
    """``draft`` with gold aliases replaced by real row keys, plus one reason per unknown alias.

    An unknown alias is kept verbatim so the later key check also rejects it. Alias matching
    ignores case and surrounding spaces. Real keys are not accepted in place of aliases.
    """
    reasons: list[str] = []

    def mapped(aliases: tuple[str, ...]) -> tuple[str, ...]:
        out: list[str] = []
        for alias in aliases:
            sample = table.get(alias.strip().upper())
            if sample is None:
                reasons.append(f"unknown alias {alias!r}")
                out.append(alias)
            else:
                out.append(sample.key)
        return tuple(out)

    resolved = replace(draft, gold_keys=mapped(draft.gold_keys), gold_obs=mapped(draft.gold_obs))
    return resolved, reasons


def language_reasons(draft: Draft, gold_rows: Sequence[Sample]) -> list[str]:
    """Why a cross_lingual ``draft`` asks in the wrong language; empty when it is fine (pure).

    The gold language is the majority over ``gold_rows`` (a tie counts as English). The question
    must then be in the other language. Other categories are not checked here.
    """
    if draft.cat != "cross_lingual":
        return []
    if not gold_rows:
        return ["cross_lingual draft has no gold rows to contrast with"]
    vi_count = sum(is_vietnamese(s.text) for s in gold_rows)
    gold_lang = "vi" if vi_count * 2 > len(gold_rows) else "en"
    want = "en" if gold_lang == "vi" else "vi"
    if draft.lang != want:
        return [f"cross_lingual must ask in {want}: gold rows are {gold_lang}"]
    return []


def use_utf8_console() -> None:
    """Switch stdout and stderr to UTF-8 so Vietnamese text prints on Windows (side effect).

    Windows consoles default to a legacy code page, which garbles diacritics in review output.
    """
    for stream in (sys.stdout, sys.stderr):
        # Only real text wrappers can be reconfigured; a replaced stream is left as it is.
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")


def find_duplicates(questions: Sequence[str]) -> set[int]:
    """Indices of questions that repeat an earlier one, ignoring case and whitespace (pure)."""
    seen: set[str] = set()
    dupes: set[int] = set()
    for i, q in enumerate(questions):
        norm = " ".join(q.split()).casefold()
        if norm in seen:
            dupes.add(i)
        seen.add(norm)
    return dupes


# The drafter shows the model a row sample; a question naming that sample ("in the sample", "these rows")
# is unanswerable for a chat user, who only has the whole collected data.
HIDDEN_SAMPLE = re.compile(
    r"\b(?:the|this|these) (?:sample|rows|records shown)\b|\bin the (?:rows|sample)\b|\bfact[- ]?sheet\b|"
    r"dữ liệu mẫu|các dòng này|mẫu dữ liệu|trong mẫu|"
    r"\bdaily (?:document )?count series\b|\bdocument count series\b|\bR\d+\b",
    re.IGNORECASE,
)
# A row label (R1, R2...) the drafter invented; it names a sampled row, not a fact a user can see.
_ROW_LABEL = re.compile(r"\bR\d+\b")
# Observation wording: an observation or series question is unanswerable for a documents-only source.
_OBS_ASK = re.compile(r"observations?|series|quan trắc", re.IGNORECASE)
# snake_case identifiers; a question may use only those that appear in the sampled rows or as a source key.
_SNAKE_TOKEN = re.compile(r"\b[a-z]+_[a-z0-9_]+\b")


def _without_source_names(q: str, keys: Collection[str]) -> str:
    """``q`` with the given source keys and their "<label> observation(s)" item noun removed (pure).

    A source such as ``satnogs_observations`` names its own items "observations"; that word must not
    count as asking for an observation series.
    """
    for key in keys:
        first = re.escape(key.split("_")[0])
        q = re.sub(rf"\b{first}\W+observations?\b", " ", q, flags=re.IGNORECASE)
        q = re.sub(re.escape(key), " ", q, flags=re.IGNORECASE)
        q = re.sub(re.escape(key.replace("_", " ")), " ", q, flags=re.IGNORECASE)
    return q


def _question_reasons(
    draft: Draft, sources: Collection[str], corpus: str | None, docs_only: Collection[str]
) -> list[str]:
    """Reasons a non-empty question text must be dropped (pure).

    ``corpus`` is the lower-cased text of the sampled rows and source keys; None skips the label rule.
    ``docs_only`` are the source keys whose sample holds no observation rows.
    """
    reasons: list[str] = []
    if HIDDEN_SAMPLE.search(draft.q):
        reasons.append("question refers to the drafting sample, which the chat user cannot see")
    scoped_docs = set(draft.source_scope) & set(docs_only)
    if scoped_docs and _OBS_ASK.search(_without_source_names(draft.q, scoped_docs)):
        reasons.append("asks for observations of a documents-only source")
    if corpus is not None:
        unknown = sorted(
            {
                t
                for t in _SNAKE_TOKEN.findall(draft.q.lower())
                if t not in corpus and t not in sources
            }
        )
        if unknown:
            reasons.append(f"internal label not in the sampled rows: {', '.join(unknown)}")
    return reasons


def reject_reasons(
    draft: Draft,
    keys: frozenset[str],
    numbers: Sequence[float],
    sources: Collection[str] = (),
    *,
    corpus: str | None = None,
    docs_only_sources: Collection[str] = (),
) -> list[str]:
    """Why ``draft`` must be dropped; an empty list means it is kept (pure).

    ``keys`` are the gold keys of the rows shown in the same batch and ``numbers`` every figure in
    those rows. ``sources`` are the snapshot's source keys; when given, a non-empty draft whose
    ``source_scope`` names another key is dropped (an empty draft is normalised by ``_accept`` instead).
    ``corpus`` (lower-cased sampled text) and ``docs_only_sources`` enable the artefact rules: internal
    snake_case labels and observation questions on documents-only sources.
    A question that fails any rule is dropped with its reason, never repaired.
    """
    reasons: list[str] = []
    if sources and not draft.empty:
        reasons += [
            f"source_scope key not in snapshot: {k}" for k in draft.source_scope if k not in sources
        ]
    if not draft.q.strip():
        reasons.append("empty question")
    else:
        reasons += _question_reasons(draft, sources, corpus, docs_only_sources)
    if any(_ROW_LABEL.search(item) for item in draft.gold_facts + draft.texts):
        reasons.append("drafter row alias leaked into gold facts or texts")
    if draft.lang not in ("en", "vi"):
        reasons.append(f"lang {draft.lang!r} is not en or vi")
    for key in draft.gold_keys + draft.gold_obs:
        if key not in keys:
            reasons.append(f"gold key not in sample: {key}")
    if draft.empty and (draft.gold_keys or draft.gold_obs):
        reasons.append("empty draft must not carry gold keys")
    for value in draft.nums:
        # NaN/inf come from unparseable model output ("n/a", null); they are never emitted.
        if not math.isfinite(value):
            reasons.append(f"figure {value} is not a finite number")
        elif not number_matches(value, numbers):
            reasons.append(f"number {value:g} not in sampled rows")
    if any("|" in item for item in draft.gold_facts + draft.texts):
        reasons.append("'|' is the CSV separator and may not appear in facts or texts")
    return reasons


def _float(value: Any) -> float:
    """A model-supplied figure as float; anything unparseable becomes NaN (pure)."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return math.nan


def _strings(value: Any) -> tuple[str, ...]:
    """A JSON list as a tuple of stripped strings; a non-list is treated as empty (pure)."""
    if not isinstance(value, list):
        return ()
    return tuple(str(item).strip() for item in value if str(item).strip())


def _draft_from_item(item: Mapping[str, Any], cat: str) -> Draft:
    """Map one JSON object to a Draft, keeping the requested category (pure)."""
    nums = item.get("nums")
    return Draft(
        cat=cat,
        lang=str(item.get("lang", "")).strip().lower(),
        q=str(item.get("q", "")).strip(),
        gold_keys=_strings(item.get("gold_keys")),
        gold_obs=_strings(item.get("gold_obs")),
        gold_facts=_strings(item.get("gold_facts")),
        # null / "" / "n/a" / NaN are "no figure", not a gold number; the texts carry the answer.
        nums=tuple(f for f in map(_float, nums) if math.isfinite(f))
        if isinstance(nums, list)
        else (),
        texts=_strings(item.get("texts")),
        empty=item.get("empty") is True,
        source_scope=_strings(item.get("source_scope")),
    )


def parse_drafts(raw: str, cat: str | None = None) -> list[Draft]:
    """Parse the model reply into drafts for ``cat`` (pure).

    With ``cat`` None each item's own ``"cat"`` field names its category (blank when missing).

    Accepts a bare JSON array or one wrapped in a Markdown fence. Raises ValueError when no JSON
    array is present; non-object items are skipped rather than failing the whole batch.
    """
    start, end = raw.find("["), raw.rfind("]")
    if start < 0 or end < start:
        raise ValueError("reply contains no JSON array")
    try:
        payload = json.loads(raw[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError(f"reply is not valid JSON: {exc.msg}") from None
    if not isinstance(payload, list):
        raise ValueError("reply is not a JSON array")
    return [
        _draft_from_item(item, cat if cat is not None else str(item.get("cat", "")).strip())
        for item in payload
        if isinstance(item, dict)
    ]


CATEGORY_RULES = (
    "Reply with a JSON array only, no prose. Each item is an object with keys: "
    '"q" (question text), "lang" ("en" or "vi"), "gold_keys" (row labels such as R3 whose text '
    'answers it), "gold_obs" (row labels of observation rows that answer it), "gold_facts" (short '
    'facts a correct answer states), "nums" (ONLY the figures a correct answer states; never a '
    "number that only appears in the question, such as 'last 3 days'), \"texts\" (always []), "
    '"empty" (true only for no-data questions), "source_scope" (source keys of the rows shown only; [] for a question about a provider that is not collected). '
    "Row labels are R1, R2... exactly as shown; never write row text or ids in gold fields. "
    "Use only labels and figures that appear in the rows. Never use the character | in any string. "
    "Ask only about what a user can see in the collected data (titles, values, dates, named sources). "
    "Never mention series, fact sheets, samples, row labels (R1...), or an observation value for a news "
    "or document feed. Name the source in the question. A singular question must have exactly one answer "
    "across the whole source."
)

CROSS_LINGUAL_RULE = (
    "Ask in the language opposite to the cited rows: Vietnamese rows get an English question "
    "(lang en) and English rows get a Vietnamese question (lang vi)."
)


def build_prompt(
    cat: str, anchor_local: str, samples: Sequence[Sample], count: int
) -> list[dict[str, str]]:
    """Chat messages asking for ``count`` questions of category ``cat`` over ``samples`` (pure).

    The anchor is stated as "today" so relative-time questions resolve against the snapshot clock,
    not the wall clock at drafting time.
    """
    hint = CATEGORIES[cat][1]
    rows = "\n".join(f"- {label} :: {s.text}" for label, s in row_aliases(samples).items())
    extra = f" {CROSS_LINGUAL_RULE}" if cat == "cross_lingual" else ""
    user = (
        f"Today is {anchor_local}. Category: {cat} ({hint}). Write {count} items, mixing "
        f"English and Vietnamese only where the category asks for it.{extra}\n\nRows:\n{rows}"
    )
    return [{"role": "system", "content": CATEGORY_RULES}, {"role": "user", "content": user}]


def seeded_rng(seed: str) -> random.Random:
    """A deterministic RNG for sample selection, so one snapshot always drafts the same batches.

    The generator is not for security use; it only makes batch selection reproducible.
    """
    return random.Random(seed)  # noqa: S311 - reproducible sample selection, not a security token


def stratified_sample(samples: Sequence[Sample], n: int, rng: random.Random) -> list[Sample]:
    """Up to ``n`` samples taken round-robin across (source, day) strata (pure given ``rng``).

    Each stratum is shuffled with ``rng`` and one row is taken from every stratum per round, so no
    single source or day dominates a batch. Output order is deterministic for a seeded ``rng``.
    """
    strata: dict[tuple[str, str], list[Sample]] = {}
    for sample in samples:
        strata.setdefault((sample.source_key, sample.day), []).append(sample)
    buckets = [rng.sample(rows, len(rows)) for _, rows in sorted(strata.items())]
    picked: list[Sample] = []
    while len(picked) < n and any(buckets):
        for bucket in buckets:
            if bucket and len(picked) < n:
                picked.append(bucket.pop())
    return picked


def _cell(value: Any) -> str:
    """One CSV cell: floats use ``repr`` (round-trippable), integral floats drop ``.0`` (pure)."""
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    return str(value)


def to_row(draft: Draft, row_id: str, evidence: str) -> dict[str, str]:
    """The CSV row for an accepted draft; ``decision`` and ``min_recall`` stay blank (pure).

    ``evidence`` is the text of the first gold row, truncated to 300 characters for review. ``split`` is
    the deterministic dev/holdout bucket of ``row_id``; ``history`` is blank (single-turn question).
    """
    return {
        "decision": "",
        "id": row_id,
        "cat": draft.cat,
        "lang": draft.lang,
        "q": draft.q,
        "gold_keys": ";".join(draft.gold_keys),
        "gold_obs": ";".join(draft.gold_obs),
        "gold_facts": "|".join(draft.gold_facts),
        "nums": ";".join(_cell(n) for n in draft.nums),
        "texts": "|".join(draft.texts),
        "empty": "1" if draft.empty else "0",
        "source_scope": ";".join(draft.source_scope),
        "min_recall": "",
        "evidence_preview": evidence[:PREVIEW_CHARS],
        "history": "",
        "split": split_for(row_id),
    }


def write_questions(path: Path, rows: Sequence[Mapping[str, str]]) -> Path:
    """Write ``rows`` as a UTF-8 BOM CSV with the fixed ``CSV_COLUMNS`` header (side effect: file)."""
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(CSV_COLUMNS))
        writer.writeheader()
        writer.writerows(rows)
    return path


def anchor_local_text(anchor: datetime) -> str:
    """The snapshot clock in the production chat format, ``YYYY-MM-DD HH:MM (tz)`` (pure)."""
    local = anchor.astimezone(ZoneInfo(TZ_NAME))
    return f"{local:%Y-%m-%d %H:%M} ({TZ_NAME})"


def document_sample(
    provider: str | None, name: str, external_id: str, title: str, content: str, observed: datetime
) -> Sample:
    """A document row as a Sample; the gold key is ``<source_key>/<external_id>`` (pure)."""
    skey = source_key(provider, name)
    body = f"[{skey}] {title} :: {content}"
    return Sample(
        key=f"{skey}/{external_id}",
        source_key=skey,
        day=_day(observed),
        kind="doc",
        text=body,
        numbers=extract_numbers(body),
    )


def observation_sample(
    provider: str | None,
    name: str,
    external_id: str,
    detail: str,
    value: float | None,
    unit: str,
    observed: datetime,
) -> Sample:
    """An observation row as a Sample; ``value`` is kept with its sign (pure)."""
    skey = source_key(provider, name)
    body = f"[{skey}] {detail} = {value} {unit} @ {observed.isoformat()}"
    numbers = extract_numbers(body)
    if value is not None:
        numbers = (float(value), *numbers)
    return Sample(
        key=f"{skey}/{external_id}",
        source_key=skey,
        day=_day(observed),
        kind="obs",
        text=body,
        numbers=numbers,
        value=None if value is None else float(value),
    )


def _day(observed: datetime) -> str:
    """The Asia/Ho_Chi_Minh calendar day of ``observed`` (pure); naive times count as UTC."""
    aware = observed if observed.tzinfo else observed.replace(tzinfo=ZoneInfo("UTC"))
    return aware.astimezone(ZoneInfo(TZ_NAME)).date().isoformat()


DOC_SQL = """
SELECT s.name, s.provider, d.external_id, d.title, left(v.content, 600) AS content,
       v.observed_at
FROM documents d
JOIN document_versions v ON v.document_id = d.id AND v.version_number = d.current_version
JOIN sources s ON s.id = d.source_id
WHERE s.local_only IS FALSE AND d.external_id IS NOT NULL
ORDER BY v.observed_at DESC
"""

OBS_SQL = """
SELECT s.name, s.provider, o.external_id, o.metric, o.symbol, o.region, o.value, o.unit,
       o.observed_at
FROM observations o
JOIN sources s ON s.id = o.source_id
WHERE s.local_only IS FALSE AND o.is_current
ORDER BY o.observed_at DESC
"""


async def load_samples(engine: AsyncEngine) -> list[Sample]:
    """Every collected document and current observation of the non-local_only sources (read-only I/O)."""
    out: list[Sample] = []
    async with engine.connect() as conn:
        for row in (await conn.execute(text(DOC_SQL))).all():
            out.append(
                document_sample(
                    row.provider, row.name, row.external_id, row.title, row.content, row.observed_at
                )
            )
        for row in (await conn.execute(text(OBS_SQL))).all():
            detail = f"{row.metric} {row.symbol or row.region or ''}".strip()
            out.append(
                observation_sample(
                    row.provider,
                    row.name,
                    row.external_id,
                    detail,
                    row.value,
                    row.unit,
                    row.observed_at,
                )
            )
    return out


async def complete_chat(messages: list[dict[str, str]], env: Mapping[str, str]) -> str:
    """POST one chat completion to the ``E2E_REAL_*`` endpoint and return the reply text (I/O).

    Raises RuntimeError when the endpoint settings are incomplete or the call fails. Error text is
    masked with the env secret values, so a key never reaches a log or a traceback.
    """
    base = env.get("E2E_REAL_BASE_URL", "").strip().rstrip("/")
    model = env.get("E2E_REAL_MODEL", "").strip()
    key = env.get("E2E_REAL_API_KEY", "").strip()
    if not (base and model and key):
        raise RuntimeError("E2E_REAL_BASE_URL, E2E_REAL_MODEL and E2E_REAL_API_KEY must all be set")
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
            resp = await client.post(
                f"{base}/chat/completions",
                json={"model": model, "messages": messages, "temperature": 0.7},
                headers={"Authorization": f"Bearer {key}"},
            )
            resp.raise_for_status()
            return str(resp.json()["choices"][0]["message"]["content"])
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(mask_secrets(f"{type(exc).__name__}: {exc}", env)) from None


Completer = Callable[[list[dict[str, str]]], Awaitable[str]]


def _accept(
    drafts: Sequence[Draft],
    batch: Sequence[Sample],
    notes: list[str],
    sources: Collection[str] = (),
    facts: FactSheet | None = None,
) -> list[tuple[Draft, str]]:
    """Keep drafts that pass the batch validators; append one note per rejection (pure).

    Gold aliases are mapped to real keys first. With ``sources`` given, an empty draft loses scope keys
    outside it (it then runs unscoped) and a non-empty draft naming one is rejected. A figure is valid when it matches a sampled number
    or an aggregate over the draft's own gold rows. Returns ``(draft, evidence_text)`` pairs, where
    evidence is the first gold row's text. With ``facts``, a ``range_aggregate`` draft's figures are
    checked against the fact sheet only (SQL-exact), not against sampled numbers. A ``ranking`` draft
    is also checked against the sheet's ranking rows and values. In every category the gold keys are
    split into ``gold_keys`` (documents, also of documents-only sources) and ``gold_obs`` (observations) by
    the kind of the row they name, and a superlative question must be backed by the sheet
    (``superlative_reasons``).
    """
    keys = frozenset(s.key for s in batch)
    batch_numbers = tuple(n for s in batch for n in s.numbers)
    table = row_aliases(batch)
    by_key = {s.key: s for s in batch}
    # A question may name only what the sampled rows or source keys contain (the artefact rule).
    corpus = " ".join(f"{s.source_key} {s.text}" for s in batch).lower()
    # A source whose sampled rows are all documents has no observations to ask about.
    docs_only = {
        k
        for k in {s.source_key for s in batch}
        if all(s.kind == "doc" for s in batch if s.source_key == k)
    }
    kept: list[tuple[Draft, str]] = []
    for draft in drafts:
        resolved, reasons = resolve_gold(draft, table)
        resolved = strip_question_numbers(resolved)
        resolved = _split_ranking_gold(resolved, by_key)
        if sources and resolved.empty:
            resolved = replace(
                resolved, source_scope=tuple(k for k in resolved.source_scope if k in sources)
            )
        gold_rows = [by_key[k] for k in resolved.gold_keys + resolved.gold_obs if k in by_key]
        # Day/month counts and totals of the fact sheet are valid figures in every category.
        numbers = (*batch_numbers, *aggregate_figures(gold_rows), *(facts.figures if facts else ()))
        checked = (
            replace(resolved, nums=()) if facts and resolved.cat in AGGREGATE_CATS else resolved
        )
        reasons += reject_reasons(
            checked, keys, numbers, sources, corpus=corpus, docs_only_sources=docs_only
        )
        reasons += fact_reasons(resolved.cat, resolved.nums, facts)
        reasons += ranking_reasons(
            resolved.cat, resolved.gold_keys + resolved.gold_obs, resolved.nums, facts
        )
        if not resolved.empty:  # an empty draft claims absence, not a superlative figure or row
            reasons += superlative_reasons(
                resolved.q,
                resolved.gold_keys + resolved.gold_obs,
                resolved.gold_keys,
                resolved.nums,
                facts,
            )
        reasons += language_reasons(resolved, gold_rows)
        if reasons:
            notes.append(f"{draft.cat}: dropped {draft.q[:60]!r}: {'; '.join(reasons)}")
            continue
        evidence = gold_rows[0].text if gold_rows else ""
        kept.append((resolved, evidence))
    return kept


def _split_ranking_gold(draft: Draft, by_key: Mapping[str, Sample]) -> Draft:
    """``draft`` with every known gold key moved to the column of its row kind, in any category (pure).

    Documents belong in ``gold_keys`` (the harness resolves them to document versions) and
    observations in ``gold_obs``; the model may put a row in either column, including a document of a
    documents-only source in ``gold_obs``. Unknown keys stay in ``gold_keys`` so the key check still
    rejects them. The name is kept from the ranking-only version of this rule.
    """
    keys = dict.fromkeys(draft.gold_keys + draft.gold_obs)
    obs = tuple(k for k in keys if k in by_key and by_key[k].kind == "obs")
    return replace(draft, gold_keys=tuple(k for k in keys if k not in obs), gold_obs=obs)


def rank_samples(sheet: FactSheet, known: Collection[str]) -> list[Sample]:
    """Samples for the sheet's ranking rows whose key is not in ``known`` (pure).

    The model only sees rows as aliases, so ranked rows missing from the source sample are appended
    to it; their text carries the ranked label and value, and their numbers are that value.
    """
    return [
        Sample(
            key=key,
            source_key=sheet.source_key,
            day="",
            kind=sheet.rank_kind,
            text=body,
            numbers=extract_numbers(body),
        )
        for key, _title, body in sheet.rank_rows
        if key not in known
    ]


def source_sample(rows: Sequence[Sample], rng: random.Random) -> list[Sample]:
    """The rows of one source shown to the model (pure given ``rng``).

    ``rows`` are newest first. A source with at most ``SMALL_SOURCE_ROWS`` rows is shown whole;
    a larger one gives its ``NEWEST_FIRST`` newest rows plus a day-stratified spread of the rest up to
    ``SOURCE_SAMPLE`` rows, so the latest value is always visible.
    """
    if len(rows) <= SMALL_SOURCE_ROWS:
        return list(rows)
    head = list(rows[:NEWEST_FIRST])
    return head + stratified_sample(rows[NEWEST_FIRST:], SOURCE_SAMPLE - NEWEST_FIRST, rng)


def build_source_prompt(
    skey: str,
    anchor_local: str,
    samples: Sequence[Sample],
    sheet: FactSheet,
    slots: Sequence[tuple[str, str]],
) -> list[dict[str, str]]:
    """Chat messages asking for one question per ``(category, lang)`` slot over one source (pure).

    The user message carries the SQL-exact fact sheet, the slot list with category hints, and the
    row sample (aliases R1..Rn, text cut to ``EXCERPT_CHARS``). Aggregate and count figures must be
    copied from the fact sheet; ``source_scope`` is always ``[skey]``.
    """
    rows = "\n".join(
        f"- {label} :: {s.text[:EXCERPT_CHARS]}" for label, s in row_aliases(samples).items()
    )
    wanted = "\n".join(
        f"{i}. cat={cat} lang={lang} ({CATEGORIES[cat][1]})"
        for i, (cat, lang) in enumerate(slots, start=1)
    )
    user = (
        f"Today is {anchor_local}. Source: {skey}. Write exactly one item per slot below; each item "
        f'also has a "cat" key holding the slot category and "lang" the slot language. '
        f'"source_scope" is ["{skey}"]. Any count, min, max, average or latest figure in "nums" '
        f"MUST be copied from the fact sheet; ask range_aggregate questions only about figures in "
        f"it. {CROSS_LINGUAL_RULE}\n\nSlots:\n{wanted}\n\nFact sheet (exact, over all data):\n"
        f"{sheet.render()}\n\nRows (a sample):\n{rows}"
    )
    return [{"role": "system", "content": CATEGORY_RULES}, {"role": "user", "content": user}]


async def _ask(
    complete: Completer, messages: list[dict[str, str]], notes: list[str], label: str
) -> list[Draft]:
    """One model call parsed into drafts; a failed call or unparseable reply gives ``[]`` + a note."""
    try:
        return parse_drafts(await complete(messages))
    except (ValueError, RuntimeError) as exc:
        notes.append(f"{label}: reply rejected: {exc}")
        return []


async def draft_per_source(
    skey: str,
    samples: Sequence[Sample],
    sheet: FactSheet,
    slots: Sequence[tuple[str, str]],
    anchor_text: str,
    complete: Completer,
    notes: list[str],
    sources: Collection[str] = (),
) -> list[tuple[Draft, str]]:
    """Accepted ``(draft, evidence)`` pairs for one source, asking again for missing slots.

    Makes one call, then up to ``RETRIES`` more while slots remain unfilled. Each draft is forced
    to ``source_scope=(skey,)``, must use a still-open slot category, and passes ``_accept`` with
    the fact sheet (aggregate figures SQL-exact). A source that ends with nothing is noted, not raised.
    A category listed twice in ``slots`` is filled twice. With a ``ranking`` slot the sheet's ranked
    rows missing from ``samples`` are shown too, so the model can name them.
    """
    open_slots = list(slots)
    if any(cat == "ranking" for cat, _ in slots):
        samples = [*samples, *rank_samples(sheet, {s.key for s in samples})]
    kept: list[tuple[Draft, str]] = []
    for _ in range(RETRIES + 1):
        if not open_slots:
            break
        open_cats = [cat for cat, _ in open_slots]
        drafts = await _ask(
            complete,
            build_source_prompt(skey, anchor_text, samples, sheet, open_slots),
            notes,
            skey,
        )
        drafts = [replace(d, source_scope=(skey,)) for d in drafts if d.cat in open_cats]
        seen = {d.q for d, _ in kept}
        for draft, evidence in _accept(drafts, samples, notes, sources, sheet):
            if draft.cat in open_cats and draft.q not in seen:
                open_slots.remove(next(x for x in open_slots if x[0] == draft.cat))
                open_cats.remove(draft.cat)
                seen.add(draft.q)
                kept.append((draft, evidence))
    if not kept:
        notes.append(f"{skey}: no question accepted after {RETRIES} retries")
    return kept


def source_pairs(keys: Sequence[str], count: int, rng: random.Random) -> list[tuple[str, str]]:
    """``count`` pairs of different sources, shuffled round-robin so each appears at most twice (pure).

    Walks a shuffled copy of ``keys`` pairing neighbours; when the list is used up it is reshuffled
    for a second pass. Fewer than two keys give no pairs.
    """
    if len(keys) < 2:
        return []
    pairs: list[tuple[str, str]] = []
    while len(pairs) < count:
        order = rng.sample(list(keys), len(keys))
        pairs += [(order[i], order[i + 1]) for i in range(0, len(order) - 1, 2)]
    return pairs[:count]


async def draft_cross(
    by_source: Mapping[str, Sequence[Sample]],
    anchor_text: str,
    rng: random.Random,
    complete: Completer,
    notes: list[str],
    multi: int,
    empty: int,
) -> list[tuple[Draft, str]]:
    """The cross-source questions: ``multi`` multi_source pairs and ``empty`` no-data items.

    A multi_source draft must name two different sources in ``source_scope`` and is asked per pair
    (rows of both sources shown, up to ``RETRIES`` retries). The empty set is one batch over the newest
    row of every source, retried until ``empty`` items survive; its scope keys are checked by ``_accept``.
    """
    sources = frozenset(by_source)
    kept: list[tuple[Draft, str]] = []
    for a, b in source_pairs(sorted(sources), multi, rng):
        batch = [*by_source[a][:8], *by_source[b][:8]]
        for _ in range(RETRIES + 1):
            drafts = await _ask(
                complete, build_prompt("multi_source", anchor_text, batch, 1), notes, "multi"
            )
            drafts = [replace(d, cat="multi_source") for d in drafts]
            good = [
                x
                for x in _accept(drafts, batch, notes, sources)
                if len(set(x[0].source_scope)) >= 2
            ]
            if good:
                kept.append(good[0])
                break
    newest = [rows[0] for _, rows in sorted(by_source.items()) if rows]
    got: list[tuple[Draft, str]] = []
    for _ in range(RETRIES + 1):
        if len(got) >= empty:
            break
        drafts = await _ask(
            complete, build_prompt("empty", anchor_text, newest, empty - len(got)), notes, "empty"
        )
        drafts = [replace(d, cat="empty") for d in drafts]
        got += _accept(drafts, newest, notes, sources)
    return kept + got[:empty]


def classify_sources(by_source: Mapping[str, Sequence[Sample]]) -> tuple[set[str], set[str]]:
    """``(filterable, vietnamese)`` source keys from their sampled rows (pure).

    Filterable: at least half the document rows carry a ``Label: number`` pair (e.g. a BMKG
    "Magnitude: 5.3"), so an attribute filter is askable. Vietnamese: most rows contain Vietnamese letters.
    """
    filterable: set[str] = set()
    vietnamese: set[str] = set()
    for key, rows in by_source.items():
        docs = [s for s in rows if s.kind == "doc"]
        if docs and sum(bool(re.search(r"\w: ?-?\d", s.text)) for s in docs) * 2 >= len(docs):
            filterable.add(key)
        if rows and sum(is_vietnamese(s.text) for s in rows) * 2 > len(rows):
            vietnamese.add(key)
    return filterable, vietnamese


def finalize_rows(
    accepted: Sequence[tuple[Draft, str, str]],
) -> tuple[list[dict[str, str]], list[tuple[str, str]]]:
    """CSV rows (all ``decision=accept``, duplicates dropped) and coverage entries (pure).

    ``accepted`` is ``(draft, evidence, origin_source)``; origin is blank for cross-source drafts.
    Coverage entries are ``(source_key, category)``: the origin source, or every ``source_scope`` key.
    """
    dupes = find_duplicates([d.q for d, _, _ in accepted])
    counters: dict[str, int] = {}
    rows: list[dict[str, str]] = []
    entries: list[tuple[str, str]] = []
    for i, (draft, evidence, origin) in enumerate(accepted):
        if i in dupes:
            continue
        counters[draft.cat] = counters.get(draft.cat, 0) + 1
        row_id = f"r_{draft.cat}_{counters[draft.cat]:03d}_{draft.lang}"
        rows.append({**to_row(draft, row_id, evidence), "decision": "accept"})
        entries += [(k, draft.cat) for k in ([origin] if origin else draft.source_scope)]
    return rows, entries


async def draft_all(
    by_source: Mapping[str, Sequence[Sample]],
    sheets: Mapping[str, FactSheet],
    stats: Mapping[str, Mapping[str, int]],
    anchor: datetime,
    complete: Completer,
    notes: list[str],
    per_source: int,
    multi: int = 15,
    empty: int = 12,
    *,
    matrix: bool = False,
    plan_sink: dict[str, list[tuple[str, str]]] | None = None,
) -> tuple[list[dict[str, str]], list[tuple[str, str]]]:
    """Draft the per-source questions for every source with data, then the cross-source sets.

    Sources are processed in sorted order with an RNG seeded from the anchor, so one snapshot
    yields the same samples and slots. Returns ``finalize_rows`` output. With ``matrix`` the slots
    are one per fitting category (``plan_matrix``; ``per_source`` is ignored) and ``multi``/``empty``
    are the matrix sizes the caller passes. When ``plan_sink`` is given it is filled with the slots
    that were planned, so the caller can report planned slots that ended with no question.
    """
    rng = seeded_rng(anchor.isoformat())
    anchor_text = anchor_local_text(anchor)
    sampled = {k: source_sample(by_source.get(k, []), rng) for k in sorted(stats)}
    filterable, vietnamese = classify_sources(sampled)
    if matrix:
        rankable = {k for k, sheet in sheets.items() if sheet.rank_rows}
        plan = plan_matrix(stats, filterable=filterable, vi_sources=vietnamese, rankable=rankable)
    else:
        plan = plan_quota(stats, per_source, filterable=filterable, vi_sources=vietnamese)
    if plan_sink is not None:
        plan_sink.update(plan)
    sources = frozenset(plan)
    accepted: list[tuple[Draft, str, str]] = []
    for key, slots in plan.items():
        got = await draft_per_source(
            key, sampled[key], sheets[key], slots, anchor_text, complete, notes, sources
        )
        accepted += [(d, e, key) for d, e in got]
    cross = await draft_cross(
        {k: v for k, v in sampled.items() if k in plan and v},
        anchor_text,
        rng,
        complete,
        notes,
        multi,
        empty,
    )
    accepted += [(d, e, "") for d, e in cross]
    return finalize_rows(accepted)


def paced(complete: Completer, pacer: StartPacer) -> Completer:
    """``complete`` that waits for a ``pacer`` slot before every call (async wrapper)."""

    async def inner(messages: list[dict[str, str]]) -> str:
        await pacer.acquire()
        return await complete(messages)

    return inner


async def run(
    snapdir: Path,
    per_source: int,
    rpm: int,
    dsn: str,
    env: Mapping[str, str],
    *,
    matrix: bool = False,
    extra: Path | None = None,
) -> tuple[Path, dict[str, object]]:
    """Draft the question set for ``snapdir`` and write ``questions.csv`` and ``coverage.json``.

    Reads meta.json (anchor, source stats) and the collection DB (read-only), makes about one model
    call per source (paced to ``rpm`` per minute), and returns the CSV path and the coverage report.
    Model failures become notes, not exceptions; the caller decides the exit code from the report.
    With ``matrix`` the planned (source, category) slots are drafted and the report adds ``zero_slots``;
    with ``extra`` the rows of that CSV are validated and appended after the drafted rows (ValueError on
    bad columns, raised before any model call).
    """
    if extra is not None:
        merge_extra([], extra, CSV_COLUMNS)  # fail fast on a bad extra file, before model spend
    meta = json.loads((snapdir / "meta.json").read_text(encoding="utf-8"))
    anchor = datetime.fromisoformat(meta["anchor_utc"])
    stats = {
        k: v
        for k, v in meta["source_stats"].items()
        if v.get("documents", 0) + v.get("observations", 0) > 0
    }
    engine = create_async_engine(dsn)
    try:
        samples = await load_samples(engine)
        sheets = await load_fact_sheets(engine, stats)
    finally:
        await engine.dispose()
    by_source: dict[str, list[Sample]] = {}
    for s in samples:
        by_source.setdefault(s.source_key, []).append(s)
    notes: list[str] = []
    complete = paced(partial(complete_chat, env=env), StartPacer(rpm))
    plan: dict[str, list[tuple[str, str]]] = {}
    sizes = {"multi": MATRIX_MULTI, "empty": MATRIX_EMPTY} if matrix else {}
    rows, entries = await draft_all(
        by_source,
        sheets,
        stats,
        anchor,
        complete,
        notes,
        per_source,
        **sizes,
        matrix=matrix,
        plan_sink=plan,
    )
    if extra is not None:
        rows, extra_notes = merge_extra(rows, extra, CSV_COLUMNS)
        notes += extra_notes
    for note in notes:
        print(note, file=sys.stderr)
    expected = {k: {cat for cat, _ in slots} for k, slots in plan.items()} if matrix else None
    report = coverage_report(entries, set(stats), expected)
    (snapdir / "coverage.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(
        f"{len(rows)} rows; zero sources: {report['zero_accepted']}; "
        f"zero slots: {report.get('zero_slots', [])}",
        file=sys.stderr,
    )
    return write_questions(snapdir / "questions.csv", rows), report


def main(argv: list[str]) -> int:
    """CLI entry: ``draft_real <snapshot-dir> [--per-source N] [--rpm N] [--matrix] [--extra CSV]``.

    Returns 1 when any source with data has no accepted question of its own or, with ``--matrix``, when
    any planned (source, category) has none (see coverage.json), else 0.
    """
    use_utf8_console()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("snapdir", type=Path)
    parser.add_argument("--per-source", type=int, default=3)
    parser.add_argument("--rpm", type=int, default=20)
    parser.add_argument("--matrix", action="store_true", help="one question per fitting category")
    parser.add_argument("--extra", type=Path, help="CSV of extra rows to append (ids deduplicated)")
    args = parser.parse_args(argv)
    dsn = os.environ.get("EVAL_COLLECT_DSN", DEFAULT_DSN)
    env = load_env_file(ENV_FILE)
    out, report = asyncio.run(
        run(args.snapdir, args.per_source, args.rpm, dsn, env, matrix=args.matrix, extra=args.extra)
    )
    print(out)
    return 1 if report["zero_accepted"] or report.get("zero_slots") else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
