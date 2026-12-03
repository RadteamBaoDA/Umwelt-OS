# RAG and Knowledge-Graph Defaults by Source Kind Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** New sources get RAG indexing and knowledge-graph extraction by default according to their data kind, and turning either switch off or back on behaves correctly.

**Architecture:** One function in `modules/connectors` maps a provider id to its two defaults using the catalog's existing `data_kind`. The built-in enable path and the built-in catalog response both call it, so the frontend shows what the backend will apply. Two separate fixes close the toggle bugs: vector retrieval applies the same source eligibility as indexing, and graph work parked as `graph_disabled` returns to `pending` when it is scheduled again.

**Tech Stack:** Python 3 / FastAPI / SQLAlchemy async / pgvector, pytest via `uv run`; Next.js / React / TypeScript, Vitest via `npm --prefix apps/web`.

**Spec:** `docs/superpowers/specs/2026-12-03-rag-graph-defaults-design.md`

## Global Constraints

- Work on branch `feature/rag-graph-defaults` cut from `main`. Commit locally; never push.
- No schema migration. `Source.rag_index_enabled` and `Source.graph_enabled` columns and DB defaults stay.
- Existing sources keep their stored flags. No data migration, no forced re-index.
- A measurement source must never start making model calls because of this change.
- An explicit owner value always wins over a default, on create and on re-enable.
- `GRAPH_ENABLED` (deployment switch for the temporal graph) is not touched.
- No daily budget or rate cap is added.
- Before editing any function, class or method: run GitNexus `impact({target, direction: "upstream"})` and report callers and risk. Stop and report on HIGH or CRITICAL. Treat `UNKNOWN` as unresolved and confirm with a text search. If a GitNexus call errors, say so and fall back to Grep; do not repair the index.
- Before each commit: GitNexus `detect_changes({scope: "all"})`.
- Every new or changed production function, method, component or hook carries a docstring / JSDoc stating its contract (AGENTS.md "Mandatory Code Documentation").
- Frontend: semantic tokens and `apps/web/src/components/ui` primitives only; every new string in both `en-us` and `vi-vi` locale files.
- Do not run Docker, seed, reset, Playwright or live provider calls.

## Review Focus

1. Re-enabling an existing built-in with no flags in the request must keep its stored flags, not reset them to the kind default. (Task 2)
2. An owner who explicitly sends `graph_enabled=true` for a measurement source gets it on. (Task 2)
3. A provider listed in `MEASUREMENT_PROVIDER_IDS` whose `data_kind` is `news` or `event` is treated as measurement: both off. (Task 1)
4. A source whose `configuration` has no `skip_embedding` key, or has JSON `null`, stays retrievable. (Task 3)
5. Rescheduling must release only `graph_disabled` rows; a row blocked as `local_only_source` or `document_unavailable` stays blocked. (Task 4)

---

### Task 1: Defaults function, and remove the dead spec field

**Files:**
- Create: `modules/connectors/ai_defaults.py`
- Modify: `modules/connectors/public.py` (re-export)
- Modify: `modules/connectors/provider_specs_tables.py:376` (delete `skip_embedding` field)
- Modify: `modules/connectors/provider_specs.py:1324` (delete `skip_embedding=True,`) and the `_finalize_spec` docstring if it mentions it
- Modify: `tests/unit/modules/chat/test_db_query.py:124-141` (drop the `spec.skip_embedding` assertion and rename the test; keep the `ConnectorConfig(skip_embedding=True)` assertions)
- Test: `tests/unit/modules/connectors/test_ai_defaults.py`

**Interfaces:**
- Produces:
  ```python
  class SourceAiDefaults(NamedTuple):
      rag_index_enabled: bool
      graph_enabled: bool

  def source_ai_defaults(provider: str | None) -> SourceAiDefaults: ...
  ```
  Both exported from `modules.connectors.public`.

- [ ] **Step 1: Write the failing tests**

Pick the provider ids from the catalog at test time so the test does not rot when ids change:

