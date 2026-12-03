"""Eval-triage fixes: exact document count, owner-timezone SQL session, region name matching."""

from __future__ import annotations

import json
import re
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from modules.chat import _db_aggregates, db_query
from modules.chat._db_attributes import available_series, region_predicate
from modules.knowledge.documents.public import DocumentReadProjection as Document
from modules.knowledge.documents.public import DocumentVersionReadProjection as DocumentVersion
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


def test_rank_by_label_rejects_regex_metacharacters() -> None:
    """rank_by is a plain label: regex metacharacters are rejected, real labels pass."""
    with pytest.raises(ValidationError):
        db_query.QueryCollectedDataArgs(rank_by="Views|.*")
    assert db_query.QueryCollectedDataArgs(rank_by="Depth (km)").rank_by == "Depth (km)"
    assert db_query.QueryCollectedDataArgs(rank_by="Max elevation").rank_order == "desc"


def test_label_number_pattern_is_bound_and_escaped() -> None:
    """The label travels as a bound, re.escape'd pattern parameter, never as SQL text."""
    expr = _db_aggregates._label_number(DocumentVersion.content, "Max elevation")
    compiled = expr.compile(dialect=postgresql.dialect())
    assert "substring(" in str(compiled).lower()
    assert "Max elevation" not in str(compiled)
    assert (
        r"(?i)(?:^|[;,:\n])[ \t]*Max\ elevation(?::\s*|[ \t]+)(-?[0-9]+(?:\.[0-9]+)?)"
        r"(?![0-9_]|\.[A-Za-z0-9]|[A-Za-z]+[0-9])" in compiled.params.values()
    )


def _label_pattern(label: str) -> str:
    expr = _db_aggregates._label_number(DocumentVersion.content, label)
    return next(
        v for v in expr.compile(dialect=postgresql.dialect()).params.values() if isinstance(v, str)
    )


def test_label_number_reads_prose_label_after_comma() -> None:
    text = (
        "Internet outage signal in Seychelles (bgp), started 2026-11-11T17:30:00+00:00, "
        "lasting 18642 min"
    )
    match = re.search(_label_pattern("lasting"), text)
    assert match is not None and match.group(1) == "18642"


def test_undefined_column_error_lists_view_columns() -> None:
    out = json.loads(
        db_query._query_error_result(_wrapped("42703", 'column "excerpt" does not exist'))
    )
    assert "content_excerpt" in out["hint"]


def test_label_number_pattern_is_linear_on_long_input() -> None:
    """The extraction regex has no nested quantifiers: a long hostile text matches in linear time."""
    pattern = _label_pattern("Views")
    text = ";" + " " * 50_000 + "Views:" + " " * 50_000 + "x" + "1" * 50_000
    start = time.perf_counter()
    re.search(pattern, text)
    re.search(pattern, "\n" * 50_000 + "; " * 20_000)
    re.search(pattern, "," + " " * 50_000 + "Views" + " " * 50_000 + "x")
    re.search(pattern, ", " * 30_000 + "Views" + "\t" * 30_000)
    assert time.perf_counter() - start < 2.0


