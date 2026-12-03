"""Per-source graph/RAG switches: contracts, indexing eligibility and builtin enable plumbing."""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from modules.connectors.builtins import BuiltinEnableRequest
from modules.search.indexing import eligible_chunks
from modules.sources import public as sources
from modules.sources.schemas import SourceCreate, SourcePatch, SourceRead


def test_create_leaves_flags_unset_and_accepts_off() -> None:
    created = SourceCreate(type="rss", name="n")
    assert created.graph_enabled is None and created.rag_index_enabled is None
    off = SourceCreate(type="rss", name="n", graph_enabled=False, rag_index_enabled=False)
    assert (off.graph_enabled, off.rag_index_enabled) == (False, False)


def test_patch_flags_are_optional_and_strict() -> None:
    assert SourcePatch(graph_enabled=False).model_fields_set == {"graph_enabled"}
    with pytest.raises(ValidationError):
        SourcePatch(unknown=True)  # type: ignore[call-arg]


def test_source_read_and_connector_projection_carry_flags() -> None:
    now = datetime.now(UTC)
    row = SimpleNamespace(
        id=uuid4(),
        workspace_id=uuid4(),
        type="rss",
        name="n",
        provider=None,
        status="active",
        generation=1,
        local_only=False,
        graph_enabled=False,
        rag_index_enabled=True,
        configuration={},
        created_at=now,
        updated_at=now,
        last_sync_at=None,
        last_success_at=None,
        last_error_at=None,
        last_error_code=None,
        collected_at=None,
        indexed_at=None,
        collection_error_code=None,
        processing_error_code=None,
        retired_at=None,
    )
    read = SourceRead.model_validate(row, from_attributes=True)
    assert (read.graph_enabled, read.rag_index_enabled) == (False, True)
    projected = sources._connector_source(row)  # type: ignore[arg-type]
    assert (projected.graph_enabled, projected.rag_index_enabled) == (False, True)


def test_rag_disabled_sources_are_excluded_from_indexing_candidates() -> None:
    sql = str(eligible_chunks(workspace_id=uuid4()).compile(dialect=postgresql.dialect()))
    assert "rag_index_enabled" in sql


def test_builtin_enable_request_flags_default_to_unset() -> None:
    request = BuiltinEnableRequest()
    assert request.graph_enabled is None and request.rag_index_enabled is None
    assert BuiltinEnableRequest(graph_enabled=False).graph_enabled is False


def _spec_id(kind: str) -> str:
    from modules.connectors.provider_specs import FREE_PROVIDER_SPECS

    return next(s.id for s in FREE_PROVIDER_SPECS if s.data_kind == kind)


async def _created_flags(**kwargs: object) -> tuple[bool, bool]:
    """Run ``create_source`` against a stub session and return the built row's flags."""
    from unittest.mock import AsyncMock, MagicMock, patch

    from modules.connectors.public import PROVIDER_SOURCE_TYPES
    from modules.sources import _tools

    provider = kwargs.get("provider")
    source_type = PROVIDER_SOURCE_TYPES.get(provider or "", "rss")  # type: ignore[arg-type]
    payload = SourceCreate(type=source_type, name="n", **kwargs)  # type: ignore[arg-type]
    session = MagicMock()
    session.flush = AsyncMock()
    session.refresh = AsyncMock()
    with (
        patch.object(_tools, "_admit_source_scope", AsyncMock()),
        patch.object(_tools, "commit_with_replay", AsyncMock()),
        patch.object(_tools, "make_source_change", MagicMock()),
    ):
        row = await _tools.create_source(
            session,
            payload,
            scope=SimpleNamespace(workspace_id=uuid4()),  # type: ignore[arg-type]
            multi_workspace_enabled=False,
        )
    return row.graph_enabled, row.rag_index_enabled


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"provider": "open_meteo"}, (False, False)),
        ({}, (True, True)),
        ({"provider": _spec_id("news")}, (True, True)),
        ({"provider": _spec_id("event")}, (False, True)),
        (
            {"provider": "open_meteo", "graph_enabled": True, "rag_index_enabled": True},
            (True, True),
        ),
        ({"graph_enabled": False, "rag_index_enabled": False}, (False, False)),
        ({"provider": "topic_watch"}, (True, True)),
    ],
)
async def test_create_source_resolves_unset_flags_by_data_kind(
    kwargs: dict[str, object], expected: tuple[bool, bool]
) -> None:
    assert await _created_flags(**kwargs) == expected
