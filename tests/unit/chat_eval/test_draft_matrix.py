"""Unit checks for the matrix drafter: planner, ranking gold, split, history/split CSV, by_split."""

from __future__ import annotations

import csv
import time
from pathlib import Path

import pytest

from tests.integration.chat_eval.cases_real import load_real_cases
from tests.integration.chat_eval.draft_facts import (
    LABEL_NUMBER,
    build_fact_sheet,
    coverage_report,
    rank_documents,
    rank_observations,
    ranking_reasons,
)
from tests.integration.chat_eval.draft_matrix import merge_extra, plan_matrix, split_for
from tests.integration.chat_eval.draft_real import (
    CSV_COLUMNS,
    Draft,
    Sample,
    _accept,
    draft_per_source,
    to_row,
)
from tests.integration.chat_eval.report import summarize_leg

STATS = {
    "big_docs": {"documents": 500, "observations": 0},
    "small_docs": {"documents": 20, "observations": 0},
    "quakes": {"documents": 15, "observations": 0},
    "ticks": {"documents": 1, "observations": 320},
    "empty_src": {"documents": 0, "observations": 0},
}


def test_matrix_every_source_gets_each_fitting_category_and_big_get_two() -> None:
    plan = plan_matrix(
        STATS, filterable={"quakes"}, vi_sources={"small_docs"}, rankable={"quakes", "big_docs"}
    )
    cats = {k: [c for c, _ in v] for k, v in plan.items()}
    assert "empty_src" not in plan
    assert set(cats["small_docs"]) == {
        "latest_value",
        "paraphrase",
        "cross_lingual",
        "relative_time",
        "range_aggregate",
    }
    assert "attribute_filter" not in cats["small_docs"] and "ranking" not in cats["small_docs"]
    assert set(cats["quakes"]) >= {"attribute_filter", "ranking"}
    assert {"relative_time", "attribute_filter", "paraphrase", "cross_lingual"} <= set(
        cats["ticks"]
    )
    # big sources: two of latest_value / range_aggregate (and ranking when rankable), others once
    assert cats["big_docs"].count("latest_value") == 2
    assert cats["big_docs"].count("range_aggregate") == 2
    assert cats["big_docs"].count("ranking") == 2
    assert cats["big_docs"].count("paraphrase") == 1
    assert cats["ticks"].count("latest_value") == 2 and "ranking" not in cats["ticks"]
    assert cats["small_docs"].count("latest_value") == 1
    assert dict(plan["small_docs"])["cross_lingual"] == "en"  # vi rows are asked in en


def test_ranking_gold_validator_requires_sheet_rows_and_values() -> None:
    rankings = rank_documents(
        (f"s/{i}", f"Quake {i}", f"Magnitude: {m}; Depth: 10")
        for i, m in enumerate([5.3, 4.1, 6.0, 3.2, 4.8, 2.0])
    )
    sheet = build_fact_sheet(
        "s", documents=6, observations=0, series=[], days={}, edges=[], rankings=rankings
    )
    assert "ranking Magnitude highest 3: Quake 2 = 6; Quake 0 = 5.3; Quake 4 = 4.8" in sheet.lines
    assert ranking_reasons("ranking", ["s/2", "s/0"], [6.0, 5.3], sheet) == []
    assert ranking_reasons("latest_value", [], [], sheet) == []
    assert ranking_reasons("ranking", ["s/99"], [6.0], sheet)  # key is not a ranked row
    assert ranking_reasons("ranking", ["s/2"], [99.0], sheet)  # figure not in the sheet
    assert ranking_reasons("ranking", [], [6.0], sheet)  # no gold rows
    assert ranking_reasons("ranking", ["s/2"], [], sheet)  # no figure


