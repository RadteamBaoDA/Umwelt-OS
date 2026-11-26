"""Matrix planning, dev/holdout split and extra-CSV merge for the real-data question drafter (pure).

``draft_real --matrix`` asks one question per category that fits each source's data kind instead of a
fixed number per source. This module holds the parts that need no model, DB or ``Sample``: which
(category, language) slots each source gets, the deterministic split of a question id, and appending
hand-written rows from another CSV (for example ``edge_cases.csv``).
"""

from __future__ import annotations

import csv
import hashlib
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path

BIG_SOURCE_ROWS = 300  # documents + observations; such a source gets two questions per big category
BIG_CATS = frozenset({"latest_value", "range_aggregate", "ranking"})
MATRIX_MULTI = 20
MATRIX_EMPTY = 15
HOLDOUT_SHARE = 3  # of 10 hash buckets
OPTIONAL_EXTRA_COLUMNS = frozenset({"evidence_preview", "history", "split", "min_recall"})


def split_for(row_id: str) -> str:
    """``"holdout"`` for about 30% of ids, else ``"dev"``; stable across runs and machines (pure).

    The bucket is ``int(sha1(id)) % 10``; below ``HOLDOUT_SHARE`` is holdout. SHA-1 is only a stable
    spreader here, not a security measure.
    """
    digest = hashlib.sha1(row_id.encode("utf-8"), usedforsecurity=False).hexdigest()
    return "holdout" if int(digest, 16) % 10 < HOLDOUT_SHARE else "dev"


def matrix_categories(
    stats: Mapping[str, int], *, filterable: bool, rankable: bool
) -> tuple[str, ...]:
    """Categories that fit one source's data kind, in a fixed order (pure).

    Observation sources (``stats["observations"] > 0``) get latest_value, range_aggregate,
    relative_time, attribute_filter, paraphrase, cross_lingual; documents-only sources get
    latest_value, paraphrase, cross_lingual, relative_time, range_aggregate (a count question) and
    attribute_filter only when ``filterable``. ``ranking`` is added when ``rankable``.
    """
    cats: tuple[str, ...]
    if stats.get("observations", 0) > 0:
        cats = (
            "latest_value",
            "range_aggregate",
            "relative_time",
            "attribute_filter",
            "paraphrase",
            "cross_lingual",
        )
    else:
        cats = ("latest_value", "paraphrase", "cross_lingual", "relative_time", "range_aggregate")
        if filterable:
            cats += ("attribute_filter",)
    return cats + (("ranking",) if rankable else ())


def plan_matrix(
    stats: Mapping[str, Mapping[str, int]],
    *,
    filterable: Collection[str] = (),
    vi_sources: Collection[str] = (),
    rankable: Collection[str] = (),
) -> dict[str, list[tuple[str, str]]]:
    """``(category, lang)`` slots for EVERY source with data: one per fitting category (pure).

    A source with at least ``BIG_SOURCE_ROWS`` rows gets a second slot for each ``BIG_CATS`` category.
    Vietnamese sources ask in vi, others alternate (about a third vi); cross_lingual asks in the
    language opposite to the rows. Sources are planned in sorted order, so the plan is deterministic.
    """
    plan: dict[str, list[tuple[str, str]]] = {}
    for i, key in enumerate(k for k in sorted(stats) if _rows(stats[k]) > 0):
        cats = matrix_categories(stats[key], filterable=key in filterable, rankable=key in rankable)
        if _rows(stats[key]) >= BIG_SOURCE_ROWS:
            cats += tuple(c for c in cats if c in BIG_CATS)
        vi = key in vi_sources
        plan[key] = [(c, _slot_lang(c, vi, i + j)) for j, c in enumerate(cats)]
    return plan


def _rows(stats: Mapping[str, int]) -> int:
    """Documents plus observations of one source (pure)."""
    return stats.get("documents", 0) + stats.get("observations", 0)


def _slot_lang(cat: str, vi_source: bool, n: int) -> str:
    """Question language of slot number ``n`` (pure); cross_lingual is opposite to the source rows."""
    if cat == "cross_lingual":
        return "en" if vi_source else "vi"
    return "vi" if vi_source or n % 3 == 0 else "en"


def merge_extra(
    rows: Sequence[Mapping[str, str]], extra_path: Path, columns: Sequence[str]
) -> tuple[list[dict[str, str]], list[str]]:
    """``rows`` plus the rows of ``extra_path`` (utf-8-sig CSV), as ``columns`` rows, and notes.

    The extra file must carry every column of ``columns`` except ``OPTIONAL_EXTRA_COLUMNS`` and no
    column outside ``columns``; otherwise ValueError names the problem. Rows with a blank or already
    used id are skipped with a note (first one wins); a blank ``split`` is filled by ``split_for``.
    Blank cells of absent optional columns stay blank.
    """
    with extra_path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        header = set(reader.fieldnames or ())
        extra = list(reader)
    missing = sorted(set(columns) - OPTIONAL_EXTRA_COLUMNS - header)
    unknown = sorted(header - set(columns))
    if missing or unknown:
        raise ValueError(f"{extra_path.name}: missing columns {missing}, unknown columns {unknown}")
    out = [dict(r) for r in rows]
    seen = {r["id"] for r in out}
    notes: list[str] = []
    for row in extra:
        rid = (row.get("id") or "").strip()
        if not rid or rid in seen:
            notes.append(f"{extra_path.name}: skipped row with blank or duplicate id {rid!r}")
            continue
        seen.add(rid)
        merged = {c: (row.get(c) or "") for c in columns}
        merged["split"] = merged["split"].strip() or split_for(rid)
        out.append(merged)
    return out, notes
