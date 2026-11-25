"""Unit checks for per-source planning, SQL fact sheets, aggregate validation and coverage."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from tests.integration.chat_eval.draft_facts import (
    DOC_CATS,
    OBS_CATS,
    SeriesFact,
    build_fact_sheet,
    coverage_report,
    fact_reasons,
    plan_quota,
)
from tests.integration.chat_eval.draft_real import Draft, Sample, draft_per_source

T = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
STATS = {
    "bbc_world": {"documents": 30, "observations": 0},
    "binance": {"documents": 0, "observations": 5},
    "empty_src": {"documents": 0, "observations": 0},
    "bmkg_quakes": {"documents": 40, "observations": 0},
}


def test_plan_gives_every_source_with_data_the_quota_and_fitting_categories() -> None:
    plan = plan_quota(STATS, 3, filterable={"bmkg_quakes"}, vi_sources={"bmkg_quakes"})
    assert set(plan) == {"bbc_world", "binance", "bmkg_quakes"}
    assert all(len(slots) == 3 for slots in plan.values())
    assert all(cat in OBS_CATS for cat, _ in plan["binance"])
    assert all(cat in DOC_CATS for cat, _ in plan["bbc_world"])
    # attribute_filter only for a source whose rows carry filterable fields
    assert "attribute_filter" not in {c for c, _ in plan["bbc_world"]}
    assert all(lang in ("en", "vi") for slots in plan.values() for _, lang in slots)


def test_plan_asks_vietnamese_sources_in_vi_and_cross_lingual_in_the_opposite_language() -> None:
    plan = plan_quota({"dantri": {"documents": 9}}, 5, vi_sources={"dantri"})
    langs = dict(plan["dantri"])
    assert langs["cross_lingual"] == "en"
    assert all(lang == "vi" for cat, lang in plan["dantri"] if cat != "cross_lingual")


def _sheet() -> object:
    series = SeriesFact("price BTCUSDT", 5, T, T, 60000.0, 70000.0, 65000.5, 67500.0, "USD")
    return build_fact_sheet(
        "binance",
        documents=0,
        observations=5,
        series=[series],
        days={"2026-11-24": 3, "2026-11-25": 2},
        edges=[],
    )


def test_aggregate_figure_absent_from_fact_sheet_is_rejected() -> None:
    reasons = fact_reasons("range_aggregate", (66000.0,), _sheet())  # type: ignore[arg-type]
    assert any("not in fact sheet" in r for r in reasons)


def test_aggregate_figures_equal_to_fact_sheet_are_accepted() -> None:
    sheet = _sheet()
    assert fact_reasons("range_aggregate", (70000.0, 5.0, 65000.5), sheet) == []  # type: ignore[arg-type]
    # month total is summed from the day counts
    assert fact_reasons("range_aggregate", (5.0,), sheet) == []  # type: ignore[arg-type]


def test_aggregate_count_must_match_exactly_not_within_half_percent() -> None:
    sheet = build_fact_sheet(
        "cisa_kev", documents=200, observations=0, series=[], days={}, edges=[]
    )
    assert fact_reasons("range_aggregate", (200.0,), sheet) == []
    assert fact_reasons("range_aggregate", (199.0,), sheet) != []


def test_aggregate_without_figure_and_other_categories_are_handled() -> None:
    sheet = _sheet()
    assert fact_reasons("range_aggregate", (), sheet) != []  # type: ignore[arg-type]
    assert fact_reasons("latest_value", (123.0,), sheet) == []  # type: ignore[arg-type]


def test_coverage_flags_a_source_with_zero_own_questions() -> None:
    entries = [("a", "latest_value"), ("a", "paraphrase"), ("b", "multi_source")]
    report = coverage_report(entries, {"a", "b", "c"})
    assert report["zero_accepted"] == ["b", "c"]
    assert report["sources"]["a"] == {  # type: ignore[index]
        "accepted": 2,
        "by_category": {"latest_value": 1, "paraphrase": 1},
    }


def test_draft_per_source_rewrites_nothing_but_returns_coverage_entries() -> None:
    sample = Sample(
        key="binance/1",
        source_key="binance",
        day="2026-11-24",
        kind="obs",
        text="[binance] price BTCUSDT = 67500.0 USD @ 2026-11-24T12:00:00",
        numbers=(67500.0,),
        value=67500.0,
    )
    sheet = build_fact_sheet("binance", documents=0, observations=1, series=[], days={}, edges=[])
    replies = iter(
        [
            '[{"cat": "latest_value", "q": "Price?", "lang": "en", "gold_obs": ["R1"], "nums": [67500]},'
            ' {"cat": "range_aggregate", "q": "How many?", "lang": "en", "gold_obs": ["R1"], "nums": [99]}]'
        ]
    )

    async def fake(messages: list[dict[str, str]]) -> str:
        return next(replies, "[]")

    notes: list[str] = []
    accepted = asyncio.run(
        draft_per_source(
            "binance",
            [sample],
            sheet,
            [("latest_value", "en"), ("range_aggregate", "en")],
            "2026-11-24 19:00 (Asia/Ho_Chi_Minh)",
            fake,
            notes,
            frozenset({"binance"}),
        )
    )
    # latest_value kept; the aggregate figure 99 is not in the fact sheet, so it is dropped.
    assert [d.cat for d, _ in accepted] == ["latest_value"]
    assert any("not in fact sheet" in n for n in notes)
    assert isinstance(accepted[0][0], Draft)


def test_fact_sheet_counts_distinct_observation_points() -> None:
    # Re-collected revisions share observed_at; counting rows doubled or quintupled usgs and ioda counts.
    from tests.integration.chat_eval.draft_facts import _DAYS_SQL, _SERIES_SQL

    assert "count(DISTINCT o.observed_at)" in _SERIES_SQL
    assert (
        "count(DISTINCT (o.metric, coalesce(o.symbol, ''), coalesce(o.region, ''), o.observed_at))"
        in (_DAYS_SQL)
    )
