"""Grouped observation aggregates for the chat collected-data tool (read-only query builder + runner)."""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import Numeric, and_, cast, desc, func, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from modules.knowledge.documents.public import DocumentReadProjection as Document
from modules.knowledge.documents.public import DocumentVersionReadProjection as DocumentVersion
from modules.knowledge.observations.public import ObservationReadProjection as Observation
from modules.sources.public import SourceReadProjection as Source

_GROUP_KEYS = ("provider", "metric", "symbol", "region", "unit", "currency")


def _round6(value: Any) -> float | None:
    """Float of an aggregate value rounded to 6 decimals (``None`` stays ``None``).

    Drops float tails such as ``414.52715777471`` that the model misreads as garbled digits. Pure.
    """
    return None if value is None else round(float(value), 6)


def round_floats(node: Any) -> Any:
    """Copy of a decoded tool payload with every float rounded for the model; the input is not mutated.

    Floats with ``|x| >= 1`` get 6 decimals (``436.55260120927`` becomes ``436.552601``, keeping the integer
    part of large values); smaller floats get 6 significant digits so tiny rates such as ``3.8691234e-05``
    keep their precision. Dicts and lists are walked recursively; ints (including ids), strings, bools and
    ``None`` pass through unchanged. NaN and infinity are returned as they are. Pure.
    """
    if isinstance(node, float):
        return round(node, 6) if abs(node) >= 1 else float(format(node, ".6g"))
    if isinstance(node, dict):
        return {k: round_floats(v) for k, v in node.items()}
    if isinstance(node, list):
        return [round_floats(v) for v in node]
    return node


async def _observation_total_count(session: AsyncSession, obs_filters: list[Any]) -> int:
    """Exact number of observation rows matching ``obs_filters`` (one read-only ``COUNT``).

    Takes the very filter list the grouped query uses (workspace, allowed-source, scope, supersession,
    date window), so it can never count rows the groups could not. It is the sum of every group's count,
    independent of the group ``LIMIT``.
    """
    stmt = select(func.count(Observation.id)).where(*obs_filters)
    return int((await session.execute(stmt)).scalar_one() or 0)


async def _document_total_count(session: AsyncSession, doc_filters: list[Any]) -> int:
    """Exact number of documents matching ``doc_filters`` (one read-only ``COUNT``).

    Counts over the same Document / Source / current-DocumentVersion join as the row select, because the
    filters (the date-window EXISTS in particular) reference ``DocumentVersion``. Takes the caller's
    workspace, source-scope and window filters unchanged, so it never counts a row the page could not show.
    """
    stmt = (
        select(func.count(Document.id))
        .join(
            Source,
            and_(Source.id == Document.source_id, Source.workspace_id == Document.workspace_id),
        )
        .join(
            DocumentVersion,
            and_(
                DocumentVersion.document_id == Document.id,
                DocumentVersion.version_number == Document.current_version,
            ),
        )
        .where(*doc_filters)
    )
    return int((await session.execute(stmt)).scalar_one() or 0)


def _document_columns() -> list[Any]:
    """Labelled document columns shared by the newest-first and ranked selects (one row shape for serialization)."""
    return [
        Document.id.label("document_id"),
        Document.source_id.label("source_id"),
        Source.provider.label("provider"),
        Source.name.label("source_name"),
        Document.title.label("title"),
        Document.canonical_url.label("url"),
        Document.published_at.label("published_at"),
        Document.observed_at.label("observed_at"),
        DocumentVersion.id.label("document_version_id"),
        func.left(DocumentVersion.content, 500).label("excerpt"),
    ]


def _label_number(content: Any, label: str) -> Any:
    """Numeric value of the first ``Label: <number>`` or prose ``, label <number>`` segment of ``content`` (NULL when absent).

    The label must start a record or follow ``;``, ``:``, ``,`` or a newline (a colon lets
    "Severity: Magnitude 7M" match); then comes ``:`` (optional whitespace) or spaces/tabs only, so
    ", lasting 18642 min" reads 18642.

    The label is ``re.escape``d and sent as a bound parameter, never inlined in SQL text. The capture
    group only matches ``-?digits(.digits)?`` so the ``::numeric`` cast cannot fail. The value must not be
    followed by a digit, underscore, a dot then a letter or digit, or letters then a digit: those mark an
    identifier (``arXiv:2611.31228v1`` is not the value 2611.31228). A glued unit letter ("7M", "18km")
    is allowed, so gdacs "Magnitude 7M" reads 7.
    The pattern has no nested quantifiers and uses a space/tab class (not a whitespace star) after the
    separator, so a run of newlines or spaces cannot trigger quadratic backtracking.
    """
    pattern = (
        r"(?i)(?:^|[;,:\n])[ \t]*"
        + re.escape(label)
        + r"(?::\s*|[ \t]+)(-?[0-9]+(?:\.[0-9]+)?)(?![0-9_]|\.[A-Za-z0-9]|[A-Za-z]+[0-9])"
    )
    return cast(func.substring(content, pattern), Numeric)