```python
from modules.connectors.ai_defaults import SourceAiDefaults, source_ai_defaults
from modules.connectors.provider_specs import FREE_PROVIDER_SPECS, MEASUREMENT_PROVIDER_IDS


def _first(kind: str) -> str:
    return next(
        s.id for s in FREE_PROVIDER_SPECS
        if s.data_kind == kind and s.id not in MEASUREMENT_PROVIDER_IDS
    )


def test_news_provider_defaults_to_rag_and_graph() -> None:
    assert source_ai_defaults(_first("news")) == SourceAiDefaults(True, True)


def test_event_provider_defaults_to_rag_only() -> None:
    assert source_ai_defaults(_first("event")) == SourceAiDefaults(True, False)


def test_measurement_provider_defaults_to_neither() -> None:
    assert source_ai_defaults(_first("measurement")) == SourceAiDefaults(False, False)


def test_measurement_id_list_overrides_data_kind() -> None:
    for provider_id in MEASUREMENT_PROVIDER_IDS:
        assert source_ai_defaults(provider_id) == SourceAiDefaults(False, False)


def test_non_catalog_provider_defaults_to_both() -> None:
    assert source_ai_defaults(None) == SourceAiDefaults(True, True)
    assert source_ai_defaults("not_a_catalog_provider") == SourceAiDefaults(True, True)
```

If `MEASUREMENT_PROVIDER_IDS` is defined in a different module than `provider_specs`, import it from where `provider_specs.py:1437` gets it.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/unit/modules/connectors/test_ai_defaults.py -v`
Expected: FAIL, `ModuleNotFoundError: modules.connectors.ai_defaults`

- [ ] **Step 3: Implement `source_ai_defaults` in `modules/connectors/ai_defaults.py`**

Rule order: `get_provider_spec(provider)` is `None` → `(True, True)`; id in `MEASUREMENT_PROVIDER_IDS` or `data_kind == "measurement"` → `(False, False)`; `data_kind == "event"` → `(True, False)`; otherwise → `(True, True)`. Re-export both names from `public.py`.

- [ ] **Step 4: Remove the dead spec field**

Confirm nothing reads it: `Grep` for `\.skip_embedding` under `modules/`, `apps/`, `core/` must return only `ConnectorConfig` / configuration-key uses (strings in `registry.py`, `service/config.py`, `service/schemas.py:330`, and `Source.configuration["skip_embedding"]` in `modules/search/indexing/_common.py`). Those stay. Then delete the dataclass field and the `_finalize_spec` assignment, and update `test_db_query.py` as listed. If a reader of the spec field turns up, stop and report instead of deleting.

- [ ] **Step 5: Run the tests**

Run: `uv run pytest tests/unit/modules/connectors tests/unit/modules/chat/test_db_query.py -q`
Expected: PASS

- [ ] **Step 6: Gates and commit**

Run: `uv run ruff format --check . && uv run ruff check modules tests && uv run mypy modules/connectors && uv run lint-imports`
Expected: clean

```bash
git add modules/connectors/ai_defaults.py modules/connectors/public.py modules/connectors/provider_specs.py modules/connectors/provider_specs_tables.py tests/unit/modules/connectors/test_ai_defaults.py tests/unit/modules/chat/test_db_query.py
git commit -m "feat(connectors): derive RAG and graph defaults from source data kind"
```

---

### Task 2: Built-in enable and catalog use the defaults

**Files:**
- Modify: `modules/connectors/builtins.py:128-148` (`BuiltinSourceRead`), `:156` (comment), `:427-460` (`_read`), `:738-750` (create branch of the enable path)
- Modify: `apps/web/src/core/api-types.gen.ts` (generated)
- Test: `tests/unit/modules/connectors/test_builtins.py`

**Interfaces:**
- Consumes: `source_ai_defaults(provider) -> SourceAiDefaults` from Task 1.
- Produces: two new fields on `BuiltinSourceRead`, both required booleans set in `_read`:
  `default_rag_index_enabled: bool`, `default_graph_enabled: bool`. Task 5 reads them as `row.default_rag_index_enabled` / `row.default_graph_enabled`.

- [ ] **Step 1: Write the failing tests**

Follow the fixtures already used in `test_builtins.py` for enabling a built-in. Add:

- `test_enable_new_news_builtin_without_flags_turns_rag_and_graph_on`: created `Source` has `rag_index_enabled is True` and `graph_enabled is True`.
- `test_enable_new_event_builtin_without_flags_turns_rag_on_graph_off`: `True` / `False`.
- `test_enable_new_measurement_builtin_without_flags_turns_both_off`: `False` / `False`.
- `test_enable_new_measurement_builtin_explicit_flags_win`: request `graph_enabled=True, rag_index_enabled=True` → both `True`.
- `test_enable_new_news_builtin_explicit_false_wins`: request both `False` → both `False`.
- `test_reenable_existing_builtin_without_flags_keeps_stored_flags`: an existing paused news source stored with `graph_enabled=False, rag_index_enabled=False`, enabled with no flags → still `False` / `False`.
- `test_builtin_read_carries_kind_defaults`: for one news, one event and one measurement spec, the `BuiltinSourceRead` row has `default_rag_index_enabled` / `default_graph_enabled` equal to `source_ai_defaults(spec.id)`.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/unit/modules/connectors/test_builtins.py -v -k "defaults or flags or stored"`
Expected: FAIL (graph is `False` for news; read model has no `default_*` fields)