def test_rank_ties_at_the_cut_make_a_label_unrankable() -> None:
    tied = [(f"s/{i}", "t", f"Score: {v}") for i, v in enumerate([9, 8, 7, 7, 1])]
    assert rank_documents(tied) == []
    obs = [(f"s/{i}", "temp", "C", f"city{i}", v) for i, v in enumerate([9.0, 8.0, 7.0, 6.0, 1.0])]
    (fact,) = rank_observations(obs)
    assert [k for k, _, _ in fact.top] == ["s/0", "s/1", "s/2"] and fact.kind == "obs"
    assert [k for k, _, _ in fact.bottom] == ["s/4", "s/3", "s/2"]


def test_label_regex_is_linear_on_long_input() -> None:
    hostile = [
        "; " * 50_000,
        ";" + " " * 100_000,
        "a" * 200_000,
        "\n".join(["Label"] * 20_000),
        ("x " * 20 + ":") * 5_000,
    ]
    start = time.perf_counter()
    for text in hostile:
        list(LABEL_NUMBER.finditer(text))
    assert time.perf_counter() - start < 2.0


def test_accept_moves_ranking_gold_by_row_kind_and_checks_the_sheet() -> None:
    rankings = rank_observations(
        (f"s/{i}", "temp", "C", f"city{i}", v) for i, v in enumerate([9.0, 8.0, 7.0, 6.0, 1.0])
    )
    sheet = build_fact_sheet(
        "s", documents=0, observations=5, series=[], days={}, edges=[], rankings=rankings
    )
    batch = [Sample("s/0", "s", "d", "obs", "[s] temp city0 = 9.0", (9.0,), 9.0)]
    good = Draft(
        "ranking", "en", "Top 3 temp in s?", ("R1",), (), (), (9.0, 8.0), (), False, ("s",)
    )
    bad = Draft(
        "ranking", "en", "Top 3 temp in s again?", ("R1",), (), (), (5.5,), (), False, ("s",)
    )
    notes: list[str] = []
    kept = _accept([good, bad], batch, notes, {"s"}, sheet)
    assert [d.gold_obs for d, _ in kept] == [("s/0",)] and kept[0][0].gold_keys == ()
    assert len(notes) == 1 and "5.5" in notes[0]


@pytest.mark.asyncio
async def test_draft_per_source_fills_a_doubled_category_twice() -> None:
    sample = [Sample("s/1", "s", "d", "obs", "[s] temp = 20 C", (20.0,), 20.0)]
    sheet = build_fact_sheet("s", documents=0, observations=1, series=[], days={}, edges=[])
    replies = [
        '[{"cat":"latest_value","lang":"en","q":"Latest temp in s?","gold_obs":["R1"],"nums":[],'
        '"source_scope":["s"]},'
        '{"cat":"latest_value","lang":"vi","q":"Nhiet do moi nhat o s?","gold_obs":["R1"],"nums":[],'
        '"source_scope":["s"]}]'
    ]

    async def complete(_: list[dict[str, str]]) -> str:
        return replies[0]

    got = await draft_per_source(
        "s",
        sample,
        sheet,
        [("latest_value", "en"), ("latest_value", "vi")],
        "2026-11-24",
        complete,
        [],
    )
    assert len(got) == 2


def test_split_is_deterministic_with_about_thirty_percent_holdout() -> None:
    ids = [f"r_latest_value_{i:03d}_en" for i in range(1000)]
    first = [split_for(i) for i in ids]
    assert first == [split_for(i) for i in ids]
    share = first.count("holdout") / len(first)
    assert 0.25 < share < 0.35
    assert to_row(_draft(), "r_x_001_en", "")["split"] == split_for("r_x_001_en")


def _draft() -> Draft:
    return Draft("latest_value", "en", "q?", (), (), (), (), (), False, ())


