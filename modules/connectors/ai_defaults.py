"""Default RAG and knowledge-graph switches for a newly enabled source, by provider data kind."""

from typing import NamedTuple

from modules.connectors.provider_specs import get_provider_spec
from modules.knowledge.documents.public import MEASUREMENT_PROVIDER_IDS


class SourceAiDefaults(NamedTuple):
    """Initial AI switches for one source: whether it is chunked for RAG and whether it feeds the graph."""

    rag_index_enabled: bool
    graph_enabled: bool


def source_ai_defaults(provider: str | None) -> SourceAiDefaults:
    """Return the RAG and graph defaults for a source built from ``provider``.

    Rules, checked in order: a provider outside the free catalog (or ``None``) gets both off when
    listed in ``MEASUREMENT_PROVIDER_IDS`` (for example ``open_meteo``) and both on otherwise;
    a catalog ``data_kind == "measurement"`` gets both off; ``"event"`` gets RAG only; every
    other catalog kind (news) gets both on. The catalog ``data_kind`` wins over the id list.

    Pure function: no I/O, no database access, no side effects. Never raises for an unknown id.

    Args:
        provider: Catalog provider id, or ``None`` for a source with no catalog provider.

    Returns:
        The ``SourceAiDefaults`` for the source.
    """
    spec = get_provider_spec(provider)
    if spec is None:
        # Non-catalog measurement ids (open_meteo) still default to neither switch.
        if provider in MEASUREMENT_PROVIDER_IDS:
            return SourceAiDefaults(False, False)
        return SourceAiDefaults(True, True)
    if spec.data_kind == "measurement":
        return SourceAiDefaults(False, False)
    if spec.data_kind == "event":
        return SourceAiDefaults(True, False)
    return SourceAiDefaults(True, True)
