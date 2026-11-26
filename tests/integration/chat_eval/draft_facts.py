"""SQL-exact fact sheets, per-source quota planning and coverage for the real-data question drafter.

The drafter used to let the model compute aggregates from a 40-row sample, so counts, minima and
averages were often wrong. Here every aggregate figure comes from SQL over the FULL data
(``load_fact_sheets``), is shown to the model as a fact sheet, and a drafted aggregate figure that is
not one of those numbers is rejected (``fact_reasons``). Read-only: SELECTs only.
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.chat_eval.snapshot_meta import TZ_NAME, source_key

AGGREGATE_CATS = frozenset(
    {"range_aggregate", "ranking"}
)  # figures validated against the fact sheet only
CROSS_CATS = frozenset({"multi_source", "empty"})  # not attributable to one source
DOC_CATS = ("latest_value", "paraphrase", "cross_lingual", "attribute_filter", "relative_time")
OBS_CATS = ("latest_value", "range_aggregate", "relative_time", "attribute_filter")
MAX_SERIES = 25  # series lines per source in a fact sheet
MAX_DAYS = 31  # newest per-day count lines per source
MAX_RANK_LABELS = 3  # ranked labels (document labels or observation metrics) per source
RANK_N = 3  # top-N and bottom-N rows listed per ranked label
MIN_RANK_ROWS = RANK_N + 2  # a label needs this many rows before a top-N question makes sense
RANK_CONTENT_CHARS = 4000  # document content scanned for ``Label: number`` segments
# Copy of the product rank_by label rule (modules/chat/_db_aggregates._label_number): a ``Label: number``
# segment starts at the content start or after ``;``/newline. The label is a single bounded class run
# (no nested quantifier) and the gap before it is a space/tab class, so long input stays linear.
# The value must not run on into identifier characters (``2611.31228v1``, ``1.2.3``): the trailing
# lookahead rejects a letter/digit/underscore or a dot followed by a letter/digit, and it is a constant
# check, so it adds no backtracking.
LABEL_NUMBER = re.compile(
    r"(?:^|[;\n])[ \t]*([A-Za-z][A-Za-z0-9 ()/_.\-]{0,39}):\s*(-?[0-9]+(?:\.[0-9]+)?)"
    r"(?![A-Za-z0-9_]|\.[A-Za-z0-9])"
)
# Labels whose values are identifiers, never measurements: ``arXiv:2611.31228``, ``CVE: 7.5``.
ID_LABELS = frozenset({"arxiv", "cve", "doi", "id", "isbn", "issn", "norad", "pmid", "rfc"})
# Superlative wording (English and Vietnamese). A question with one claims a row or figure is the
# extreme of its set, so every claimed key or figure must be a fact-sheet line (``superlative_reasons``).
SUPERLATIVE = re.compile(
    r"\b(?:latest|newest|most recent|earliest|oldest|highest|lowest|top|first|only)\b"
    r"|mới nhất|gần nhất|cao nhất|thấp nhất|duy nhất|đầu tiên",
    re.IGNORECASE,
)
INT_TOL = 0.0  # integral figures (counts) must match exactly
FLOAT_TOL = 1e-3  # a rounded min, max or average may differ by 0.1%


@dataclass(frozen=True)
class SeriesFact:
    """Exact aggregates of one metric/symbol/region series, computed by SQL over all its rows."""

    label: str
    n: int
    first_at: datetime
    latest_at: datetime
    minimum: float
    maximum: float
    average: float
    latest: float
    unit: str = ""


@dataclass(frozen=True)
class RankFact:
    """Top and bottom rows of one ranked label, exact over the whole source.

    ``top`` and ``bottom`` are ``(gold_key, title, value)`` tuples, best first; they never share the
    boundary value with the first excluded row, so the set of listed keys is unambiguous.
    """

    label: str
    top: tuple[tuple[str, str, float], ...]
    bottom: tuple[tuple[str, str, float], ...]
    kind: str = "doc"  # "doc" or "obs": which gold column the ranked rows belong in


@dataclass(frozen=True)
class FactSheet:
    """The exact facts of one source: prompt ``lines`` and every number they state, ``figures``.

    ``rank_keys``/``rank_figures`` are the gold keys and values of the ranking lines; ``rank_rows`` are
    their ``(key, title, text)`` rows so the drafter can show rows the sample may not contain.
    """

    source_key: str
    lines: tuple[str, ...]
    figures: tuple[float, ...]
    rank_keys: frozenset[str] = frozenset()
    rank_figures: tuple[float, ...] = ()
    rank_rows: tuple[tuple[str, str, str], ...] = ()
    rank_kind: str = "doc"
    line_keys: frozenset[str] = (
        frozenset()
    )  # gold keys named by a line: newest/oldest and ranked rows

    def render(self) -> str:
        """The fact sheet as prompt text, one fact per line (pure)."""
        return "\n".join(self.lines)


def _local(value: datetime) -> str:
    """``value`` as ``YYYY-MM-DD HH:MM`` in the snapshot timezone; naive counts as UTC (pure)."""
    aware = value if value.tzinfo else value.replace(tzinfo=ZoneInfo("UTC"))
    return f"{aware.astimezone(ZoneInfo(TZ_NAME)):%Y-%m-%d %H:%M}"


def _series_lines(series: Sequence[SeriesFact]) -> tuple[list[str], list[float]]:
    """Fact lines and figures for the ``MAX_SERIES`` largest series (pure)."""
    lines: list[str] = []
    figures: list[float] = []
    for s in sorted(series, key=lambda x: (-x.n, x.label))[:MAX_SERIES]:
        lines.append(
            f"series {s.label} ({s.unit}): count={s.n}, min={s.minimum:g}, max={s.maximum:g}, "
            f"avg={s.average:g}, latest={s.latest:g} at {_local(s.latest_at)}, "
            f"first observed {_local(s.first_at)}"
        )
        figures += [s.n, s.minimum, s.maximum, s.average, s.latest]
    return lines, figures


def _rank_lines(
    skey: str, rankings: Sequence[RankFact]
) -> tuple[list[str], list[float], list[tuple[str, str, str]]]:
    """``ranking`` fact lines, their figures and ``(key, title, text)`` rows for ``rankings`` (pure)."""
    lines: list[str] = []
    figures: list[float] = []
    rows: dict[str, tuple[str, str, str]] = {}
    for fact in rankings:
        for direction, entries in (("highest", fact.top), ("lowest", fact.bottom)):
            lines.append(
                f"ranking {fact.label} {direction} {len(entries)}: "
                + "; ".join(f"{title} = {value:g}" for _, title, value in entries)
            )
            for _, _, value in entries:
                figures.append(value)
            for key, title, value in entries:
                rows.setdefault(key, (key, title, f"[{skey}] {title} :: {fact.label}: {value:g}"))
    return lines, figures, list(rows.values())


def _rank_fact(label: str, items: Sequence[tuple[str, str, float]], kind: str) -> RankFact | None:
    """The top/bottom ``RANK_N`` of ``items`` or None when the label cannot be ranked unambiguously (pure).

    Needs ``MIN_RANK_ROWS`` distinct keys; the value just past each cut must differ from the last listed
    one, so a tie cannot make two different row sets equally correct. Ties inside the cut order by key.
    """
    by_key = {key: (key, title, value) for key, title, value in items}
    if len(by_key) < MIN_RANK_ROWS:
        return None
    desc = sorted(by_key.values(), key=lambda x: (-x[2], x[0]))
    asc = sorted(by_key.values(), key=lambda x: (x[2], x[0]))
    if desc[RANK_N - 1][2] == desc[RANK_N][2] or asc[RANK_N - 1][2] == asc[RANK_N][2]:
        return None
    return RankFact(label, tuple(desc[:RANK_N]), tuple(asc[:RANK_N]), kind)


def _top_facts(groups: Mapping[str, list[tuple[str, str, float]]], kind: str) -> list[RankFact]:
    """Rank facts of the ``MAX_RANK_LABELS`` best-populated labels in ``groups`` (pure)."""
    facts = [(len(items), label, _rank_fact(label, items, kind)) for label, items in groups.items()]
    ranked = sorted((f for f in facts if f[2] is not None), key=lambda f: (-f[0], f[1]))
    return [f[2] for f in ranked[:MAX_RANK_LABELS] if f[2] is not None]


def rank_documents(rows: Iterable[tuple[str, str, str]]) -> list[RankFact]:
    """Top/bottom rows per ``Label: number`` label over ``(key, title, content)`` documents (pure).

    Uses ``LABEL_NUMBER`` on the first ``RANK_CONTENT_CHARS`` of each content and keeps the first
    occurrence of a label per document, like the product ``rank_by`` (labels match case-insensitively).
    """
    groups: dict[str, list[tuple[str, str, float]]] = {}
    names: dict[str, str] = {}
    for key, title, content in rows:
        seen: set[str] = set()
        for match in LABEL_NUMBER.finditer(content[:RANK_CONTENT_CHARS]):
            label = match.group(1).strip()
            folded = label.casefold()
            if folded in seen or folded in ID_LABELS:
                continue
            seen.add(folded)
            names.setdefault(folded, label)
            groups.setdefault(folded, []).append((key, title, float(match.group(2))))
    return _top_facts({names[f]: items for f, items in groups.items()}, "doc")


def rank_observations(rows: Iterable[tuple[str, str, str, str, float]]) -> list[RankFact]:
    """Top/bottom observations per metric and unit over ``(key, metric, unit, title, value)`` rows (pure).

    Metric and unit together form the ranked label, so an index in points (VN30) and a stock in
    thousand VND (MWG) under the same ``close`` metric are never ranked against each other.
    """
    groups: dict[str, list[tuple[str, str, float]]] = {}
    for key, metric, unit, title, value in rows:
        label = f"{metric} ({unit})" if unit else metric
        groups.setdefault(label, []).append((key, title, value))
    return _top_facts(groups, "obs")


def ranking_reasons(
    cat: str, gold: Sequence[str], nums: Sequence[float], sheet: FactSheet | None
) -> list[str]:
    """Why a ``ranking`` draft is not grounded in the fact sheet; empty when fine or not a ranking (pure).

    A ranking needs at least one gold key and one figure; every gold key must be a ranked row of the
    sheet (``rank_keys``) and every figure one of its ranking values (``rank_figures``).
    """
    if cat != "ranking" or sheet is None:
        return []
    reasons: list[str] = []
    if not gold:
        reasons.append("ranking draft has no gold rows")
    reasons += [
        f"ranking gold key not in the fact sheet ranking: {k}"
        for k in gold
        if k not in sheet.rank_keys
    ]
    if not nums:
        reasons.append("ranking draft states no ranking figure")
    for value in nums:
        tol = INT_TOL if float(value).is_integer() else FLOAT_TOL
        if not math.isfinite(value) or not any(
            abs(value - f) <= tol * abs(f) for f in sheet.rank_figures
        ):
            reasons.append(f"ranking figure {value:g} not in the fact sheet ranking")
    return reasons


def build_fact_sheet(
    skey: str,
    *,
    documents: int,
    observations: int,
    series: Sequence[SeriesFact],
    days: Mapping[str, int],
    edges: Sequence[tuple[str, datetime, str, str]],
    rankings: Sequence[RankFact] = (),
) -> FactSheet:
    """Assemble a source's fact sheet from SQL results (pure).

    ``days`` maps ``YYYY-MM-DD`` (snapshot timezone) to an observation count, or a document count for a
    source without observations; month counts are summed from it,
    and only the ``MAX_DAYS`` newest days are listed. ``edges`` are ``(label, time, title)`` for the
    newest and oldest document, as ``(label, time, title, gold_key)``; each gold key is listed in
    ``line_keys`` so a superlative draft can be checked against it. ``rankings`` add one ``ranking``
    line per label and direction. Every number written into a line is also in ``figures``.
    """
    lines = [f"counts: documents={documents}, observations={observations}"]
    figures: list[float] = [documents, observations, documents + observations]
    series_lines, series_figures = _series_lines(series)
    lines += series_lines
    figures += series_figures
    months: dict[str, int] = {}
    for day, n in days.items():
        months[day[:7]] = months.get(day[:7], 0) + n
    unit = "observations" if observations else "documents"  # what ``days`` counts (see _DAYS_SQL)
    lines += [f"month {m}: {n} {unit}" for m, n in sorted(months.items())]
    figures += months.values()
    for day in sorted(days, reverse=True)[:MAX_DAYS]:
        lines.append(f"day {day}: {days[day]} {unit}")
        figures.append(days[day])
    lines += [f"{label}: {_local(at)} :: {title} [{key}]" for label, at, title, key in edges]
    rank_lines, rank_figures, rank_rows = _rank_lines(skey, rankings)
    rank_keys = frozenset(key for key, _, _ in rank_rows)
    return FactSheet(
        skey,
        tuple(lines + rank_lines),
        tuple(float(f) for f in figures + rank_figures),
        rank_keys,
        tuple(rank_figures),
        tuple(rank_rows),
        rankings[0].kind if rankings else "doc",
        frozenset(key for _, _, _, key in edges) | rank_keys,
    )


def superlative_reasons(
    question: str,
    gold: Sequence[str],
    docs: Sequence[str],
    nums: Sequence[float],
    sheet: FactSheet | None,
) -> list[str]:
    """Why a superlative question is not backed by the fact sheet; empty when fine or no superlative (pure).

    A question with ``SUPERLATIVE`` wording (latest, newest, top, only, mới nhất, ...) claims that its
    gold rows and figures are the extreme of a set. ``gold`` is every gold key of the draft; it must
    not be empty unless ``nums`` states a figure. Each document key in ``docs`` (a subset of ``gold``)
    must be a ``line_keys`` row of the sheet (newest/oldest document or ranked row). Observation keys
    are not checked by name: an observation's extreme is the ``latest=`` series figure, so each figure
    in ``nums`` must be a sheet number. Without a sheet nothing can back the claim: it is rejected.
    """
    if not SUPERLATIVE.search(question):
        return []
    if sheet is None:
        return ["superlative question has no fact sheet to back it"]
    reasons: list[str] = []
    if not gold and not nums:
        reasons.append("superlative question names no fact-sheet-backed key or figure")
    reasons += [
        f"superlative gold key not backed by a fact-sheet line: {k}"
        for k in docs
        if k not in sheet.line_keys
    ]
    for value in nums:
        tol = INT_TOL if float(value).is_integer() else FLOAT_TOL
        if not math.isfinite(value) or not any(
            abs(value - f) <= tol * abs(f) for f in sheet.figures
        ):
            reasons.append(f"superlative figure {value:g} not in fact sheet of {sheet.source_key}")
    return reasons


def fact_reasons(cat: str, nums: Sequence[float], sheet: FactSheet | None) -> list[str]:
    """Why an aggregate draft's figures contradict the fact sheet; empty when fine (pure).

    Only ``AGGREGATE_CATS`` are checked: they need at least one figure and every figure must equal a
    fact-sheet number (exactly for integers, within ``FLOAT_TOL`` for rounded decimals). Other
    categories keep the sampled-row check done by the caller.
    """
    if cat not in AGGREGATE_CATS or sheet is None:
        return []
    if not nums:
        return ["aggregate question must state at least one fact-sheet figure"]
    reasons: list[str] = []
    for value in nums:
        tol = INT_TOL if float(value).is_integer() else FLOAT_TOL
        if not math.isfinite(value) or not any(
            abs(value - f) <= tol * abs(f) for f in sheet.figures
        ):
            reasons.append(f"aggregate figure {value:g} not in fact sheet of {sheet.source_key}")
    return reasons


def plan_source_slots(
    index: int, stats: Mapping[str, int], per_source: int, *, filterable: bool, vi_source: bool
) -> list[tuple[str, str]]:
    """``per_source`` ``(category, lang)`` slots for one source (pure).

    Categories rotate from ``index`` over those that fit the data: observations give
    ``OBS_CATS``; documents-only sources give ``DOC_CATS`` (``attribute_filter`` only when
    ``filterable``). Vietnamese sources ask in vi; others mix about 30% vi; a cross_lingual slot asks
    in the language opposite to the rows.
    """
    if stats.get("observations", 0) > 0:
        cats = OBS_CATS + (("paraphrase",) if stats.get("documents", 0) > 0 else ())
    else:
        cats = tuple(c for c in DOC_CATS if filterable or c != "attribute_filter")
    slots: list[tuple[str, str]] = []
    for j in range(per_source):
        cat = cats[(index + j) % len(cats)]
        if cat == "cross_lingual":
            lang = "en" if vi_source else "vi"
        else:
            lang = "vi" if vi_source or (index + j) % 3 == 0 else "en"
        slots.append((cat, lang))
    return slots


def plan_quota(
    stats: Mapping[str, Mapping[str, int]],
    per_source: int,
    *,
    filterable: Collection[str] = (),
    vi_sources: Collection[str] = (),
) -> dict[str, list[tuple[str, str]]]:
    """Slots for EVERY source with documents or observations (pure); sources without data get none.

    ``stats`` is meta.json ``source_stats``. Sources are planned in sorted order so the rotation, and
    therefore the whole question set, is deterministic.
    """
    plan: dict[str, list[tuple[str, str]]] = {}
    with_data = [
        k
        for k in sorted(stats)
        if stats[k].get("documents", 0) + stats[k].get("observations", 0) > 0
    ]
    for i, key in enumerate(with_data):
        plan[key] = plan_source_slots(
            i, stats[key], per_source, filterable=key in filterable, vi_source=key in vi_sources
        )
    return plan


def coverage_report(
    entries: Sequence[tuple[str, str]],
    required: Collection[str],
    expected: Mapping[str, Collection[str]] | None = None,
) -> dict[str, object]:
    """Accepted questions per source and category, and the ``required`` sources with none (pure).

    ``entries`` are ``(source_key, category)`` per accepted question, one per source it uses. A
    source counts as uncovered when it has no entry outside ``CROSS_CATS``: cross-source questions
    must not hide a source whose own questions all failed validation. With ``expected`` (source key to the
    categories planned for it, matrix mode) the report also lists ``zero_slots``: ``<source>/<category>``
    pairs planned but with no accepted question.
    """
    per_source: dict[str, dict[str, int]] = {}
    for skey, cat in entries:
        by_cat = per_source.setdefault(skey, {})
        by_cat[cat] = by_cat.get(cat, 0) + 1
    zero = sorted(
        k for k in required if not any(c not in CROSS_CATS for c in per_source.get(k, {}))
    )
    report: dict[str, object] = {
        "sources": {
            k: {"accepted": sum(v.values()), "by_category": v}
            for k, v in sorted(per_source.items())
        },
        "zero_accepted": zero,
    }
    if expected is not None:
        report["zero_slots"] = sorted(
            f"{k}/{cat}"
            for k, cats in expected.items()
            for cat in set(cats)
            if per_source.get(k, {}).get(cat, 0) == 0
        )
    return report


# Every observation point counts, not only ``is_current``: the chat counts the whole series history
# (e.g. 17 BTCUSDT ticks in a day), and current-only counts gave wrong golds (2 instead of 17). Points are
# distinct observed_at values, so a re-collected revision of the same point is not counted twice.
_SERIES_SQL = """
SELECT s.provider, s.name, o.metric, coalesce(o.symbol, o.region, '') AS sub,
       max(o.unit) AS unit, count(DISTINCT o.observed_at) AS n,
       min(o.value) AS mn, max(o.value) AS mx,
       avg(o.value) AS av, (array_agg(o.value ORDER BY o.observed_at DESC))[1] AS latest,
       min(o.observed_at) AS first_at, max(o.observed_at) AS latest_at