def _write(path: Path, header: list[str], rows: list[dict[str, str]]) -> Path:
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=header)
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_load_real_cases_parses_history_and_split_with_defaults(tmp_path: Path) -> None:
    base = {"decision": "accept", "lang": "en", "cat": "latest_value", "empty": "0"}
    old = _write(
        tmp_path / "old.csv",
        ["decision", "id", "cat", "lang", "q", "empty"],
        [{**base, "id": "a", "q": "one?"}],
    )
    (case,) = load_real_cases(old)
    assert case.history == () and case.split == "dev"
    new = _write(
        tmp_path / "new.csv",
        ["decision", "id", "cat", "lang", "q", "empty", "history", "split"],
        [
            {
                **base,
                "id": "b",
                "q": "and the lowest?",
                "history": '[["highest?", "A is."]]',
                "split": "holdout",
            },
            {**base, "id": "c", "q": "blank?", "history": "", "split": ""},
        ],
    )
    b, c = load_real_cases(new)
    assert b.history == (("highest?", "A is."),) and b.split == "holdout"
    assert c.history == () and c.split == "dev"
    for history, split in (("not json", "dev"), ('["x"]', "dev"), ("", "train")):
        bad = _write(
            tmp_path / "bad.csv",
            ["decision", "id", "cat", "lang", "q", "empty", "history", "split"],
            [{**base, "id": "z", "q": "q?", "history": history, "split": split}],
        )
        with pytest.raises(ValueError, match="row z"):
            load_real_cases(bad)


def _entry(split: str | None, ok: bool) -> dict[str, object]:
    crit = dict.fromkeys(
        ("tool_called", "numbers_correct", "texts_ok", "no_forbidden", "grounded"), ok
    )
    entry: dict[str, object] = {
        "id": "x",
        "leg": "tool",
        "status": "completed",
        "category": "latest_value",
        "criteria": {**crit, "citations_valid": None, "empty_ok": None},
        "unverified_numbers": [],
        "query_rounds": 1,
        "model_rounds": 1,
    }
    if split is not None:
        entry["split"] = split
    return entry


def test_summary_reports_by_split() -> None:
    entries = [
        _entry("dev", True),
        _entry("dev", False),
        _entry("holdout", True),
        _entry(None, True),
    ]
    out = summarize_leg(entries)["by_split"]
    assert out == {
        "dev": {"fully_passed": 2, "total": 3},
        "holdout": {"fully_passed": 1, "total": 1},
    }
    assert summarize_leg([])["by_split"]["holdout"] == {"fully_passed": 0, "total": 0}


def test_merge_extra_validates_columns_and_dedupes_ids(tmp_path: Path) -> None:
    rows = [{c: "" for c in CSV_COLUMNS} | {"id": "r_1", "decision": "accept"}]
    ok = _write(
        tmp_path / "edge.csv",
        [c for c in CSV_COLUMNS if c != "evidence_preview"],
        [
            {c: "" for c in CSV_COLUMNS if c != "evidence_preview"} | {"id": "r_edge_1_en"},
            {c: "" for c in CSV_COLUMNS if c != "evidence_preview"} | {"id": "r_1"},
        ],
    )
    merged, notes = merge_extra(rows, ok, CSV_COLUMNS)
    assert [r["id"] for r in merged] == ["r_1", "r_edge_1_en"]
    assert merged[1]["split"] == split_for("r_edge_1_en") and len(notes) == 1
    missing = _write(tmp_path / "m.csv", ["id", "q"], [{"id": "a", "q": "b"}])
    with pytest.raises(ValueError, match="missing columns"):
        merge_extra(rows, missing, CSV_COLUMNS)
    unknown = _write(tmp_path / "u.csv", [*CSV_COLUMNS, "bogus"], [])
    with pytest.raises(ValueError, match="unknown columns"):
        merge_extra(rows, unknown, CSV_COLUMNS)


def test_coverage_report_lists_planned_slots_with_no_accepted_question() -> None:
    report = coverage_report(
        [("a", "latest_value")], {"a"}, {"a": {"latest_value", "ranking"}, "b": {"latest_value"}}
    )
    assert report["zero_slots"] == ["a/ranking", "b/latest_value"]
    assert "zero_slots" not in coverage_report([], set())
