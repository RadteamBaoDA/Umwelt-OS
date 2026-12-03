"""Default RAG and knowledge-graph switches for a source, derived from its provider's data kind."""

from modules.connectors.ai_defaults import SourceAiDefaults, source_ai_defaults
from modules.connectors.provider_specs import FREE_PROVIDER_SPECS
from modules.knowledge.documents.public import MEASUREMENT_PROVIDER_IDS


def _first(kind: str) -> str:
    """Return the first catalog provider of ``kind`` that is not a measurement snapshot."""
    return next(
        s.id
        for s in FREE_PROVIDER_SPECS
        if s.data_kind == kind and s.id not in MEASUREMENT_PROVIDER_IDS
    )


def test_news_provider_defaults_to_rag_and_graph() -> None:
    assert source_ai_defaults(_first("news")) == SourceAiDefaults(True, True)


def test_event_provider_defaults_to_rag_only() -> None:
    assert source_ai_defaults(_first("event")) == SourceAiDefaults(True, False)


def test_measurement_provider_defaults_to_neither() -> None:
    # Every catalog measurement kind is also in MEASUREMENT_PROVIDER_IDS, so the id filter in
    # _first would leave nothing; pick the first measurement-kind spec without that filter.
    provider_id = next(s.id for s in FREE_PROVIDER_SPECS if s.data_kind == "measurement")
    assert source_ai_defaults(provider_id) == SourceAiDefaults(False, False)


def test_event_kind_wins_over_measurement_id_list() -> None:
    ids = [
        s.id
        for s in FREE_PROVIDER_SPECS
        if s.data_kind == "event" and s.id in MEASUREMENT_PROVIDER_IDS
    ]
    assert ids
    for provider_id in ids:
        assert source_ai_defaults(provider_id) == SourceAiDefaults(True, False)


def test_non_catalog_measurement_id_defaults_to_neither() -> None:
    assert source_ai_defaults("open_meteo") == SourceAiDefaults(False, False)


def test_no_measurement_kind_provider_gets_graph() -> None:
    for spec in FREE_PROVIDER_SPECS:
        if spec.data_kind == "measurement":
            assert source_ai_defaults(spec.id) == SourceAiDefaults(False, False)


def test_non_catalog_provider_defaults_to_both() -> None:
    assert source_ai_defaults(None) == SourceAiDefaults(True, True)
    assert source_ai_defaults("not_a_catalog_provider") == SourceAiDefaults(True, True)
