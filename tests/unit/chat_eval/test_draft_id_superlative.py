"""Unit checks for the drafter's ID-as-value exclusion, unit-aware observation ranking, superlative backing and gold kinds."""

from __future__ import annotations

import time
from datetime import UTC, datetime

from tests.integration.chat_eval.draft_facts import (
    LABEL_NUMBER,
    FactSheet,
    build_fact_sheet,
    rank_documents,
    rank_observations,
    superlative_reasons,
)
from tests.integration.chat_eval.draft_real import Draft, Sample, _accept

T = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)


def _values(text: str) -> list[str]:
    """The numbers LABEL_NUMBER captures from ``text`` (test helper)."""
    return [m.group(2) for m in LABEL_NUMBER.finditer(text)]


def test_arxiv_identifier_is_not_a_label_value() -> None:
    assert _values("arXiv:2611.31228v1") == []
    assert _values("arXiv:2611.31228") == ["2611.31228"]  # the denylist is applied when ranking
    assert _values("Score: 5; arXiv:2611.31228v1") == ["5"]


def test_dotted_identifier_groups_are_not_values() -> None:
    assert _values("Build: 1.2.3") == []
    assert _values("Ref: 10.1000.123") == []
    assert _values("Price: 12.5.") == ["12.5"]  # a sentence full stop still ends a value


def test_identifier_labels_in_the_denylist_are_not_ranked() -> None:
    rows = [(f"s/{i}", "t", f"CVE: {v}") for i, v in enumerate([9.8, 7.5, 6.1, 5.0, 3.3])]
    assert rank_documents(rows) == []
    rows = [(f"s/{i}", "t", f"arXiv:2611.3122{i}v1") for i in range(6)]
    assert rank_documents(rows) == []
    rows = [(f"s/{i}", "t", f"Views: {v}") for i, v in enumerate([9, 8, 7, 6, 1])]
    (fact,) = rank_documents(rows)
    assert fact.label == "Views"


def test_observations_of_different_units_are_ranked_apart() -> None:
    vn30 = [(f"vn30/{i}", "close", "points", f"VN30 {i}", 1100.0 + i) for i in range(5)]
    mwg = [(f"mwg/{i}", "close", "kVND", f"MWG {i}", 50.0 + i) for i in range(5)]
    facts = rank_observations(vn30 + mwg)
    assert len(facts) == 2
    for fact in facts:
        keys = {k for k, _, _ in fact.top + fact.bottom}
        assert keys <= {r[0] for r in vn30} or keys <= {r[0] for r in mwg}
    labels = {fact.label for fact in facts}
    assert labels == {"close (points)", "close (kVND)"}


def test_long_identifier_heavy_input_scans_in_linear_time() -> None:
    hostile = [
        "arXiv:" + "1" * 100_000 + "v1",
        "Label: " + "1." * 50_000 + "x",
        "CVE-" + "2026-" * 20_000,
        "a: " + "1" * 100_000 + ".",
        ";" * 100_000 + "x: 1.1.1.1.1",
    ]
    start = time.perf_counter()
    for text in hostile:
        list(LABEL_NUMBER.finditer(text))
    assert time.perf_counter() - start < 2.0


def _sheet_with_edges() -> FactSheet:
    edges = [
        ("newest document", T, "Newer alert", "nws/alert-2"),
        ("oldest document", datetime(2026, 11, 1, tzinfo=UTC), "Old alert", "nws/alert-1"),
    ]
    return build_fact_sheet("nws", documents=2, observations=0, series=[], days={}, edges=edges)


def test_fact_sheet_lists_newest_and_oldest_keys() -> None:
    sheet = _sheet_with_edges()
    assert {"nws/alert-2", "nws/alert-1"} <= sheet.line_keys
    assert any("newest document" in line and "Newer alert" in line for line in sheet.lines)


def test_superlative_question_needs_fact_sheet_backed_keys() -> None:
    sheet = _sheet_with_edges()
    q = "Which alert ends latest?"
    assert superlative_reasons(q, ["nws/alert-2"], ["nws/alert-2"], [], sheet) == []
    assert superlative_reasons(q, ["nws/alert-9"], ["nws/alert-9"], [], sheet)
    assert superlative_reasons(q, [], [], [], sheet)  # superlative with nothing claimed
    assert superlative_reasons(q, ["nws/alert-2"], ["nws/alert-2"], [], None)  # no sheet
    # an observation row is backed by the series lines (figures), not by a document key
    assert superlative_reasons(q, ["series/1"], [], [], sheet) == []


def test_superlative_vietnamese_and_plain_questions() -> None:
    sheet = _sheet_with_edges()
    assert superlative_reasons(
        "Cảnh báo mới nhất là gì?", ["nws/alert-9"], ["nws/alert-9"], [], sheet
    )
    assert superlative_reasons("How many alerts are there?", [], [], [], sheet) == []


def test_superlative_figure_must_be_in_the_fact_sheet() -> None:
    sheet = _sheet_with_edges()
    reasons = superlative_reasons(
        "What is the highest value?", ["nws/alert-2"], ["nws/alert-2"], [99.0], sheet
    )
    assert any("99" in r for r in reasons)


def test_docs_only_gold_key_goes_to_gold_keys_for_any_category() -> None:
    sample = Sample("nws/alert-2", "nws", "2026-11-24", "doc", "[nws] Newer alert", ())
    sheet = _sheet_with_edges()
    draft = Draft(
        "multi_source",
        "en",
        "Which alert is the newest in nws?",
        (),
        ("R1",),
        (),
        (),
        (),
        False,
        ("nws",),
    )
    notes: list[str] = []
    kept = _accept([draft], [sample], notes, {"nws"}, sheet)
    assert [d.gold_keys for d, _ in kept] == [("nws/alert-2",)]
    assert [d.gold_obs for d, _ in kept] == [()]
