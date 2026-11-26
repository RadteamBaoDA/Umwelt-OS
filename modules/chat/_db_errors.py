"""Model-visible SQL error text for Chat SQL mode: allowlisted statement-mistake SQLSTATEs only."""

from __future__ import annotations

from sqlalchemy.exc import DBAPIError

# Why an allowlist: raw database messages can echo row values or connection details, so only
# SQLSTATEs that mean "the model's own statement is wrong" (never data/constraint classes 22/23) are shown.
_MODEL_FIXABLE_SQLSTATES = frozenset(
    {"42883", "42703", "42804", "42846", "42725", "42601", "42803", "42P01"}
)
# undefined_function, undefined_column, datatype_mismatch, cannot_coerce, ambiguous_function,
# syntax_error, grouping_error, undefined_table
_MAX_ERROR_DETAIL_CHARS = 200
_UUID_HINT = (
    "id, source_id and document_version_id are uuid: no min/max/LIKE on them; pick one with "
    "(array_agg(document_version_id))[1]; filter a feed by provider = '<id>'"
)


def _fixable_sql_error(exc: BaseException) -> str | None:
    """Return the first line of the Postgres primary message for an allowlisted statement-mistake SQLSTATE.

    Walks ``DBAPIError.orig`` / ``__cause__`` (max 5 links) like :func:`_is_statement_timeout`. The text is
    the driver's ``message`` field (primary message only, so never DETAIL/HINT/CONTEXT), cut to its first
    line and 200 chars. Returns ``None`` for any other SQLSTATE, so data (22xxx) and constraint (23xxx)
    errors, which can echo row values, stay opaque.
    """
    seen: BaseException | None = exc
    matched: BaseException | None = None
    for _ in range(5):
        if seen is None:
            break
        if getattr(seen, "sqlstate", None) in _MODEL_FIXABLE_SQLSTATES:
            matched = matched or seen
            message = getattr(seen, "message", None)
            if isinstance(
                message, str
            ):  # asyncpg's own field; the SQLAlchemy wrapper only has str()
                return message.splitlines()[0][:_MAX_ERROR_DETAIL_CHARS] if message else None
        nxt = getattr(seen, "orig", None) if isinstance(seen, DBAPIError) else None
        seen = nxt or seen.__cause__
    if matched is None:
        return None
    lines = str(matched).splitlines()
    return lines[0][:_MAX_ERROR_DETAIL_CHARS] if lines else None
