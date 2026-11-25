"""Eval-triage fixes: exact document count, owner-timezone SQL session, region name matching."""

from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from modules.chat import _db_aggregates, db_query
from modules.chat._db_attributes import available_series, region_predicate
from modules.knowledge.observations.public import ObservationReadProjection as Observation


class _CountSession:
    """Session stub: records statements, returns a fixed scalar for COUNT."""

    def __init__(self, n: int) -> None:
        self.n = n
        self.stmts: list[object] = []

    async def execute(self, stmt: object) -> SimpleNamespace:
        self.stmts.append(stmt)
        return SimpleNamespace(
            scalar_one=lambda: self.n,
            scalars=lambda: SimpleNamespace(all=lambda: []),
            all=lambda: [],
        )


@pytest.mark.asyncio
async def test_document_total_count_counts_over_joined_current_versions() -> None:
    """The exact count uses the same joins as the row select (date-window EXISTS needs DocumentVersion)."""
    session = _CountSession(30)
    got = await _db_aggregates._document_total_count(session, [])  # type: ignore[arg-type]
    assert got == 30
    sql = str(session.stmts[0].compile(dialect=postgresql.dialect()))  # type: ignore[attr-defined]
    assert "count(" in sql and "JOIN" in sql and "document_versions" in sql


def _doc_row() -> SimpleNamespace:
    return SimpleNamespace(document_id=uuid4(), document_version_id=uuid4())


@pytest.mark.asyncio
@pytest.mark.parametrize(("aggregation", "expect_key"), [("count", True), ("none", False)])
async def test_structured_documents_report_exact_count_only_for_count(
    monkeypatch: pytest.MonkeyPatch, aggregation: str, expect_key: bool
) -> None:
    """aggregation=count with documents adds document_count beyond the page limit; none leaves it out."""
    rows = [_doc_row() for _ in range(26)]  # limit 25 + 1 extra row

    async def fake_select(_s: object, _f: object, _l: int) -> list[object]:
        return rows

    async def fake_count(_s: object, _f: object) -> int:
        return 30

    async def fake_register(*_a: object, **_k: object) -> dict:
        return {}

    async def fake_attrs(*_a: object, **_k: object) -> dict:
        return {}

    monkeypatch.setattr(db_query, "_select_structured_documents", fake_select)
    monkeypatch.setattr(db_query, "_document_total_count", fake_count)
    monkeypatch.setattr(db_query, "_register_evidence_for_versions", fake_register)
    monkeypatch.setattr(db_query, "fetch_attributes", fake_attrs)
    monkeypatch.setattr(db_query, "serialize_documents", lambda *_a: [])
    args = db_query.QueryCollectedDataArgs(
        target="documents", aggregation=aggregation, limit=25, providers=["bbc_world"]
    )
    out = json.loads(
        await db_query._execute_structured_mode(
            _CountSession(0),  # type: ignore[arg-type]
            args,
            workspace_id=uuid4(),
            allowed_source_ids=[uuid4()],
            date_from=None,
            date_to=None,
            evidence_list=[],
        )
    )
    assert ("document_count" in out) is expect_key
    if expect_key:
        assert out["document_count"] == 30


@pytest.mark.asyncio
async def test_sql_reader_sets_owner_timezone_before_query(monkeypatch: pytest.MonkeyPatch) -> None:
    """The reader session gets set_config('TimeZone', :tz, true) with a bound tz before the user SQL."""
    calls: list[tuple[str, object]] = []

    class _Conn:
        async def execute(self, stmt: object, params: object = None) -> SimpleNamespace:
            calls.append((str(stmt), params))
            return SimpleNamespace(
                scalar_one=lambda: 7, mappings=lambda: SimpleNamespace(all=lambda: [])
            )

        async def rollback(self) -> None:
            return None

    class _Ctx:
        async def __aenter__(self) -> _Conn:
            return _Conn()

        async def __aexit__(self, *_a: object) -> None:
            return None

    class _Engine:
        def connect(self) -> _Ctx:
            return _Ctx()

    class _AppEngine:
        def begin(self) -> _Ctx:
            return _Ctx()

    monkeypatch.setattr(db_query, "_reader_engine", lambda: _Engine())
    await db_query._run_sql_as_reader(
        "SELECT 1",
        app_engine=_AppEngine(),  # type: ignore[arg-type]
        workspace_id=uuid4(),
        allowed_source_ids=[],
        max_rows=1,
        timezone="Asia/Ho_Chi_Minh",
    )
    tz_calls = [i for i, (s, _p) in enumerate(calls) if "set_config" in s]
    assert len(tz_calls) == 1
    assert calls[tz_calls[0]][1] == {"tz": "Asia/Ho_Chi_Minh"}
    assert tz_calls[0] < max(i for i, (s, _p) in enumerate(calls) if "SELECT * FROM" in s)


def _region_sql(region: str) -> str:
    return str(
        region_predicate(Observation, region).compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )


def test_region_name_matches_by_substring_but_short_codes_stay_exact() -> None:
    """'Emirates' reaches 'United Arab Emirates'; a code of 3 chars or less never becomes a substring."""
    assert "LIKE" in _region_sql("Emirates").upper()
    assert "LIKE" not in _region_sql("US").upper()
    assert "= 'US'" in _region_sql("us")


@pytest.mark.asyncio
async def test_available_series_filters_by_providers() -> None:
    """The discovery list is restricted to the requested providers so it is not cut before them."""
    session = _CountSession(0)
    await available_series(
        session,  # type: ignore[arg-type]
        workspace_id=uuid4(),
        allowed_source_ids=[uuid4()],
        source_scopes=None,
        providers=["IOda"],
    )
    sql = str(
        session.stmts[0].compile(  # type: ignore[attr-defined]
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "'ioda'" in sql


def test_aggregate_float_tails_are_rounded_and_prompt_requires_querying() -> None:
    """Aggregates round to 6 decimals; the follow-up note tells the model to query numeric questions."""
    from modules.chat._worker.setup import _FOLLOWUP_DATA_NOTE

    assert _db_aggregates._round6(414.52715777471234) == 414.527158
    assert _db_aggregates._round6(None) is None
    assert "call the query tool before answering" in _FOLLOWUP_DATA_NOTE
