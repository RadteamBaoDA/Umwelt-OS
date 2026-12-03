"""Auto slot builder: groups sources into deterministic preset slots by data shape."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from pydantic import ValidationError

from modules.dashboard import _presets, gadgets
from modules.dashboard.gadgets import AUTO_PRESET_ID, MAX_AUTO_SLOTS, AutoSource, build_auto_preset
from modules.dashboard.schemas import PresetPreviewRequest

SHAPES_BY_PROVIDER: Mapping[str, frozenset[str]] = {
    "bbc": frozenset({"news"}),
    "hn": frozenset({"news"}),
    "nvd": frozenset({"event"}),
    "fx": frozenset({"measurement"}),
    "wb": frozenset({"measurement"}),
    "wwr_jobs": frozenset({"job", "news"}),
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


def test_more_than_max_slots_raises() -> None:
    """One more per-source gadget than MAX_AUTO_SLOTS exceeds the ceiling and is rejected."""
    sources = [_source(index + 1, "fx", f"FX {index}") for index in range(MAX_AUTO_SLOTS + 1)]
    with pytest.raises(ValueError, match=f"more than {MAX_AUTO_SLOTS} gadgets"):
        build_auto_preset(sources)


def _row(index: int, provider: str, source_type: str, name: str) -> SimpleNamespace:
    """Fake gadget source row carrying only the fields the auto resolver and preview read."""
    return SimpleNamespace(
        id=UUID(int=index),
        provider=provider,
        type=source_type,
        name=name,
        status="active",
        generation=1,
        local_only=False,
    )


def _fake_source_states(rows: list[SimpleNamespace]) -> Callable[..., Awaitable[dict[UUID, Any]]]:
    """Return a stand-in for ``_source_states`` that answers only for the given rows."""
    by_id = {row.id: row for row in rows}

    async def fake(
        session: object, source_ids: Sequence[UUID], *, scope: object, multi_workspace_enabled: bool
    ) -> dict[UUID, Any]:
        return {source_id: by_id[source_id] for source_id in source_ids if source_id in by_id}

    return fake


@pytest.fixture
def _admit_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    """Skip scope admission; the preview under test reads no database state of its own."""
    monkeypatch.setattr(_presets, "_admit", AsyncMock(return_value=None))


def test_preview_request_rejects_duplicate_auto_ids() -> None:
    """Repeated auto source ids are rejected at the request boundary, like duplicate slot sources."""
    with pytest.raises(ValidationError):
        PresetPreviewRequest(auto_source_ids=[UUID(int=1), UUID(int=1)])


async def test_resolve_auto_rejects_slot_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    """The auto preset takes its sources only from auto_source_ids, never from slot_sources."""
    monkeypatch.setattr(_presets, "_source_states", _fake_source_states([]))
    payload = PresetPreviewRequest(
        auto_source_ids=[UUID(int=1)], slot_sources={"news_feed_news_1": [UUID(int=1)]}
    )
    with pytest.raises(ValueError):
        await _presets._resolve_preset(
            AsyncMock(), AUTO_PRESET_ID, payload, scope=None, multi_workspace_enabled=False
        )


async def test_resolve_static_rejects_auto_ids() -> None:
    """A static preset id combined with auto_source_ids is a ValueError, not a silent ignore."""
    payload = PresetPreviewRequest(auto_source_ids=[UUID(int=1)])
    with pytest.raises(ValueError):
        await _presets._resolve_preset(
            AsyncMock(), "technology", payload, scope=None, multi_workspace_enabled=False
        )


async def test_auto_preview_fingerprint_stable_and_lists_unplaced(
    monkeypatch: pytest.MonkeyPatch, _admit_noop: None
) -> None:
    """Input order does not change the fingerprint, and an unknown or located-only id is unplaced."""
    rows = [_row(1, "bbc", "rss", "BBC"), _row(2, "hn", "api", "HN"), _row(3, "usgs", "quake", "Q")]
    monkeypatch.setattr(_presets, "_source_states", _fake_source_states(rows))
    ids = [UUID(int=1), UUID(int=2), UUID(int=3), UUID(int=99)]
    first = await _presets.preview_preset(
        AsyncMock(),
        AUTO_PRESET_ID,
        PresetPreviewRequest(auto_source_ids=ids),
        scope=None,
        multi_workspace_enabled=False,
    )
    second = await _presets.preview_preset(
        AsyncMock(),
        AUTO_PRESET_ID,
        PresetPreviewRequest(auto_source_ids=list(reversed(ids))),
        scope=None,
        multi_workspace_enabled=False,
    )
    assert first.preview_fingerprint == second.preview_fingerprint
    assert UUID(int=99) in first.unplaced_source_ids
    assert UUID(int=3) in first.unplaced_source_ids


async def test_auto_preview_rejects_more_than_max_slots(monkeypatch: pytest.MonkeyPatch) -> None:
    """MAX_AUTO_SLOTS + 1 measurement sources would exceed the gadget ceiling, so resolution raises ValueError."""
    rows = [_row(index + 1, "fx", "rate", f"FX {index}") for index in range(MAX_AUTO_SLOTS + 1)]
    monkeypatch.setattr(_presets, "_source_states", _fake_source_states(rows))
    payload = PresetPreviewRequest(auto_source_ids=[row.id for row in rows])
    with pytest.raises(ValueError):
        await _presets._resolve_preset(
            AsyncMock(), AUTO_PRESET_ID, payload, scope=None, multi_workspace_enabled=False
        )


def test_job_news_shape_routes_to_job_list() -> None:
    """A source with shapes {job, news} routes to job_list, not news_feed (specific shapes first)."""
    plan = build_auto_preset([_source(1, "wwr_jobs", "WWR")])
    assert list(plan.slot_sources) == ["job_list_job_1"]


async def test_resolve_auto_leaves_non_active_unplaced(monkeypatch: pytest.MonkeyPatch) -> None:
    """Paused sources are unplaced (not slotted), so apply never hits source_changed on them."""
    paused = _row(2, "hn", "api", "HN")
    paused.status = "paused"
    rows = [_row(1, "bbc", "rss", "BBC"), paused]
    monkeypatch.setattr(_presets, "_source_states", _fake_source_states(rows))
    payload = PresetPreviewRequest(auto_source_ids=[UUID(int=1), UUID(int=2)])
    _preset, slot_sources, unplaced = await _presets._resolve_preset(
        AsyncMock(), AUTO_PRESET_ID, payload, scope=None, multi_workspace_enabled=False
    )
    assert unplaced == [UUID(int=2)]
    assert [i for ids in slot_sources.values() for i in ids] == [UUID(int=1)]


def test_too_many_slots_has_stable_code() -> None:
    """The gadget ceiling raises a ValueError carrying code too_many_auto_slots."""
    sources = [_source(index + 1, "fx", f"FX {index}") for index in range(MAX_AUTO_SLOTS + 1)]
    with pytest.raises(ValueError) as info:
        build_auto_preset(sources)
    assert getattr(info.value, "code", None) == "too_many_auto_slots"


def test_localized_labels_replace_shape_labels() -> None:
    """Supplied shape labels replace the English defaults and keep the numbering suffix."""
    plan = build_auto_preset(
        [_source(1, "bbc", "BBC"), _source(3, "nvd", "NVD")],
        {"news": "Tin tức", "event": "Sự kiện"},
    )
    assert [slot.label for slot in plan.preset.slots] == ["Tin tức", "Sự kiện"]
    many = [_source(i, "bbc", f"N{i}") for i in range(1, 70)]
    numbered = build_auto_preset(many[:40], {"news": "Tin tức"}).preset.slots
    assert [slot.label for slot in numbered] == ["Tin tức 1", "Tin tức 2"]


def test_missing_label_falls_back_to_default() -> None:
    """A shape without a supplied label keeps the English default."""
    plan = build_auto_preset([_source(1, "bbc", "BBC")], {"event": "Sự kiện"})
    assert plan.preset.slots[0].label == "News"


def test_preview_request_bounds_slot_labels() -> None:
    """Slot labels are bounded: at most 16 entries, 40 characters each, non-empty."""
    PresetPreviewRequest(auto_slot_labels={"news": "Tin tức"})
    with pytest.raises(ValidationError):
        PresetPreviewRequest(auto_slot_labels={"news": "x" * 41})
    with pytest.raises(ValidationError):
        PresetPreviewRequest(auto_slot_labels={f"s{i}": "x" for i in range(17)})


def test_preview_slot_carries_label() -> None:
    """The preview slot exposes the label the gadget will get, so labels are part of the fingerprint."""
    slot = gadgets.PresetSlot("news_feed_news_1", "news_feed", "Tin tức")
    preview = _presets._preview_preset_slot(slot, [], {})
    assert preview["label"] == "Tin tức"


def test_auto_slot_labels_reject_unknown_shape() -> None:
    """A label keyed by a shape that no auto route knows is a ValueError with a stable code."""
    with pytest.raises(ValueError) as info:
        build_auto_preset([_source(1, "bbc", "BBC")], {"bogus": "X"})
    assert getattr(info.value, "code", None) == "unknown_auto_label_shape"


def test_auto_slot_labels_strip_and_reject_blank_values() -> None:
    """Label values are stripped at the request boundary; blank or whitespace-only values are rejected."""
    payload = PresetPreviewRequest(auto_slot_labels={"news": "  Tin tức  "})
    assert payload.auto_slot_labels == {"news": "Tin tức"}
    with pytest.raises(ValidationError):
        PresetPreviewRequest(auto_slot_labels={"news": "   "})
    with pytest.raises(ValidationError):
        PresetPreviewRequest(auto_slot_labels={"news": ""})


def test_auto_slot_labels_keep_bounds() -> None:
    """Over-long label values and more than 16 label entries are still rejected."""
    with pytest.raises(ValidationError):
        PresetPreviewRequest(auto_slot_labels={"news": "x" * 41})
    too_many = {f"k{index}": "v" for index in range(17)}
    with pytest.raises(ValidationError):
        PresetPreviewRequest(auto_slot_labels=too_many)


async def test_resolve_static_rejects_auto_labels() -> None:
    """A static preset id combined with auto_slot_labels is a ValueError, like auto_source_ids."""
    payload = PresetPreviewRequest(auto_slot_labels={"news": "Tin"})
    with pytest.raises(ValueError, match="auto_slot_labels"):
        await _presets._resolve_preset(
            AsyncMock(), "technology", payload, scope=None, multi_workspace_enabled=False
        )


class _RecordingSession:
    """Minimal AsyncSession stand-in: counts answer 0 and every added ORM object is kept for inspection."""

    def __init__(self) -> None:
        self.added: list[Any] = []

    async def scalar(self, *_args: Any, **_kwargs: Any) -> int:
        """Return 0 for every count query."""
        return 0

    def add(self, obj: Any) -> None:
        """Record one object the apply path adds."""
        self.added.append(obj)

    def add_all(self, objs: Sequence[Any]) -> None:
        """Record several objects the apply path adds."""
        self.added.extend(objs)

    async def flush(self) -> None:
        """No-op: ids are not needed when every placement step is stubbed out."""


@pytest.mark.parametrize(
    ("payload_name", "expected"),
    [("Mein tab", "Mein tab"), (None, "Quick add")],
)
async def test_append_group_name_uses_payload_name_then_preset_label(
    monkeypatch: pytest.MonkeyPatch, payload_name: str | None, expected: str
) -> None:
    """Append names its new group from the localized payload name, falling back to the preset label."""
    from modules.dashboard.models import DashboardGroup
    from modules.dashboard.schemas import PresetApplyRequest

    async def _noop(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def _fence(*_args: Any, **_kwargs: Any) -> None:
        return None

    dashboard = SimpleNamespace(id=UUID(int=500), revision=5)
    preset = gadgets.DashboardPreset(AUTO_PRESET_ID, "Quick add", "purpose", ())
    monkeypatch.setattr(_presets, "_admit", _fence)
    monkeypatch.setattr(_presets, "_actor", lambda _scope: 1)
    monkeypatch.setattr(_presets, "_lock_owner_creation_quota", _noop)
    monkeypatch.setattr(_presets, "_resolve_preset", AsyncMock(return_value=(preset, {}, [])))
    monkeypatch.setattr(_presets, "_lock_and_check_preset_sources", _noop)
    monkeypatch.setattr(_presets, "_lock_dashboard", AsyncMock(return_value=dashboard))
    monkeypatch.setattr(_presets, "_check_revision", lambda *_a, **_k: None)
    monkeypatch.setattr(
        _presets,
        "preview_preset",
        AsyncMock(
            return_value=SimpleNamespace(
                model_dump=lambda mode="python": {
                    "preview_fingerprint": "a" * 64,
                    "name": "Quick add",
                    "slots": [],
                }
            )
        ),
    )
    monkeypatch.setattr(
        _presets, "_prepare_apply_target", AsyncMock(return_value=(dashboard, 6, [0]))
    )
    monkeypatch.setattr(_presets, "commit_with_replay", _noop)
    monkeypatch.setattr(_presets, "_dashboard_read", AsyncMock(return_value=None))
    monkeypatch.setattr(_presets, "make_dashboard_change", lambda *_a, **_k: None)
    session = _RecordingSession()
    payload = PresetApplyRequest(
        preview_fingerprint="a" * 64,
        mode="append",
        name=payload_name,
        target_dashboard_id=dashboard.id,
        expected_revision=5,
        auto_source_ids=[UUID(int=1)],
    )
    await _presets.apply_preset(
        session,  # type: ignore[arg-type]
        AUTO_PRESET_ID,
        payload,
        scope=SimpleNamespace(workspace_id=UUID(int=9)),  # type: ignore[arg-type]
        multi_workspace_enabled=False,
    )
    groups = [obj for obj in session.added if isinstance(obj, DashboardGroup)]
    assert [group.name for group in groups] == [expected]


def test_selecting_every_keyless_builtin_stays_within_the_auto_slot_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Headroom guard: the starter wizard's "select all" must not exceed ``MAX_AUTO_SLOTS``.

    Uses the real connector catalog (not the fixture shape map) so a new built-in or a new series/
    measurement shape that pushes the count past the cap fails here, not as a 422 for the owner.
    """
    from modules.connectors.public import (
        BUILTIN_PROVIDERS,
        PROVIDER_SOURCE_TYPES,
        source_data_shapes,
    )

    monkeypatch.setattr(gadgets, "source_data_shapes", source_data_shapes)
    sources = [
        _source(index, provider, provider, PROVIDER_SOURCE_TYPES[provider])
        for index, provider in enumerate(sorted(BUILTIN_PROVIDERS), start=1)
    ]
    try:
        plan = build_auto_preset(sources)
    except gadgets.GadgetConfigError as error:
        pytest.fail(
            f"{len(sources)} built-ins exceed MAX_AUTO_SLOTS={gadgets.MAX_AUTO_SLOTS}: {error}"
        )
    slot_count = len(plan.preset.slots)
    assert slot_count <= gadgets.MAX_AUTO_SLOTS, (
        f"{slot_count} auto slots for {len(sources)} keyless built-ins; "
        f"cap is {gadgets.MAX_AUTO_SLOTS}"
    )
