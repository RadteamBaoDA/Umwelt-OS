"""Tool schema for ``query_collected_data``: the JSON-schema parameters and the OpenAI-compatible spec.

Pure data builders (no I/O). ``modules.chat.db_query`` re-exports the public names, so importers
keep using ``db_query``.
"""

from __future__ import annotations

from typing import Any

from modules.chat._db_errors import DOCUMENT_COLUMNS, OBSERVATION_COLUMNS

TOOL_QUERY_COLLECTED_DATA = "query_collected_data"

_DATA_SEMANTICS_NOTE = (
    "observed_at is UTC business time (the period start for daily/annual series); "
    "a series point is one observed_at (earlier ticks of a price series are history, not superseded); "
    "date-only date_from/date_to are the owner's local days (date_to includes the whole day); "
    "value may be NULL for event rows."
)


def _db_query_parameter_properties(sql_enabled: bool = True) -> dict[str, Any]:
    """Return the JSON-schema ``properties`` for the ``query_collected_data`` tool parameters.

    Args:
        sql_enabled: When False the ``sql`` mode and the ``sql_query`` parameter are omitted entirely.

    Returns:
        A fresh dict per call so callers cannot mutate shared module state.
    """
    props = _db_query_base_properties()
    if not sql_enabled:
        props["mode"] = {
            "type": "string",
            "enum": ["structured"],
            "description": "Use 'structured' for parameterized filters/aggregations.",
        }
        del props["sql_query"]
    return props


def _db_query_base_properties() -> dict[str, Any]:
    """Return the full (SQL-enabled) parameter ``properties`` dict, fresh per call."""
    return {
        "mode": {
            "type": "string",
            "enum": ["structured", "sql"],
            "description": "Use 'structured' for parameterized filters/aggregations or 'sql' for custom SELECT queries over scoped_observations / scoped_documents.",
        },
        "target": {
            "type": "string",
            "enum": ["observations", "documents", "both"],
            "description": "Which collected tables to query in structured mode. Event and news feeds only have documents; documents are added automatically when a requested provider is not a measurement provider. Each row carries `attributes` (provider facts such as quake depth, CVE vendor, season/episode, OHLC; a metric such as cve_base_score is a scoped_observations `metric` value, not an attribute), and observations carry `latitude`/`longitude` and `source_name` (the owner's label, often the only place name). For TV/media rows the air or release time is `attributes.release_date`, not `observed_at` (collection time). published_at is often NULL for feeds: for 'collected' or when it is empty use observed_at, and filter a feed by provider, not by URL. An empty observation result lists `available_series` to retry with valid provider/metric/symbol/region.",
        },
        "providers": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Optional provider IDs, matched exactly (e.g. ['binance', 'world_bank', 'emsc_quakes', 'vnexpress_business']). Several providers may be queried in one call; results are shared across them.",
        },
        "metrics": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Optional metric names for measurement providers (e.g. ['price', 'temperature_2m']).",
        },
        "symbols": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Optional market/asset symbols (e.g. ['BTCUSDT', 'ETHUSDT', 'USD']).",
        },
        "region": {
            "type": "string",
            "description": "Optional region filter as stored: a full country or place name (e.g. 'United Arab Emirates', 'Viet Nam'); short codes only where the provider stores codes (oecd_cli 'USA'). Names longer than 3 characters match as a case-insensitive substring.",
        },
        "text_query": {
            "type": "string",
            "description": "Optional keyword match against document headline/body text only, ignoring Vietnamese accents ('gia vang' matches 'giá vàng'); it does not match provider or topic names (event feeds hold region, magnitude and depth, not the word 'earthquake'). Prefer providers=[...] to select a feed. Every word must appear (AND). Use the document's language: Vietnamese feeds need Vietnamese words ('no khi gas'), English feeds English ones; with no hit retry with one distinctive word or a synonym (blast/explosion) before saying nothing exists.",
        },
        "date_from": {
            "type": "string",
            "description": "Optional ISO-8601 start timestamp or YYYY-MM-DD date. A date-only value is the start of that day in the owner's timezone; a timestamp without offset is also read in the owner's timezone.",
        },
        "date_to": {
            "type": "string",
            "description": "Optional ISO-8601 end timestamp or YYYY-MM-DD date. A date-only value includes that whole local day (owner's timezone).",
        },
        "current_only": {
            "type": "boolean",
            "description": "When true (default), hide a row only when a newer revision of the same series point (same observed_at) exists, so every observed_at of a price or rate series stays visible as history. Set false to also return superseded revisions. Aggregations always use this rule.",
        },
        "aggregation": {
            "type": "string",
            "enum": ["none", "avg", "min", "max", "sum", "count"],
            "description": "Optional SQL aggregation over observation values grouped by provider, metric, symbol, unit. Without date_from/date_to it covers the last 90 days (the result says so). With target documents, count returns document_count (exact, same filters).",
        },
        "rank_by": {
            "type": "string",
            "description": "Rank documents of a feed over ALL matching rows by the number that follows this label in the record text, e.g. 'Views' (wikipedia_mostread, wikipedia_top_views), 'Max elevation' (satnogs_observations), 'Magnitude' or 'Depth (km)' (emsc_quakes). Use it for highest/lowest/most/top-N questions with limit = N; rows lacking the label are skipped. Never take the max/min of a sample. For measurement providers whose records hold the number as the observation value (e.g. usgs magnitude), rank_by ranks observation values when no record text has the label. Leave date_from/date_to empty unless the question names a period; highest, longest or top-N without a period means all collected data.",
        },
        "rank_order": {
            "type": "string",
            "enum": ["desc", "asc"],
            "description": "desc (default) = highest first; asc = lowest first.",
        },
        "sql_query": {
            "type": "string",
            "description": (
                "Read-only SELECT query when mode='sql'. Must query ONLY `scoped_observations` "
                "and/or `scoped_documents` (no semicolons, comments, or DDL/DML). The SQL session TimeZone is the owner's timezone, so date_trunc and date literals use local days. "
                "Columns id, source_id and document_version_id are uuid (no min/max/LIKE on them); filter a feed with provider = '<id>' and get a row's version with (array_agg(document_version_id))[1]."
            ),
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 50,
            "description": "Maximum rows to return (1-50, default 25).",
        },
    }


