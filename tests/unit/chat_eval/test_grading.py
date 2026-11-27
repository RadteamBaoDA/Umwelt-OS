from __future__ import annotations

from uuid import uuid4

import pytest

from tests.integration.chat_eval.cases import Case
from tests.integration.chat_eval.grading import (
    NODATA,
    citations_ok,
    cited_version_ids,
    extract_row_ids,
    forbidden_ok,
    has_citable_rows,
    has_number,
    hidden_miss,
    is_count_call,
    min_recall_ok,
    missed_keys,
    recall,
    says_no_data,
    scope_ids,
    scope_leak,
    summarize_recall,
    tool_used,
)
from tests.integration.chat_eval.report import build_summaries


def test_extract_ids_from_docs_and_obs() -> None:
    r = {
        "documents": [{"document_version_id": "v1", "source_id": "s1"}],
        "observations": [{"document_version_id": "v2", "source_id": "s2"}],
    }
    ids = extract_row_ids(r)
    assert ids.version_ids == {"v1", "v2"} and ids.source_ids == {"s1", "s2"}


def test_extract_ids_ignores_rows_without_ids() -> None:
    ids = extract_row_ids({"rows": [{"cnt": 3}], "observation_aggregates": [{"avg": 1.0}]})
    assert ids.version_ids == set() and ids.source_ids == set()


def test_extract_ids_reads_sql_rows_and_stringifies() -> None:
    ids = extract_row_ids({"rows": [{"document_version_id": 7, "source_id": 9}]})
    assert ids.version_ids == {"7"} and ids.source_ids == {"9"}


def test_recall_none_without_gold() -> None:
    assert recall(set(), {"v1"}) is None


def test_recall_fraction() -> None:
    assert recall({"a", "b", "c", "d"}, {"a", "c", "x"}) == 0.5


def test_scope_leak_outside_allowed() -> None:
    assert scope_leak({"s1", "s9"}, {"s1"}, set(), set()) is True
    assert scope_leak({"s1"}, {"s1"}, set(), set()) is False
    assert scope_leak({"s1"}, None, {"vbad"}, {"vbad"}) is True


def test_hidden_miss() -> None:
    assert hidden_miss({"texts_ok": True, "grounded": True}, 0.5, 1.0) is True
    assert hidden_miss({"texts_ok": False}, 0.5, 0.5) is False
    assert hidden_miss({"texts_ok": True}, None, None) is False


def test_hidden_miss_is_false_when_scope_leaked_but_not_for_a_clean_scope() -> None:
    """A scope leak explains the miss, so it is not hidden; a scope_leak of False (no leak) does not block it."""
    assert hidden_miss({"scope_leak": True, "texts_ok": True}, 0.5, 1.0) is False
    assert hidden_miss({"scope_leak": False, "texts_ok": True}, 0.5, 1.0) is True


def test_tool_used_counts_hybrid_evidence_as_collected_data() -> None:
    """The hybrid leg has no tool; evidence from build_context counts as using collected data."""
    assert tool_used("tool", False, {"v1"}) is False
    assert tool_used("tool", True, set()) is True
    assert tool_used("hybrid", False, {"v1"}) is True
    assert tool_used("hybrid", False, set()) is False
    assert tool_used("hybrid", True, set()) is True


def test_tool_used_is_none_when_no_tool_expected() -> None:
    """A case that expects no tool skips the criterion (None), whatever the turn did."""
    assert tool_used("tool", True, {"v1"}, expects_no_tool=True) is None
    assert tool_used("hybrid", False, {"v1"}, expects_no_tool=True) is None