- [ ] **Step 3: Implement**

In the create branch, resolve each flag as `payload.<flag> if payload.<flag> is not None else source_ai_defaults(provider).<flag>`. Leave the re-enable branch (`builtins.py:754-760`) as it is: it already patches only flags that were sent. Add the two fields to `BuiltinSourceRead` and fill them in `_read`. Fix the comment at `:156` to say new sources take the default for their data kind.

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/unit/modules/connectors -q`
Expected: PASS

- [ ] **Step 5: Regenerate API types**

Run: `npm --prefix apps/web run gen:api` then `npm --prefix apps/web run gen:api:check`
Expected: check passes; the diff in `api-types.gen.ts` adds only the two fields.
If the generator needs a running API or other setup that is not available, stop and report rather than hand-editing the generated file.

- [ ] **Step 6: Gates and commit**

Run: `uv run ruff format --check . && uv run ruff check modules tests && uv run mypy modules/connectors`

```bash
git add modules/connectors/builtins.py tests/unit/modules/connectors/test_builtins.py apps/web/src/core/api-types.gen.ts
git commit -m "feat(connectors): apply data-kind AI defaults on built-in enable"
```

---

### Task 3: Turning RAG off stops vector retrieval

**Files:**
- Modify: `modules/search/public.py:550-559` (`_vector_ids` clause list)
- Test: `tests/unit/modules/search/test_vector_query_shape.py`

**Interfaces:**
- Consumes / Produces: none. `_vector_ids` keeps its signature.

- [ ] **Step 1: Report impact**

`_vector_ids` is on the chat retrieval path. Run GitNexus impact upstream on `_vector_ids` and state the risk level before editing. On HIGH or CRITICAL, stop and report.

- [ ] **Step 2: Write the failing tests**

Follow how `test_vector_query_shape.py` captures the executed SQL. Add:

```python
def test_vector_query_requires_rag_enabled_source() -> None:
    sql = _captured_vector_sql()  # the file's existing capture helper
    assert "s.rag_index_enabled = true" in sql


def test_vector_query_excludes_skip_embedding_sources_but_keeps_unset() -> None:
    sql = _captured_vector_sql()
    assert "coalesce((s.configuration ->> 'skip_embedding')::boolean, false) = false" in sql