def _rank_fakes(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    seen: dict[str, object] = {}

    async def fake_plain(*_a: object, **_k: object) -> list[object]:
        seen["plain"] = True
        return []

    async def fake_ranked(_s: object, _f: object, _l: int, **kw: object) -> list[object]:
        seen["ranked"] = kw
        return [_doc_row()]

    async def fake_register(*_a: object, **_k: object) -> dict:
        return {}

    async def fake_attrs(*_a: object, **_k: object) -> dict:
        return {}

    monkeypatch.setattr(db_query, "_select_structured_documents", fake_plain)
    monkeypatch.setattr(db_query, "_select_ranked_documents", fake_ranked)
    monkeypatch.setattr(db_query, "_register_evidence_for_versions", fake_register)
    monkeypatch.setattr(db_query, "fetch_attributes", fake_attrs)
    monkeypatch.setattr(db_query, "serialize_documents", lambda *_a: [])
    return seen


async def _run_structured(args: db_query.QueryCollectedDataArgs) -> dict:
    return json.loads(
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


@pytest.mark.asyncio
async def test_rank_by_orders_documents_by_label_value(monkeypatch: pytest.MonkeyPatch) -> None:
    """rank_by routes to the ranked selector (asc for rank_order=asc) and reports ranked_by."""
    seen = _rank_fakes(monkeypatch)
    args = db_query.QueryCollectedDataArgs(
        target="documents", providers=["satnogs_observations"], rank_by="Max elevation",
        rank_order="asc", limit=1,
    )  # fmt: skip
    out = await _run_structured(args)
    assert "plain" not in seen
    assert seen["ranked"] == {"label": "Max elevation", "descending": False}
    assert out["ranked_by"]["label"] == "Max elevation"
    assert out["ranked_by"]["order"] == "asc"


@pytest.mark.asyncio
async def test_rank_by_forces_documents_for_observation_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """rank_by with target='observations' still runs the document collector."""
    seen = _rank_fakes(monkeypatch)
    await _run_structured(db_query.QueryCollectedDataArgs(target="observations", rank_by="Views"))
    assert "ranked" in seen


@pytest.mark.asyncio
async def test_ranked_documents_select_keeps_scope_filters_and_binds_label() -> None:
    """The ranked SELECT applies the caller's filters, requires the label, orders by the parsed number."""
    session = _CountSession(0)
    marker = Document.workspace_id == uuid4()
    await _db_aggregates._select_ranked_documents(
        session,
        [marker],
        3,
        label="Views",
        descending=True,  # type: ignore[arg-type]
    )
    stmt = session.stmts[0]
    sql = str(stmt.compile(dialect=postgresql.dialect()))  # type: ignore[attr-defined]
    assert "workspace_id" in sql and "IS NOT NULL" in sql and "ORDER BY" in sql
    assert "Views" not in sql


def test_tool_spec_documents_rank_by() -> None:
    """The tool schema offers rank_by/rank_order and no longer teaches the regex SQL recipe."""
    props = db_query._db_query_parameter_properties()
    assert "rank_by" in props and "rank_order" in props
    spec = db_query.build_db_query_tool_spec(sql_enabled=True)
    assert "substring(content_excerpt" not in json.dumps(spec)


def test_sql_description_mentions_uuid_columns() -> None:
    """The sql_query description warns that id columns are uuid and shows the safe idioms."""
    desc = db_query._db_query_parameter_properties()["sql_query"]["description"]
    assert "uuid" in desc and "array_agg(document_version_id)" in desc


class _PgError(Exception):
    """Driver error stub carrying asyncpg-style ``sqlstate`` and primary ``message``."""

    def __init__(self, sqlstate: str, message: str) -> None:
        super().__init__(f"{message}\nDETAIL: secret")
        self.sqlstate = sqlstate
        self.message = message


def _wrapped(sqlstate: str, message: str) -> Exception:
    from sqlalchemy.exc import DBAPIError

    return DBAPIError("SELECT 1", None, _PgError(sqlstate, message))


def test_fixable_sql_error_reports_postgres_message() -> None:
    """Allowlisted SQLSTATE returns the primary message and the uuid hint."""
    out = json.loads(
        db_query._query_error_result(_wrapped("42883", "function min(uuid) does not exist"))
    )
    assert out["error"] == "query_failed: function min(uuid) does not exist"
    assert "array_agg" in out["hint"]


def test_data_exception_stays_opaque() -> None:
    """22P02 can echo an input value, so it keeps the generic error."""
    out = json.loads(
        db_query._query_error_result(_wrapped("22P02", 'invalid input syntax for type uuid: "x"'))
    )
    assert out["error"] == "query_execution_failed: DBAPIError"


def test_fixable_sql_error_truncates_and_drops_detail() -> None:
    """Long messages are cut to 200 chars; DETAIL lines never appear."""
    out = json.loads(db_query._query_error_result(_wrapped("42601", "x" * 500 + "\nDETAIL: v")))
    assert len(out["error"]) == len("query_failed: ") + 200
    assert "DETAIL" not in out["error"] and "hint" not in out


def test_label_number_does_not_read_identifiers_as_values() -> None:
    """An identifier such as ``arXiv:2611.31228v1`` is not the value 2611.31228 (trailing id chars)."""
    expr = _db_aggregates._label_number(DocumentVersion.content, "arXiv")
    pattern = next(
        v for v in expr.compile(dialect=postgresql.dialect()).params.values() if isinstance(v, str)
    )
    assert re.search(pattern, "arXiv:2611.31228v1") is None
    assert re.search(pattern, "arXiv:2611.31228.5") is None
    assert re.search(pattern, "arXiv: 12.5 km") is not None  # a real value still matches
    assert re.search(pattern, "arXiv:12.5 km").group(1) == "12.5"  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_rank_by_falls_back_to_observation_values_when_no_document_ranks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A measurement feed whose record text lacks the label ranks its observation values when no document ranks."""
    _rank_fakes(monkeypatch)

    async def fake_no_rank(*_a: object, **_k: object) -> list[object]:
        return []

    monkeypatch.setattr(db_query, "_select_ranked_documents", fake_no_rank)
    session = _CountSession(0)
    args = db_query.QueryCollectedDataArgs(
        target="documents", providers=["usgs"], rank_by="Magnitude", rank_order="asc", limit=3
    )
    out = json.loads(
        await db_query._execute_structured_mode(
            session,  # type: ignore[arg-type]
            args,
            workspace_id=uuid4(),
            allowed_source_ids=[uuid4()],
            date_from=None,
            date_to=None,
            evidence_list=[],
        )
    )
    assert (
        out["ranked_by"]["over"]
        == "all matching observation values (no record text has this label)"
    )
    sql = str(session.stmts[0].compile(dialect=postgresql.dialect()))  # type: ignore[attr-defined]
    assert "IS NOT NULL" in sql and "value ASC" in sql


@pytest.mark.asyncio
async def test_rank_by_never_falls_back_when_documents_ranked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When documents rank, observation values are not collected (ioda observations are not the ranked metric)."""
    _rank_fakes(monkeypatch)
    session = _CountSession(0)
    args = db_query.QueryCollectedDataArgs(
        target="documents", providers=["usgs"], rank_by="Magnitude", limit=1
    )
    out = json.loads(
        await db_query._execute_structured_mode(
            session,  # type: ignore[arg-type]
            args,
            workspace_id=uuid4(),
            allowed_source_ids=[uuid4()],
            date_from=None,
            date_to=None,
            evidence_list=[],
        )
    )
    assert out["ranked_by"]["over"] == "all matching documents"
    assert "observations" not in out and session.stmts == []


@pytest.mark.asyncio
async def test_collect_observations_ranks_values_when_requested() -> None:
    """rank_values orders observations by value (asc here) with NULL values excluded, not by recency."""
    session = _CountSession(0)
    out: dict[str, object] = {}
    await db_query._collect_observations(
        session,  # type: ignore[arg-type]
        db_query.QueryCollectedDataArgs(
            target="observations", rank_by="Magnitude", rank_order="asc"
        ),
        workspace_id=uuid4(),
        allowed_source_ids=[uuid4()],
        date_from=None,
        date_to=None,
        out=out,
        rank_values=True,
    )
    sql = str(session.stmts[0].compile(dialect=postgresql.dialect()))  # type: ignore[attr-defined]
    assert "IS NOT NULL" in sql and "value ASC" in sql
    assert (
        out["ranked_by"]["over"]
        == "all matching observation values (no record text has this label)"
    )


def test_sql_description_discloses_excerpt_limit() -> None:
    """The sql_query description tells the model that content_excerpt is only the first 600 characters."""
    spec = db_query.build_db_query_tool_spec(sql_enabled=True)
    assert "content_excerpt (first 600 characters" in json.dumps(spec)


def test_rank_by_description_says_no_invented_date_window() -> None:
    """rank_by says date bounds stay empty unless the question names a period."""
    desc = db_query._db_query_parameter_properties()["rank_by"]["description"]
    assert "Leave date_from/date_to empty unless the question names a period" in desc
    assert "ranks observation values" in desc


def test_with_flags_rounds_float_tails_and_keeps_other_values() -> None:
    """Every float in a tool payload is rounded (ISS altitude tail dropped); ints, ids and strings are untouched."""
    raw = json.dumps(
        {"rows": [{"value": 439.90020720549, "n": 7, "id": "c7", "rate": 3.8691234e-05}]}
    )
    out = json.loads(db_query._with_flags(raw, {"timezone": "Asia/Ho_Chi_Minh"}))
    assert out["rows"] == [{"value": 439.900207, "n": 7, "id": "c7", "rate": 3.86912e-05}]
    assert out["timezone"] == "Asia/Ho_Chi_Minh"


def test_round_floats_is_pure_and_keeps_special_values() -> None:
    """Large values keep their integer part, tiny rates keep 6 significant digits, NaN and inf pass through."""
    node = {
        "value": 436.55260120927,
        "rate": 3.8691234e-05,
        "rows": [1795536713.0, True, None, "x"],
        "nan": float("nan"),
        "inf": float("inf"),
    }
    out = _db_aggregates.round_floats(node)
    assert out["value"] == 436.552601 and out["rate"] == 3.86912e-05
    assert out["rows"] == [1795536713.0, True, None, "x"]
    assert out["nan"] != out["nan"] and out["inf"] == float("inf")
    assert node["value"] == 436.55260120927  # input not mutated


def test_label_number_reads_glued_unit_after_colon_field() -> None:
    """gdacs 'Severity: Magnitude 7M, Depth:18km' yields 7 and 18 (a glued unit letter is not an identifier)."""
    text = "Alert: Orange; Countries: China; Severity: Magnitude 7M, Depth:18km; From: 2026-10-22"
    match = re.search(_label_pattern("Magnitude"), text)
    assert match is not None and match.group(1) == "7"
    depth = re.search(_label_pattern("Depth"), text)
    assert depth is not None and depth.group(1) == "18"


def test_label_number_does_not_read_arxiv_identifier_with_colon_start() -> None:
    """'arXiv:2611.31228v1' stays an identifier now that a colon also starts a label segment."""
    assert re.search(_label_pattern("arXiv"), "arXiv:2611.31228v1 Announce Type: new") is None