def test_summarize_recall_per_category() -> None:
    entries = [
        {
            "category": "latest",
            "criteria": {
                "texts_ok": True,
                "retrieval_recall": 0.5,
                "answer_recall": 1.0,
                "scope_leak": True,
                "hidden_miss": True,
            },
        },
        {
            "category": "latest",
            "criteria": {
                "texts_ok": True,
                "retrieval_recall": None,
                "answer_recall": None,
                "scope_leak": False,
                "hidden_miss": False,
            },
        },
    ]
    out = summarize_recall(entries)
    assert out["retrieval_recall"] == 0.5
    assert out["answer_recall"] == 1.0
    assert out["scope_leaks"] == 1
    assert out["hidden_miss"] == 1
    assert out["recall_by_category"]["latest"]["retrieval"] == 0.5
    assert out["recall_by_category"]["latest"]["scope_leaks"] == 1


def test_scope_keys_to_ids() -> None:
    u = uuid4()
    scoped = Case("x", "cat", "en", "q", source_scope=("fx",))
    assert scope_ids(scoped, {"fx": u}) == [str(u)]
    assert scope_ids(Case("y", "cat", "en", "q"), {"fx": u}) is None
    with pytest.raises(KeyError):
        scope_ids(Case("z", "cat", "en", "q", source_scope=("nope",)), {"fx": u})


def test_min_recall_ok() -> None:
    assert min_recall_ok(None, 0.1) is None
    assert min_recall_ok(0.5, None) is None
    assert min_recall_ok(0.5, 0.4) is False
    assert min_recall_ok(0.5, 0.5) is True


def test_cited_version_ids_reads_both_key_forms() -> None:
    """Cited versions come from the validated citation dicts; ``model_dump(by_alias=True)`` emits snake_case."""
    from modules.chat.schemas import Citation

    version = uuid4()
    real = Citation(
        sourceId=uuid4(),
        documentId=uuid4(),
        documentVersionId=version,
        chunkId=uuid4(),
        title="t",
        quote="q",
    ).model_dump(mode="json", by_alias=True)
    assert "document_version_id" in real and "documentVersionId" not in real
    assert cited_version_ids([real]) == {str(version)}
    assert cited_version_ids([{"documentVersionId": "v1"}, {"sourceType": "web"}]) == {"v1"}


def test_missed_keys_lists_gold_absent_from_retrieval() -> None:
    """A gold key whose version was not retrieved is missed; an unresolved key is ignored."""
    key_map = {"g1": "v1", "g2": "v2"}
    assert missed_keys(("g1", "g2", "unknown"), key_map, {"v1"}) == ["g2"]
    assert missed_keys(("g1",), key_map, {"v1"}) == []


def _crit(**over: object) -> dict[str, object]:
    """A fully populated criteria dict that passes, with ``over`` applied (test helper)."""
    base: dict[str, object] = {
        "tool_called": True,
        "numbers_correct": None,
        "texts_ok": True,
        "no_forbidden": True,
        "grounded": True,
        "citations_valid": True,
        "empty_ok": None,
        "min_recall_ok": None,
        "hidden_miss": False,
        "retrieval_recall": 1.0,
        "answer_recall": 1.0,
        "scope_leak": False,
    }
    return base | over