FROM observations o JOIN sources s ON s.id = o.source_id
WHERE s.local_only IS FALSE AND o.value IS NOT NULL
GROUP BY s.provider, s.name, o.metric, coalesce(o.symbol, o.region, '')
"""

# A source with observations is counted by observations only: its documents mirror them one to one
# (cisa_kev: 200 + 200), and summing both doubled every day/month count.
# Observation points are counted by distinct (series, observed_at): a source that re-collects the same event
# stores one row per revision with the same observed_at (usgs: 36 rows for 9 events), and the fact sheet
# must count the event once. Tick series such as binance keep one distinct observed_at per tick, so they
# are unchanged.
_DAYS_SQL = """
SELECT provider, name, day, sum(n) AS n FROM (
  SELECT s.provider, s.name,
         count(DISTINCT (o.metric, coalesce(o.symbol, ''), coalesce(o.region, ''), o.observed_at)) AS n,
         to_char(o.observed_at AT TIME ZONE :tz, 'YYYY-MM-DD') AS day
  FROM observations o JOIN sources s ON s.id = o.source_id
  WHERE s.local_only IS FALSE GROUP BY 1, 2, 4
  UNION ALL
  SELECT s.provider, s.name, count(*) AS n,
         to_char(v.observed_at AT TIME ZONE :tz, 'YYYY-MM-DD') AS day
  FROM documents d
  JOIN document_versions v ON v.document_id = d.id AND v.version_number = d.current_version
  JOIN sources s ON s.id = d.source_id
  WHERE s.local_only IS FALSE
    AND NOT EXISTS (SELECT 1 FROM observations o2 WHERE o2.source_id = s.id)
  GROUP BY 1, 2, 4
) t GROUP BY provider, name, day
"""

# Rank inputs: the full current document content (bounded in Python by ``RANK_CONTENT_CHARS``) and every
# current observation with a value. Read-only.
_RANK_DOCS_SQL = """
SELECT s.provider, s.name, d.external_id, d.title, left(v.content, 4000) AS content
FROM documents d
JOIN document_versions v ON v.document_id = d.id AND v.version_number = d.current_version
JOIN sources s ON s.id = d.source_id
WHERE s.local_only IS FALSE AND d.external_id IS NOT NULL
"""

_RANK_OBS_SQL = """
SELECT s.provider, s.name, o.external_id, o.metric, coalesce(o.unit, '') AS unit,
       coalesce(o.symbol, o.region, to_char(o.observed_at AT TIME ZONE :tz, 'YYYY-MM-DD HH24:MI')) AS title,
       o.value