```

Use the file's real helper name. The second assertion pins the null-safe form: a missing key or JSON `null` must stay retrievable.

- [ ] **Step 3: Run to verify they fail**

Run: `uv run pytest tests/unit/modules/search/test_vector_query_shape.py -v`
Expected: the two new tests FAIL

- [ ] **Step 4: Add the two clauses to the `clauses` list in `_vector_ids`**

Exactly the two strings asserted above, next to `"s.status = 'active'"`, with a comment that they mirror `eligible_chunks` in `modules/search/indexing/_common.py:470-474` so a source the owner opted out stops being retrieved even though its embeddings remain in the generation.

- [ ] **Step 5: Run the tests**

Run: `uv run pytest tests/unit/modules/search -q`
Expected: PASS, including the existing partial-index shape tests (the generation literal predicate must be unchanged).

- [ ] **Step 6: Gates and commit**

Run: `uv run ruff format --check . && uv run ruff check modules tests && uv run mypy modules/search`

```bash
git add modules/search/public.py tests/unit/modules/search/test_vector_query_shape.py
git commit -m "fix(search): stop retrieving sources with RAG indexing turned off"
```

---

### Task 4: Re-enabling graph resumes parked work

**Files:**
- Modify: `modules/knowledge/entities/_extraction.py:39-78` (`schedule_extraction_work`)
- Modify: `modules/timeline/_extraction_work.py` (the timeline `schedule_extraction_work`)
- Test: `tests/unit/modules/knowledge/test_entity_worker_scheduling.py`
- Test: `tests/unit/modules/timeline/test_worker_recovery.py`

**Interfaces:**
- Consumes / Produces: none. Both functions keep their signatures.

Background: when the owner turns graph off after work is queued, the claim step parks the row as `status="blocked"`, `error_code="graph_disabled"` with no fingerprint (`modules/knowledge/entities/_worker/claim.py:304-308`, `modules/timeline/worker.py:337`). Dependency recovery only looks at `ai_policy_denied` / `structured_unsupported`, and `schedule_extraction_work` returns the existing row unchanged, so the version is never extracted.

- [ ] **Step 1: Confirm every caller is gated on the source switch**

Use GitNexus `context` on both `schedule_extraction_work` functions and read each caller. Expected: every caller runs only for a source with `graph_enabled` true (`modules/knowledge/entities/_worker/ready.py:224` returns early otherwise; the recovery scan in `_worker/recover.py:175-186` schedules graph-enabled sources). If any caller can reach either function for a graph-disabled source, do not put the reset inside the function: put it at the gated callers instead, and say so in the hand-back.

- [ ] **Step 2: Write the failing tests**

Using each file's existing fixtures for a scheduled work row:

- `test_schedule_releases_graph_disabled_work` (entities): a row with `status="blocked"`, `error_code="graph_disabled"`, `next_attempt_at=datetime.max` → after `schedule_extraction_work` for the same identity: `status == "pending"`, `error_code is None`, `next_attempt_at <= now`, same row id, `source_generation` unchanged.
- `test_schedule_keeps_other_blocked_work` (entities), parametrised over `"local_only_source"`, `"document_unavailable"`, `"ai_policy_denied"`: status, error code and `next_attempt_at` unchanged.
- The same two tests for the timeline function in `test_worker_recovery.py`.

- [ ] **Step 3: Run to verify they fail**

Run: `uv run pytest tests/unit/modules/knowledge/test_entity_worker_scheduling.py tests/unit/modules/timeline/test_worker_recovery.py -v -k "graph_disabled or other_blocked"`
Expected: the release tests FAIL (row stays blocked)

- [ ] **Step 4: Implement the release in both functions**

After the row is locked: if `status == "blocked"` and `error_code == "graph_disabled"`, set `status = "pending"`, `error_code = None`, `next_attempt_at = now (UTC)`. Leave `attempts`, `source_generation` and the fingerprint untouched. Add a comment explaining why only this code is released: it records an owner switch, not a failure, and reaching this function means the switch is on again. Use the timeline model's own column names if they differ.

- [ ] **Step 5: Run the tests**

Run: `uv run pytest tests/unit/modules/knowledge tests/unit/modules/timeline -q`
Expected: PASS

- [ ] **Step 6: Gates and commit**

Run: `uv run ruff format --check . && uv run ruff check modules tests && uv run mypy modules/knowledge modules/timeline && uv run lint-imports`

```bash
git add modules/knowledge/entities/_extraction.py modules/timeline/_extraction_work.py tests/unit/modules/knowledge/test_entity_worker_scheduling.py tests/unit/modules/timeline/test_worker_recovery.py
git commit -m "fix(knowledge): resume graph extraction after the source switch is turned back on"
```

---

### Task 5: Frontend forms follow the backend defaults

**Files:**
- Modify: `apps/web/src/modules/sources/builtin-sources.tsx:433`
- Modify: `apps/web/src/modules/sources/starter-pack-wizard.tsx:109-110`
- Modify: `apps/web/src/modules/sources/shared-settings-fields.tsx:195,203`
- Modify: `apps/web/src/modules/sources/use-connector-draft.ts:67`
- Modify: the `en-us` and `vi-vi` `sources.json` locale files
- Modify: `docs/IMPLEMENTATION_STATUS.md` (new dated entry at the top)
- Test: `builtin-sources.test.tsx`, `starter-pack-wizard.test.tsx`, `use-connector-editor.test.tsx`, and the test file next to `shared-settings-fields.tsx` (create `shared-settings-fields.test.tsx` if none exists)

**Interfaces:**
- Consumes: `default_rag_index_enabled: boolean` and `default_graph_enabled: boolean` on each built-in row (Task 2).

Use the `umwelt-os-ui-system` skill for this task.

- [ ] **Step 1: Write the failing tests**

- `builtin-sources.test.tsx`: opening the enable form for a row with `default_graph_enabled: true, default_rag_index_enabled: true` shows both switches on; for a row with both `false`, both off. Update the fixture at `:94-95` to carry the two new fields.
- `starter-pack-wizard.test.tsx:277`: the enable call for a source the owner did not touch carries neither `graph_enabled` nor `rag_index_enabled` (`expect(call[4]).not.toHaveProperty('graph_enabled')`, same for `rag_index_enabled`); the other asserted fields stay.
- `shared-settings-fields` test: with `value` holding neither flag, both checkboxes render `aria-checked="mixed"` and the hint text is shown; after one click `patch` is called with `{ graph_enabled: true }`.
- `use-connector-editor.test.tsx:139`: a fresh custom connector draft is `{ graph_enabled: true, rag_index_enabled: true }`. Line `:142` (saved source keeps its stored `false`/`false`) stays as is.

- [ ] **Step 2: Run to verify they fail**

Run: `npm --prefix apps/web test -- src/modules/sources`
Expected: the new and changed assertions FAIL

- [ ] **Step 3: Implement**

- `builtin-sources.tsx`: initialise `aiOptions` from the row being enabled (`default_graph_enabled`, `default_rag_index_enabled`) instead of the literal.
- `starter-pack-wizard.tsx`: remove the two hardcoded flags from the per-source options so the backend default applies; flags from the shared block still flow through `sharedBuiltinOptions` (`starter-packs.ts:273-274`), which already sends only touched values.
- `shared-settings-fields.tsx`: `checked={value.graph_enabled ?? 'indeterminate'}` and the same for `rag_index_enabled`; first click on an indeterminate box sets `true`. Under the two boxes, when at least one is untouched, show the hint from locale key `sharedSettings.aiDefaultHint`: en-us "Untouched switches use the default for each source type." / vi-vi "Công tắc chưa chỉnh sẽ dùng mặc định theo từng loại nguồn."
- `use-connector-draft.ts:67`: `source?.graph_enabled ?? true` (custom connectors are not in the catalog, so both default on).

- [ ] **Step 4: Run tests and gates**

Run: `npm --prefix apps/web test -- src/modules/sources && npm --prefix apps/web run typecheck && npm --prefix apps/web run lint`
Expected: PASS, clean

- [ ] **Step 5: Status entry**

Add a dated entry at the top of `docs/IMPLEMENTATION_STATUS.md` in the style of the existing ones: what changed (defaults table, the two fixes, the removed spec field), evidence with real test counts, and what was not run (browser check, Playwright, Docker). In the same edit, mark the 2026-11-24 "Product finding" line about `rag_index_enabled=false` as superseded by this entry.

- [ ] **Step 6: Full unit run and commit**

Run: `uv run pytest tests/unit -q` and `npm --prefix apps/web test`
Expected: PASS. Report real counts and any failure verbatim.

```bash
git add apps/web/src/modules/sources apps/web/src/locales docs/IMPLEMENTATION_STATUS.md
git commit -m "feat(web): source forms follow data-kind AI defaults"
```

Adjust the locale path in `git add` to where `sources.json` actually lives.