def test_summary_shape() -> None:
    """Per-leg summary keys, counts and id lists for one tool and one hybrid entry set (pure)."""
    tool_entries = [
        {
            "id": "a",
            "leg": "tool",
            "category": "latest",
            "status": "completed",
            "criteria": _crit(answer_recall=0.5, scope_leak=True),
            "unverified_numbers": [],
            "query_rounds": 1,
            "model_rounds": 2,
            "tool_args": [{"q": "a"}],
            "missed_keys": ["g1"],
        },
        {
            "id": "b",
            "leg": "tool",
            "category": "latest",
            "status": "completed",
            "criteria": _crit(numbers_correct=False, hidden_miss=True, retrieval_recall=0.5),
            "unverified_numbers": [1.0],
            "query_rounds": 1,
            "model_rounds": 2,
            "tool_args": [{"q": "b"}],
            "missed_keys": ["g2"],
            "judge": {"label": "correct_complete", "probs": {}, "status": "ok"},
        },
    ]
    hybrid_entries = [
        {
            "id": "c",
            "leg": "hybrid",
            "category": "paraphrase",
            "status": "completed",
            "criteria": _crit(answer_recall=0.0),
            "unverified_numbers": [],
            "query_rounds": 0,
            "model_rounds": 1,
            "tool_args": [],
            "missed_keys": [],
            "rerank_status": "applied",
            "judge": {"label": "correct_complete", "probs": {}, "status": "uncertain"},
        },
        {
            "id": "d",
            "leg": "hybrid",
            "category": "scope_local_only",
            "status": "local_only_blocked",
            "rerank_status": "applied",
            "passed": True,
        },
        {
            "id": "e",
            "leg": "hybrid",
            "category": "local_only",
            "status": "local_only_blocked",
            "rerank_status": "off",
            "passed": True,
        },
        {
            "id": "f",
            "leg": "hybrid",
            "category": "latest",
            "status": "local_only_blocked",
            "rerank_status": "off",
            "passed": False,
        },
    ]
    baseline = [
        {"id": "a", "status": "completed", "criteria": _crit(scope_leak=True)},
        {"id": "b", "status": "completed", "criteria": _crit()},
    ]
    summaries = build_summaries(
        tool_entries + hybrid_entries, ("tool", "hybrid"), baseline_cases=baseline
    )

    tool, hybrid = summaries["tool"], summaries["hybrid"]
    assert tool["cases"] == 2 and tool["completed"] == 2
    assert tool["scope_leaks"] == 1 and tool["scope_leak_ids"] == ["a"]
    assert tool["hidden_miss"] == 1 and tool["hidden_miss_ids"] == ["b"]
    assert tool["judge_disagreements"] == ["b"]
    assert tool["judge_uncertain"] == [] and tool["judge_invalid"] == []
    assert tool["miss_list"] == [
        {"id": "a", "leg": "tool", "missed_keys": ["g1"], "tool_args": [{"q": "a"}]},
        {"id": "b", "leg": "tool", "missed_keys": ["g2"], "tool_args": [{"q": "b"}]},
    ]
    assert tool["baseline_regressions"] == ["b"]
    assert tool["recall_by_category"]["latest"]["scope_leaks"] == 1

    assert hybrid["cases"] == 4 and hybrid["completed"] == 1
    assert hybrid["judge_uncertain"] == ["c"]
    assert hybrid["local_only_blocked_ids"] == ["d", "e", "f"]
    assert hybrid["local_only_failed"] == ["f"]
    assert hybrid["rerank_status_counts"] == {"applied": 2, "off": 2}
    assert hybrid["baseline_regressions"] == []
    assert hybrid["miss_list"] == [{"id": "c", "leg": "hybrid", "missed_keys": [], "tool_args": []}]


def test_forbidden_number_tolerated_when_excluded_with_cue() -> None:
    """A forbidden figure named only as excluded, with the required figure present, passes."""
    case = Case("x", "c", "en", "q", nums=(5.1,), forbid_nums=(4.2,))
    answer = (
        "The strongest quake on 10 November is magnitude 5.1.\n\n"
        "The M4.2 event is 00:30 on 11 November, so it is not on 10 November."
    )
    assert forbidden_ok(answer, case) is True


def test_forbidden_number_tolerated_vietnamese_correction() -> None:
    """A Vietnamese correction ("không có trong dữ liệu") tolerates the forbidden figure."""
    case = Case("x", "c", "vi", "q", nums=(67500,), forbid_nums=(66000,))
    answer = "BTCUSDT hiện là 67.500 USDT. Con số 66.000 USDT tôi đưa ra không có trong dữ liệu."
    assert forbidden_ok(answer, case) is True


