# RAG and knowledge-graph defaults by source kind

Date: 2026-12-03. Status: awaiting owner approval. Size: small change (short design).

## Intent

The owner wants chat to cover collected data without opting in source by source: new sources
should be RAG-indexed and feed the knowledge graph by default. The owner chose to do this per
source kind, so that numeric feeds do not pay for model calls that produce nothing useful.

## What the code does today

- `Source.rag_index_enabled` already defaults to on everywhere (DB column, `SourceCreate`,
  `modules/connectors/builtins.py:746`, the four frontend forms). The status-doc line saying
  web-created sources default to off is stale.
- `FreeProviderSpec.skip_embedding` is forced to `True` in `_finalize_spec`
  (`modules/connectors/provider_specs.py:1324`), but no code reads the spec field. Indexing reads
  the owner's `Source.configuration["skip_embedding"]` instead
  (`modules/search/indexing/_common.py:472`). So measurement sources (weather, prices) are
  embedded today.
- `Source.graph_enabled` is on for API-created and topic-watch sources (`SourceCreate` default)
  and off for built-ins: `bool(payload.graph_enabled)` at `builtins.py:744`, plus hardcoded `false`
  in `builtin-sources.tsx:433`, `use-connector-draft.ts:67-69`, `shared-settings-fields.tsx:195`
  and `starter-pack-wizard.tsx:109`.
- Graph on means two model calls per ready version (entity extraction and timeline event
  extraction, role `background`), scheduled in
  `modules/knowledge/entities/_worker/ready.py:224-267`. No daily budget was found.
- Every catalog provider already carries `data_kind`: `news`, `event` or `measurement`
  (`modules/connectors/provider_specs_tables.py:358`).

## Goals

1. One function owns the defaults for a new source, keyed on `data_kind`:

   | Kind | RAG index | Knowledge graph |
   |---|---|---|
   | `news` | on | on |
   | `event` (quakes, hazards, releases) | on | off |
   | `measurement` (weather, prices, positions) | off | off |
   | not in the catalog (RSS, web, upload, API, topic watch) | on | on (unchanged) |

   The `event` row is a design call, not an owner statement: events are short structured records,
   worth finding by meaning, with little for entity extraction to find.
2. An explicit owner value always wins over the default, on create and on re-enable.
3. The frontend shows the same default the backend will apply. The built-in catalog response
   carries the two defaults per provider; forms stop hardcoding them. The bulk-add shared block
   keeps sending a flag only once the owner touches it.
4. Fix the two toggle bugs on this path:
   - Turning RAG off must stop retrieval. `_vector_ids` (`modules/search/public.py:550-561`) applies
     the same source eligibility as `eligible_chunks` (`rag_index_enabled` and `skip_embedding`).
   - Turning graph off then on must resume extraction. Work rows left as `blocked` with
     `graph_disabled` (`modules/knowledge/entities/_worker/claim.py:304-308`) return to `pending`
     when the source is graph-enabled again; today `schedule_extraction_work` returns the blocked
     row unchanged (`modules/knowledge/entities/_extraction.py:53-78`).
5. Remove the dead `FreeProviderSpec.skip_embedding` field once the builder confirms nothing reads
   it. The owner-facing `configuration.skip_embedding` key stays.

## Non-goals

- Existing sources keep their stored flags. No data migration, no forced re-index or backfill.
- No daily budget or rate cap for background extraction (option C, not chosen).
- The deployment switch `GRAPH_ENABLED` (temporal graph) stays as it is.
- Turning graph off still leaves already-extracted entities, relationships and events visible in
  chat. Hiding them is a separate decision.
- Retention leaving entities without evidence is a separate fix.

## Anti-goals

- A measurement source must never start making model calls because of this change.
- No schema migration: both columns and their DB defaults stay.

## Approaches considered

- **A. Turn everything on.** Least code. Every poll of a realtime numeric feed would cost two model
  calls with no cap. Rejected.
- **B. Defaults by source kind.** Chosen by the owner. Reuses `data_kind`, which the catalog,
  dashboard shapes and news clustering already rely on.
- **C. B plus a daily extraction budget.** Needs new budget plumbing. Deferred until model spend
  is a measured problem.

## Left to the builder

- Where the defaults function lives (connectors `public.py` contract, since sources, builtins and
  the catalog route all need it) and its name.
- Field names for the two defaults on the catalog response; regenerate `api-types.gen.ts`.
- How the bulk-add shared block labels an untouched toggle when the picked sources have mixed
  defaults ("default per source type" in en-us and vi-vi).
- Whether the blocked-row reset belongs in `schedule_extraction_work` or in the recovery scan.

## Checks

- Unit: defaults function for each kind and for a non-catalog provider.
- Unit: built-in enable with no flags applies the kind default; explicit `false`/`true` wins.
- Unit: a source with RAG off (and one with `skip_embedding`) returns no vector hits while its
  embeddings still exist.
- Unit: a `blocked`/`graph_disabled` work row is extracted after graph is re-enabled.
- Vitest for the four forms; ruff, mypy, lint-imports, tsc, eslint.
- GitNexus impact before each symbol edit; `_vector_ids` sits on the chat retrieval path, so
  report its risk level before editing.