def build_db_query_tool_spec(*, sql_enabled: bool = True) -> dict[str, Any]:
    """Return the OpenAI-compatible function tool specification for ``query_collected_data``.

    Args:
        sql_enabled: False hides ``mode='sql'`` (enum, ``sql_query`` and the view documentation) when the
            reader DSN is not configured, so the model is never offered a mode that cannot run. The default
            keeps the full spec byte-stable.

    Returns:
        Tool specification dictionary for the model gateway.
    """
    if not sql_enabled:
        return {
            "type": "function",
            "function": {
                "name": TOOL_QUERY_COLLECTED_DATA,
                "description": (
                    "Query the workspace's collected realtime and near-realtime datasource database "
                    "using parameterized 'structured' filters and aggregations. "
                    "Measurement providers (prices, rates, weather, macro series) store numeric rows in "
                    "observations. News and event feeds (earthquake, alert and news providers) store "
                    "documents only, so use target='documents' or 'both' for them; observations are empty "
                    "for those providers (e.g. emsc_quakes is documents-only; usgs is a measurement provider). "
                    + _DATA_SEMANTICS_NOTE
                ),
                "parameters": {
                    "type": "object",
                    "properties": _db_query_parameter_properties(sql_enabled=False),
                },
            },
        }
    return {
        "type": "function",
        "function": {
            "name": TOOL_QUERY_COLLECTED_DATA,
            "description": (
                "Query the workspace's collected realtime and near-realtime datasource database "
                "(PostgreSQL observations & documents + connector snapshot metadata). "
                "Supports 'structured' filter/aggregation mode and 'sql' read-only SELECT mode "
                "against the pre-scoped views `scoped_observations` "
                f"(columns: {OBSERVATION_COLUMNS}; "
                "a row is hidden only when a newer revision of the same observed_at exists) "
                "and `scoped_documents` "
                f"(columns: {DOCUMENT_COLUMNS}). "
                "Measurement providers (prices, rates, weather, macro series) store numeric rows in "
                "observations. News and event feeds (earthquake, alert and news providers) store "
                "documents only, so use target='documents' or 'both' for them; observations are empty "
                "for those providers (e.g. emsc_quakes is documents-only; usgs is a measurement provider). "
                "To rank a document feed by a number in its text (Views, Rank, Max elevation, "
                "Magnitude), use structured mode with rank_by and rank_order; do not take the maximum "
                "of a sample. " + _DATA_SEMANTICS_NOTE
            ),
            "parameters": {
                "type": "object",
                "properties": _db_query_parameter_properties(),
            },
        },
    }