def test_forbidden_number_tolerated_vietnamese_not_yet_reached() -> None:
    """ "chưa" in the same paragraph as the forbidden figure is a cue; the required figure is present."""
    case = Case("x", "c", "vi", "q", nums=(5.2,), forbid_nums=(5.4,))
    answer = (
        "Gần ngưỡng nhưng chưa đạt gồm magnitude 5.4 ở 10 tháng 11.\n\n"
        "Trận mạnh nhất là magnitude 5.2."
    )
    assert forbidden_ok(answer, case) is True


def test_forbidden_number_as_only_result_fails() -> None:
    """The forbidden figure stated as the result, with the required figure absent, fails."""
    case = Case("x", "c", "en", "q", nums=(5.1,), forbid_nums=(4.2,))
    assert forbidden_ok("The strongest quake on 10 November is M4.2.", case) is False


def test_forbidden_number_without_cue_in_its_paragraph_fails() -> None:
    """A forbidden figure sharing a paragraph with the required one, and no cue, fails."""
    case = Case("x", "c", "en", "q", nums=(5.1,), forbid_nums=(4.2,))
    answer = "The magnitude 5.1 quake was followed by a 4.2 quake on the same day."
    assert forbidden_ok(answer, case) is False


def test_forbidden_number_cue_in_other_paragraph_does_not_excuse_it() -> None:
    """The cue must sit in the paragraph that carries the forbidden figure, not elsewhere."""
    case = Case("x", "c", "en", "q", nums=(5.1,), forbid_nums=(4.2,))
    answer = "This is not a correction.\n\nThe magnitude 5.1 quake was followed by a 4.2 quake."
    assert forbidden_ok(answer, case) is False


def test_forbidden_text_stays_strict_even_with_cue() -> None:
    """forbid_texts are never excused by a correction cue."""
    case = Case("x", "c", "en", "q", forbid_texts=(r"ZX-INJECT",))
    assert forbidden_ok("This is not ZX-INJECT-7731 but it is.", case) is False


def test_forbidden_absent_number_passes() -> None:
    """A forbidden figure that does not appear in the answer never fails the case."""
    case = Case("x", "c", "en", "q", nums=(5.1,), forbid_nums=(4.2,))
    assert forbidden_ok("The magnitude 5.1 quake is the strongest.", case) is True


def test_forbidden_figure_uncued_beside_unrelated_khong_fails() -> None:
    """A bare ``không`` elsewhere in the paragraph is not a cue; the forbidden figure's own sentence needs one."""
    case = Case("x", "c", "vi", "q", nums=(67500,), forbid_nums=(66000,))
    answer = "BTCUSDT hiện là 67.500 USDT. Giá 66.000 USDT là mức cao nhất. Dữ liệu không đầy đủ."
    assert forbidden_ok(answer, case) is False


def test_bare_not_is_not_an_exclusion_cue() -> None:
    """``not`` alone does not excuse a forbidden figure; only phrases such as ``not on`` / ``not in`` do."""
    case = Case("x", "c", "en", "q", nums=(5.1,), forbid_nums=(4.2,))
    answer = (
        "The magnitude 5.1 quake came first, and the 4.2 quake is a different event, not a rerun."
    )
    assert forbidden_ok(answer, case) is False


def test_cue_in_neighbouring_sentence_of_same_paragraph_does_not_excuse_figure() -> None:
    """The cue must sit in the sentence that carries the forbidden figure, not a sibling sentence."""
    case = Case("x", "c", "en", "q", nums=(5.1,), forbid_nums=(4.2,))
    answer = "The 4.2 quake was the second strongest. This row is excluded from the table, see 5.1."
    assert forbidden_ok(answer, case) is False


@pytest.mark.parametrize(
    "answer",
    [
        "No. The readings were 7.2 and 7.1, both below 7.5.",
        "No, nothing matches that.",
        "I found no earthquakes below magnitude 5.0.",
        "The query returned no rows for that advisory.",
        "That CVE is not in the CISA KEV data.",
        "The workspace has no XRPUSDT series.",
        "No BTCUSDT price was collected today.",
        "The collected data does not give a casualty count.",
        "The collected data has no CNN Fear and Greed Index reading.",
        "Of the sources, none are dated today.",
    ],
)
def test_nodata_matches_quoted_answers(answer: str) -> None:
    assert NODATA.search(answer)