FROM observations o JOIN sources s ON s.id = o.source_id
WHERE s.local_only IS FALSE AND o.is_current AND o.value IS NOT NULL AND o.external_id IS NOT NULL
"""

_EDGES_SQL = """
SELECT provider, name, title, external_id, observed_at, rn_new, rn_old FROM (
  SELECT s.provider, s.name, d.title, d.external_id, v.observed_at,
         row_number() OVER (PARTITION BY s.id ORDER BY v.observed_at DESC) AS rn_new,
         row_number() OVER (PARTITION BY s.id ORDER BY v.observed_at ASC) AS rn_old
  FROM documents d
  JOIN document_versions v ON v.document_id = d.id AND v.version_number = d.current_version
  JOIN sources s ON s.id = d.source_id
  WHERE s.local_only IS FALSE
) t WHERE rn_new = 1 OR rn_old = 1
"""


def _source_rankings(
    docs: Sequence[tuple[str, str, str]], obs: Sequence[tuple[str, str, str, str, float]]
) -> list[RankFact]:
    """Rank facts of one source: its observations when it has any, else its document labels (pure).

    Observation sources mirror their observations as documents, so ranking the documents too would
    double the facts; observation ranking is the exact one.
    """
    return rank_observations(obs) if obs else rank_documents(docs)


async def load_fact_sheets(
    engine: AsyncEngine, stats: Mapping[str, Mapping[str, int]]
) -> dict[str, FactSheet]:
    """One exact fact sheet per source key in ``stats`` (meta.json ``source_stats``), via SQL.

    Aggregates run over the full current data, never a sample. Read-only I/O; connection or SQL
    errors propagate. Day and month buckets use the snapshot timezone (``Asia/Ho_Chi_Minh``).
    Each sheet also carries top-3/bottom-3 ranking facts per ``Label: number`` document label (or per
    observation metric) over the whole source, read from the full current content / current observations.
    """
    series: dict[str, list[SeriesFact]] = {}
    days: dict[str, dict[str, int]] = {}
    edges: dict[str, list[tuple[str, datetime, str, str]]] = {}
    rank_docs: dict[str, list[tuple[str, str, str]]] = {}
    rank_obs: dict[str, list[tuple[str, str, str, str, float]]] = {}
    async with engine.connect() as conn:
        for r in (await conn.execute(text(_SERIES_SQL))).all():
            series.setdefault(source_key(r.provider, r.name), []).append(
                SeriesFact(
                    label=f"{r.metric} {r.sub}".strip(),
                    n=int(r.n),
                    first_at=r.first_at,
                    latest_at=r.latest_at,
                    minimum=float(r.mn),
                    maximum=float(r.mx),
                    average=float(r.av),
                    latest=float(r.latest),
                    unit=r.unit or "",
                )
            )
        for r in (await conn.execute(text(_DAYS_SQL), {"tz": TZ_NAME})).all():
            days.setdefault(source_key(r.provider, r.name), {})[r.day] = int(r.n)
        for r in (await conn.execute(text(_EDGES_SQL))).all():
            label = "newest document" if r.rn_new == 1 else "oldest document"
            skey = source_key(r.provider, r.name)
            edges.setdefault(skey, []).append(
                (label, r.observed_at, r.title or "", f"{skey}/{r.external_id}")
            )
        for r in (await conn.execute(text(_RANK_DOCS_SQL))).all():
            key = source_key(r.provider, r.name)
            rank_docs.setdefault(key, []).append(
                (f"{key}/{r.external_id}", r.title or "", r.content)
            )
        for r in (await conn.execute(text(_RANK_OBS_SQL), {"tz": TZ_NAME})).all():
            key = source_key(r.provider, r.name)
            rank_obs.setdefault(key, []).append(
                (f"{key}/{r.external_id}", r.metric, r.unit, r.title or "", float(r.value))
            )
    return {
        key: build_fact_sheet(
            key,
            documents=int(st.get("documents", 0)),
            observations=int(st.get("observations", 0)),
            series=series.get(key, []),
            days=days.get(key, {}),
            edges=sorted(edges.get(key, []), reverse=True),
            rankings=_source_rankings(rank_docs.get(key, []), rank_obs.get(key, [])),
        )
        for key, st in stats.items()
    }