async def _select_ranked_documents(
    session: AsyncSession, doc_filters: list[Any], limit: int, *, label: str, descending: bool
) -> list[Any]:
    """Top ``limit + 1`` documents under ``doc_filters`` ordered by the number after ``label`` in the current content.

    Read-only, one SELECT over the same Document / Source / current-DocumentVersion joins and the caller's
    workspace, source, scope and window filters as :func:`_select_structured_documents`, so ranking covers
    the whole scoped set, never a sample. Rows without the label are excluded. Ties break newest-first.
    The caller trims to ``limit`` and flags truncation from the extra row.
    """
    value = _label_number(DocumentVersion.content, label)
    recency = func.coalesce(Document.observed_at, Document.created_at)
    stmt = (
        select(*_document_columns())
        .join(
            Source,
            and_(Source.id == Document.source_id, Source.workspace_id == Document.workspace_id),
        )
        .join(
            DocumentVersion,
            and_(
                DocumentVersion.document_id == Document.id,
                DocumentVersion.version_number == Document.current_version,
            ),
        )
        .where(*doc_filters, value.is_not(None))
        .order_by(value.desc() if descending else value.asc(), desc(recency), desc(Document.id))
        .limit(limit + 1)
    )
    return list((await session.execute(stmt)).all())


async def _select_structured_documents(
    session: AsyncSession, doc_filters: list[Any], limit: int, *, phrase_rank: Any = None
) -> list[Any]:
    """Select matching documents joined to source and current version (one SELECT), newest first per source.

    Rows are ranked newest-first inside each source (``row_number() OVER (PARTITION BY source_id)``) and
    the outer query orders by that rank before recency, so a call spanning several feeds is interleaved
    round-robin: a fast feed (news) cannot push a slow one (quakes) out of the ``limit`` window. With a
    single source the order is plain newest-first. Fetches ``limit + 1`` rows; the caller trims and flags truncation.

    ``phrase_rank`` (optional boolean expression from :func:`phrase_title_match`) ranks phrase-matching
    rows first inside each source, so an abbreviation-tolerant phrase hit beats a loose word-only hit.
    """
    recency = func.coalesce(Document.observed_at, Document.created_at)
    in_source_order = [desc(phrase_rank)] if phrase_rank is not None else []
    ranked = (
        select(
            *_document_columns(),
            recency.label("recency"),
            func.row_number()
            .over(partition_by=Document.source_id, order_by=[*in_source_order, desc(recency)])
            .label("source_rank"),
        )
        .join(
            Source,
            and_(
                Source.id == Document.source_id,
                Source.workspace_id == Document.workspace_id,
            ),
        )
        .join(
            DocumentVersion,
            and_(
                DocumentVersion.document_id == Document.id,
                DocumentVersion.version_number == Document.current_version,
            ),
        )
        .where(*doc_filters)
        .subquery()
    )
    stmt = (
        select(*(c for c in ranked.c if c.name not in ("recency", "source_rank")))
        .order_by(ranked.c.source_rank, desc(ranked.c.recency), desc(ranked.c.document_id))
        .limit(limit + 1)
    )
    return list((await session.execute(stmt)).all())


async def _observation_aggregates(
    session: AsyncSession, obs_filters: list[Any], limit: int
) -> list[dict[str, Any]]:
    """Run the grouped observation aggregate query and return JSON-ready aggregate rows.

    Read-only; one SELECT on ``session`` ordered by latest observation, fetching ``limit + 1`` groups (the
    caller trims and flags truncation). Groups are keyed by provider, metric, symbol, region, unit and
    currency. ``null_values`` counts rows whose value is NULL (excluded from avg/min/max/sum). Each row
    carries private ``_document_id``/``_version_id`` of its NEWEST observation, which the caller turns into
    a ``citation`` and removes (see ``_apply_aggregate_citations``).

    The aggregates themselves are unordered (hashable, no per-group arrays); the newest observation is then
    looked up by a ``LATERAL`` probe for each of the at most ``limit + 1`` groups under the same filters. An
    ordered ``array_agg`` here sorted every matching row and spilled to disk (~0.35 s at 350k rows).
    """
    keys = [getattr(Observation, k) for k in _GROUP_KEYS]
    groups = (
        select(
            *keys,
            func.count(Observation.id).label("row_count"),
            (func.count(Observation.id) - func.count(Observation.value)).label("null_count"),
            func.avg(Observation.value).label("avg_value"),
            func.min(Observation.value).label("min_value"),
            func.max(Observation.value).label("max_value"),
            func.sum(Observation.value).label("sum_value"),
            func.min(Observation.observed_at).label("first_observed_at"),
            func.max(Observation.observed_at).label("latest_observed_at"),
        )
        .where(*obs_filters)
        .group_by(*keys)
        .order_by(desc(func.max(Observation.observed_at)))
        .limit(limit + 1)
        .subquery("g")
    )
    newest = (
        select(Observation.document_id, Observation.document_version_id)
        .where(
            *obs_filters,
            *(getattr(Observation, k).is_not_distinct_from(groups.c[k]) for k in _GROUP_KEYS),
            Observation.observed_at == groups.c.latest_observed_at,
        )
        .order_by(Observation.accepted_at.desc())
        .limit(1)
        .lateral("newest")
    )
    agg_rows = (
        await session.execute(
            select(groups, newest.c.document_id, newest.c.document_version_id)
            .select_from(groups.outerjoin(newest, true()))
            .order_by(groups.c.latest_observed_at.desc())
        )
    ).all()
    return [
        {
            "provider": r.provider,
            "metric": r.metric,
            "symbol": r.symbol,
            "region": r.region,
            "unit": r.unit,
            "currency": r.currency,
            "count": int(r.row_count or 0),
            "null_values": int(r.null_count or 0),
            "avg": _round6(r.avg_value),
            "min": _round6(r.min_value),
            "max": _round6(r.max_value),
            "sum": _round6(r.sum_value),
            "first_observed_at": r.first_observed_at.isoformat() if r.first_observed_at else None,
            "latest_observed_at": r.latest_observed_at.isoformat()
            if r.latest_observed_at
            else None,
            "_document_id": r.document_id,
            "_version_id": r.document_version_id,
        }
        for r in agg_rows
    ]