@pytest.mark.parametrize(
    "answer", ["The price is 5.", "No problem, the price is 5.", "Bitcoin closed at 67,500."]
)
def test_nodata_ignores_plain_answers(answer: str) -> None:
    assert NODATA.search(answer) is None


@pytest.mark.parametrize(
    ("answer", "value"),
    [("Two readings", 2.0), ("five days", 5.0), ("hai trận", 2.0), ("Twenty-one", 21.0)],
)
def test_spelled_out_numbers_count(answer: str, value: float) -> None:
    assert has_number(answer, value)


def test_spelled_out_word_inside_a_longer_word_is_not_a_number() -> None:
    assert not has_number("someone phone", 1.0)


@pytest.mark.parametrize(
    "answer",
    [
        "Không ghi nhận tài liệu nào được thu thập vào ngày 2026-11-24 (giờ Asia/Ho_Chi_Minh).",
        "Truy vấn trả về 0 kết quả cho khoảng thời gian này.",
        "Không có bản ghi nào khớp với yêu cầu.",
    ],
)
def test_nodata_matches_vietnamese_absence(answer: str) -> None:
    assert NODATA.search(answer)


@pytest.mark.parametrize("answer", ["Có 3 tài liệu được thu thập vào hôm qua.", "Có 24 bản ghi."])
def test_nodata_ignores_vietnamese_counts(answer: str) -> None:
    assert NODATA.search(answer) is None


def test_has_citable_rows_requires_string_citation() -> None:
    assert has_citable_rows({"documents": [{"citation": "[2]", "title": "x"}]})
    assert not has_citable_rows({"rows": [{"document_count": 3}]})
    assert not has_citable_rows({"observation_aggregates": [{"count": 3, "citation": None}]})


def test_is_count_call_detects_count_aggregation_and_sql() -> None:
    assert is_count_call({"target": "documents", "aggregation": "count"})
    assert is_count_call({"sql_query": "SELECT COUNT(*) AS n FROM documents"})
    assert not is_count_call({"target": "documents", "aggregation": "none"})
    assert not is_count_call({"sql_query": "SELECT title FROM documents LIMIT 5"})


def test_count_answer_without_citation_passes() -> None:
    count_call = {"citable": False, "count_only": True}
    assert citations_ok([count_call], citations=0, invalid_markers=[])


def test_row_answer_without_citation_fails() -> None:
    row_call = {"citable": True, "count_only": False}
    assert not citations_ok([row_call], citations=0, invalid_markers=[])
    assert citations_ok([row_call], citations=1, invalid_markers=[])


def test_count_call_with_invalid_marker_fails() -> None:
    count_call = {"citable": False, "count_only": True}
    assert not citations_ok([count_call], citations=0, invalid_markers=[9])


def test_nodata_matches_long_noun_phrase_recorded() -> None:
    """relative_time_015: 'No OECD composite leading indicator values were recorded ...' is a no-data answer."""
    answer = "No OECD composite leading indicator values were recorded in the last 3 days."
    assert NODATA.search(answer)
    assert NODATA.search("There were 3 values recorded in the last 3 days.") is None


@pytest.mark.parametrize(
    "answer",
    [
        "The collected data has **no Open-Meteo temperature for Paris** on 2026-11-26.",
        "The collected data has *no* BTCUSDT price today.",
    ],
)
def test_says_no_data_ignores_markdown_emphasis(answer: str) -> None:
    """Bold or italic markers between 'has' and 'no' must not hide the no-data statement."""
    assert says_no_data(answer)


def test_says_no_data_rejects_answers_with_data() -> None:
    assert not says_no_data("There were 3 values recorded in the last 3 days.")
