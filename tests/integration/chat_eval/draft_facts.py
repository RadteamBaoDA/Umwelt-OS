"""SQL-exact fact sheets, per-source quota planning and coverage for the real-data question drafter.

The drafter used to let the model compute aggregates from a 40-row sample, so counts, minima and
averages were often wrong. Here every aggregate figure comes from SQL over the FULL data
(``load_fact_sheets``), is shown to the model as a fact sheet, and a drafted aggregate figure that is
not one of those numbers is rejected (``fact_reasons``). Read-only: SELECTs only.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.chat_eval.snapshot_meta import TZ_NAME, source_key

AGGREGATE_CATS = frozenset({"range_aggregate"})  # figures validated against the fact sheet only
CROSS_CATS = frozenset({"multi_source", "empty"})  # not attributable to one source
DOC_CATS = ("latest_value", "paraphrase", "cross_lingual", "attribute_filter", "relative_time")
OBS_CATS = ("latest_value", "range_aggregate", "relative_time", "attribute_filter")
MAX_SERIES = 25  # series lines per source in a fact sheet
MAX_DAYS = 31  # newest per-day count lines per source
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
class FactSheet:
    """The exact facts of one source: prompt ``lines`` and every number they state, ``figures``."""

    source_key: str
    lines: tuple[str, ...]
    figures: tuple[float, ...]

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


def build_fact_sheet(
    skey: str,
    *,
    documents: int,
    observations: int,
    series: Sequence[SeriesFact],
    days: Mapping[str, int],
    edges: Sequence[tuple[str, datetime, str]],
) -> FactSheet:
    """Assemble a source's fact sheet from SQL results (pure).

    ``days`` maps ``YYYY-MM-DD`` (snapshot timezone) to an observation count, or a document count for a
    source without observations; month counts are summed from it,
    and only the ``MAX_DAYS`` newest days are listed. ``edges`` are ``(label, time, title)`` for the
    newest and oldest document. Every number written into a line is also in ``figures``.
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
    lines += [f"{label}: {_local(at)} :: {title}" for label, at, title in edges]
    return FactSheet(skey, tuple(lines), tuple(float(f) for f in figures))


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
    entries: Sequence[tuple[str, str]], required: Collection[str]
) -> dict[str, object]:
    """Accepted questions per source and category, and the ``required`` sources with none (pure).

    ``entries`` are ``(source_key, category)`` per accepted question, one per source it uses. A
    source counts as uncovered when it has no entry outside ``CROSS_CATS``: cross-source questions
    must not hide a source whose own questions all failed validation.
    """
    per_source: dict[str, dict[str, int]] = {}
    for skey, cat in entries:
        by_cat = per_source.setdefault(skey, {})
        by_cat[cat] = by_cat.get(cat, 0) + 1
    zero = sorted(
        k for k in required if not any(c not in CROSS_CATS for c in per_source.get(k, {}))
    )
    return {
        "sources": {
            k: {"accepted": sum(v.values()), "by_category": v}
            for k, v in sorted(per_source.items())
        },
        "zero_accepted": zero,
    }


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

_EDGES_SQL = """
SELECT provider, name, title, observed_at, rn_new, rn_old FROM (
  SELECT s.provider, s.name, d.title, v.observed_at,
         row_number() OVER (PARTITION BY s.id ORDER BY v.observed_at DESC) AS rn_new,
         row_number() OVER (PARTITION BY s.id ORDER BY v.observed_at ASC) AS rn_old
  FROM documents d
  JOIN document_versions v ON v.document_id = d.id AND v.version_number = d.current_version
  JOIN sources s ON s.id = d.source_id
  WHERE s.local_only IS FALSE
) t WHERE rn_new = 1 OR rn_old = 1
"""


async def load_fact_sheets(
    engine: AsyncEngine, stats: Mapping[str, Mapping[str, int]]
) -> dict[str, FactSheet]:
    """One exact fact sheet per source key in ``stats`` (meta.json ``source_stats``), via SQL.

    Aggregates run over the full current data, never a sample. Read-only I/O; connection or SQL
    errors propagate. Day and month buckets use the snapshot timezone (``Asia/Ho_Chi_Minh``).
    """
    series: dict[str, list[SeriesFact]] = {}
    days: dict[str, dict[str, int]] = {}
    edges: dict[str, list[tuple[str, datetime, str]]] = {}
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
            edges.setdefault(source_key(r.provider, r.name), []).append(
                (label, r.observed_at, r.title or "")
            )
    return {
        key: build_fact_sheet(
            key,
            documents=int(st.get("documents", 0)),
            observations=int(st.get("observations", 0)),
            series=series.get(key, []),
            days=days.get(key, {}),
            edges=sorted(edges.get(key, []), reverse=True),
        )
        for key, st in stats.items()
    }
