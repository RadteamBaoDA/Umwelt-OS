"""Auto slot builder: groups sources into deterministic preset slots by data shape."""

from collections.abc import Mapping
from uuid import UUID

import pytest

from modules.dashboard import gadgets
from modules.dashboard.gadgets import AutoSource, build_auto_preset

SHAPES_BY_PROVIDER: Mapping[str, frozenset[str]] = {
    "bbc": frozenset({"news"}),
    "hn": frozenset({"news"}),
    "nvd": frozenset({"event"}),
    "fx": frozenset({"measurement"}),
    "wb": frozenset({"measurement"}),
}


def _fake_shapes(provider: str | None, source_type: str) -> frozenset[str]:
    """Stand in for the connector catalog: unknown providers (e.g. located-only) declare no route shape."""
    return SHAPES_BY_PROVIDER.get(provider or "", frozenset({"located"}))


@pytest.fixture(autouse=True)
def _catalog_independent_shapes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Route shapes come from the fixture map, so the tests do not depend on the live catalog."""
    monkeypatch.setattr(gadgets, "source_data_shapes", _fake_shapes)


def _source(index: int, provider: str, name: str, source_type: str = "rss") -> AutoSource:
    """Build a deterministic source whose id is derived from its index."""
    return AutoSource(id=UUID(int=index), provider=provider, type=source_type, name=name)


def test_news_and_events_split() -> None:
    """News and event sources land in separate slots of the same renderer, in route order."""
    plan = build_auto_preset(
        [_source(1, "bbc", "BBC"), _source(2, "hn", "HN"), _source(3, "nvd", "NVD")]
    )
    assert list(plan.slot_sources) == ["news_feed_news_1", "news_feed_event_1"]
    assert plan.slot_sources["news_feed_news_1"] == [UUID(int=1), UUID(int=2)]
    assert plan.slot_sources["news_feed_event_1"] == [UUID(int=3)]
    labels = [slot.label for slot in plan.preset.slots]
    assert labels == ["News", "Events"]


def test_measurement_one_gadget_per_source() -> None:
    """Measurement sources get one provider_observation gadget each, labelled by source name."""
    plan = build_auto_preset([_source(1, "fx", "FX rate"), _source(2, "wb", "World Bank")])
    assert list(plan.slot_sources) == [
        "provider_observation_measurement_1",
        "provider_observation_measurement_2",
    ]
    assert [slot.label for slot in plan.preset.slots] == ["FX rate", "World Bank"]
    assert plan.slot_sources["provider_observation_measurement_2"] == [UUID(int=2)]


def test_chunks_at_32() -> None:
    """A multi-source group is split into chunks of 32, with numbered labels when there are several."""
    sources = [_source(index + 1, "bbc", f"BBC {index}") for index in range(33)]
    plan = build_auto_preset(sources)
    assert list(plan.slot_sources) == ["news_feed_news_1", "news_feed_news_2"]
    assert len(plan.slot_sources["news_feed_news_1"]) == 32
    assert len(plan.slot_sources["news_feed_news_2"]) == 1
    assert [slot.label for slot in plan.preset.slots] == ["News 1", "News 2"]


def test_unplaced_located_only() -> None:
    """A source with no routable shape is reported as unplaced and creates no slot."""
    located = _source(7, "usgs", "Quakes")
    plan = build_auto_preset([located])
    assert plan.unplaced == [UUID(int=7)]
    assert plan.preset.slots == ()
    assert plan.slot_sources == {}


def test_deterministic_regardless_of_input_order() -> None:
    """Shuffled input yields an identical plan, including unplaced ordering."""
    sources = [
        _source(1, "bbc", "BBC"),
        _source(2, "hn", "HN"),
        _source(3, "nvd", "NVD"),
        _source(4, "fx", "FX"),
        _source(5, "usgs", "Quakes"),
        _source(6, "usgs", "Other"),
    ]
    expected = build_auto_preset(sources)
    assert build_auto_preset(list(reversed(sources))) == expected


def test_more_than_16_slots_raises() -> None:
    """Seventeen per-source gadgets exceed the 16-gadget ceiling and are rejected."""
    sources = [_source(index + 1, "fx", f"FX {index}") for index in range(17)]
    with pytest.raises(ValueError, match="more than 16 gadgets"):
        build_auto_preset(sources)
