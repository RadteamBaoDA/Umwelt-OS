# Bulk Add Datasources + Gadgets with Templates — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Owner picks a template (or free-picks built-ins), enters shared settings once, adds all sources, then previews and applies auto-grouped gadgets on a dashboard.

**Architecture:** Browser enables sources sequentially through the existing starter-pack wizard (extended with a template picker, free pick and shared settings). Backend gains an `auto` preset: preview/apply accept `auto_source_ids`, a pure function groups them by data shape into slots, and the existing fingerprinted preview → apply flow does the rest.

**Tech Stack:** FastAPI + Pydantic + SQLAlchemy (pytest), Next.js + React + TanStack Query + next-intl + shadcn/ui (Vitest).

**Spec:** `docs/superpowers/specs/2026-12-01-bulk-add-templates-design.md`

## Global Constraints

- Repo rules (`AGENTS.md`): GitNexus `impact` upstream before editing any function/class (report risk; HIGH/CRITICAL → warn owner; UNKNOWN → confirm by text search); `detect_changes({scope: "all"})` before each commit.
- Every new/changed named function, component or hook gets a JSDoc block / Python docstring stating its contract.
- Frontend: semantic tokens only, compose `apps/web/src/components/ui` primitives, strings in both `en-us` and `vi-vi` message files (namespace `sources` / `dashboard`).
- Existing sources are never re-enabled: no enable call for a built-in whose `source_id` is set; paused (`source_id && !enabled`) stay paused and are excluded from gadget ids.
- Sources are enabled sequentially (one request in flight).
- Templates are code-defined and keyless; no new DB table, no migration.
- Auto grouping key = (renderer, primary shape); measurement renderers (`MEASUREMENT_RENDERERS`) and `single`-mode renderers get one gadget per source; multi groups chunk at the renderer's `max_sources` or 32.
- Commit locally only; never push.

## Review Focus

1. **Template contains a paused source** → no enable request for it, row shows "already added", its id is not sent to the auto preview. (Task 4 test `skips paused built-in and excludes it from gadget ids`.)
2. **Every selected source fails** → gadget step is not offered (no preview with an empty id list). (Task 5 test `hides gadget step when no source succeeded`.)
3. **Dashboard edited between preview and apply** (409 `preview_changed` / `revision_conflict`) → step shows a "changed, preview again" message and re-previews on click; nothing half-applied. (Task 5 test `re-previews after 409`.)
4. **Too many gadgets** (> 16 auto slots → 422; append over 100 instances → 409 `instance_limit`) → readable error, Apply disabled, sources stay added. (Task 2 test `auto preview rejects more than 16 slots`; Task 5 test `shows limit error`.)
5. **Shared interval below a provider floor** → silently raised via `clampInterval`, never a 422. (Task 3 test `clamps shared interval to provider floor`.)

---

### Task 1: Auto slot builder (pure)

**Files:**
- Modify: `modules/dashboard/gadgets.py` (add after `propose_slot_sources`)
- Test: `tests/unit/modules/dashboard/test_auto_preset.py` (create)

**Interfaces:**
- Produces:
  - `AUTO_PRESET_ID = "auto"`, `MAX_AUTO_SLOTS = 16`
  - `@dataclass(frozen=True, slots=True) class AutoSource: id: UUID; provider: str | None; type: str; name: str`
  - `@dataclass(frozen=True, slots=True) class AutoPresetPlan: preset: DashboardPreset; slot_sources: dict[str, list[UUID]]; unplaced: list[UUID]`
  - `def build_auto_preset(sources: Sequence[AutoSource]) -> AutoPresetPlan` — raises `ValueError("auto preset would create more than 16 gadgets")` above `MAX_AUTO_SLOTS`.

Routing table (fixed order; first entry whose shape is in `source_data_shapes(provider, type)` wins and sets the primary shape):

```python
AUTO_ROUTES: tuple[tuple[DataShape, str], ...] = (
    ("news", "news_feed"), ("event", "news_feed"), ("job", "job_list"),
    ("messages", "telegram_feed"), ("media", "media_feed"), ("video", "media_feed"),
    ("project_activity", "github_project"), ("weather", "weather"),
    ("series", "finance_chart"), ("measurement", "provider_observation"),
)
AUTO_SHAPE_LABELS = {"news": "News", "event": "Events", "job": "Jobs", "messages": "Messages",
    "media": "Media", "video": "Media", "project_activity": "Projects", "weather": "Weather",
    "series": "Markets", "measurement": "Indicators"}
```

Sources matching no route (e.g. `located` only) go to `unplaced`. Within a group sources sort by `(provider or "", type, str(id))`. Slot id `f"{renderer}_{shape}_{n}"` (n from 1, per group key); slots ordered by route order then n. Label: per-source slots (measurement/single) use `AutoSource.name`; multi slots use the shape label, plus `f" {n}"` when the group has more than one chunk. Preset: `DashboardPreset(AUTO_PRESET_ID, "Quick add", "purpose", slots)`; slot `size=None`, `providers=()`. `AUTO_PRESET_ID` must not be added to `PRESETS`.

- [ ] **Step 1: GitNexus** — `impact({target: "propose_slot_sources", direction: "upstream"})` (adjacent edit; record risk).
- [ ] **Step 2: Write failing tests** in `test_auto_preset.py` with `source_data_shapes` monkeypatched on `modules.dashboard.gadgets` (map provider → shapes) so the test is catalog-independent:
  - `test_news_and_events_split`: providers bbc(news), hn(news), nvd(event) → slots `news_feed_news_1` (bbc, hn) and `news_feed_event_1` (nvd), labels "News", "Events".
  - `test_measurement_one_gadget_per_source`: fx(measurement), wb(measurement) → two `provider_observation_measurement_{1,2}` slots, labels = source names.
  - `test_chunks_at_32`: 33 news sources → `news_feed_news_1` (32), `news_feed_news_2` (1), labels "News 1", "News 2".
  - `test_unplaced_located_only`: located-only source → in `plan.unplaced`, no slot.
  - `test_deterministic_regardless_of_input_order`: shuffled input → equal `plan`.
  - `test_more_than_16_slots_raises`: 17 measurement sources → `pytest.raises(ValueError)`.
- [ ] **Step 3: Run** `.venv/Scripts/python.exe -m pytest tests/unit/modules/dashboard/test_auto_preset.py -q` → FAIL (import error).
- [ ] **Step 4: Implement** `AutoSource`, `AutoPresetPlan`, `AUTO_ROUTES`, `AUTO_SHAPE_LABELS`, `build_auto_preset` in `gadgets.py` with docstrings.
- [ ] **Step 5: Run** same command → PASS; also `pytest tests/unit/modules/dashboard -q` → no regressions.
- [ ] **Step 6: Commit** `feat(dashboard): group sources into auto preset slots by data shape` (after `detect_changes`).

---

### Task 2: Auto preset through preview/apply

**Files:**
- Modify: `modules/dashboard/schemas.py` (`PresetPreviewRequest` ~l.404, `PresetPreviewRead` ~l.771)
- Modify: `modules/dashboard/gadgets.py` (`validate_preset_slot_sources` signature)
- Modify: `modules/dashboard/_presets.py` (`preview_preset` ~l.337, `apply_preset` ~l.567)
- Modify: `tests/unit/modules/dashboard/test_preset_monitor_append.py:77` (new validator signature)
- Test: `tests/unit/modules/dashboard/test_auto_preset.py` (extend)

**Interfaces:**
- Consumes: Task 1 `build_auto_preset`, `AutoSource`, `AUTO_PRESET_ID`.
- Produces:
  - `PresetPreviewRequest.auto_source_ids: list[UUID] = Field(default_factory=list, max_length=64)` (distinct, validated in the existing `ensure_unique_slot_sources`-style validator). Inherited by `PresetApplyRequest`.
  - `PresetPreviewRead.unplaced_source_ids: list[UUID] = []` (part of the fingerprinted dict).
  - `gadgets.validate_preset_slot_sources(preset: DashboardPreset, slot_sources: Mapping[str, Sequence[UUID]]) -> None` (takes the preset object instead of an id).
  - `async def _resolve_preset(session, preset_id: str, payload: PresetPreviewRequest, *, scope, multi_workspace_enabled) -> tuple[DashboardPreset, dict[str, list[UUID]], list[UUID]]` in `_presets.py`: for `AUTO_PRESET_ID` → `ValueError` if `auto_source_ids` empty or `slot_sources` non-empty; reads `_source_states` in batches of 32; ids without a state go to `unplaced`; returns `(plan.preset, plan.slot_sources, unplaced)`. Other ids → `gadgets.dashboard_preset(preset_id)` (KeyError → 404 as today), `ValueError` if `auto_source_ids` is non-empty, returns `(preset, dict(payload.slot_sources), [])`.
- HTTP: `POST /api/v1/dashboard-presets/auto/preview` and `/apply` with `{"auto_source_ids": [...]}`; 422 for empty ids / >16 slots / mixing with `slot_sources`. `GET /dashboard-presets` unchanged (auto not listed).

- [ ] **Step 1: GitNexus** — `impact` upstream on `preview_preset`, `apply_preset`, `validate_preset_slot_sources`, `PresetPreviewRequest`, `PresetPreviewRead`; report risk.
- [ ] **Step 2: Write failing tests** (append to `test_auto_preset.py`; monkeypatch `modules.dashboard._presets._source_states`, `_admit`, and `sources.list_active_source_kinds` as needed, `session=AsyncMock()`; follow existing preset unit tests for fixtures if one fits):
  - `test_preview_request_rejects_duplicate_auto_ids`: `PresetPreviewRequest(auto_source_ids=[a, a])` → `ValidationError`.
  - `test_resolve_auto_rejects_slot_sources`: auto with both fields → `ValueError`.
  - `test_resolve_static_rejects_auto_ids`: `"technology"` + `auto_source_ids` → `ValueError`.
  - `test_auto_preview_fingerprint_stable_and_lists_unplaced`: two previews with the same ids in different order → same `preview_fingerprint`; unknown id appears in `unplaced_source_ids`.
  - `test_auto_preview_rejects_more_than_16_slots`: 17 measurement sources → `ValueError`.
- [ ] **Step 3: Run** `pytest tests/unit/modules/dashboard/test_auto_preset.py -q` → new tests FAIL.
- [ ] **Step 4: Implement**: schema fields; validator signature change (update its one call site and the monitor test); `_resolve_preset`; in `preview_preset` use the resolved preset and slot mapping in place of `gadgets.dashboard_preset(preset_id)` / `payload.slot_sources`, add `unplaced_source_ids` to `proposed`; in `apply_preset` resolve once, use the resolved slot mapping for `_lock_selected_sources`, the per-slot `_validate_selected_sources` loop and the `preset_slots` passed to definition naming and `_place_applied_instances`, and pass `auto_source_ids` into the recomputed `PresetPreviewRequest`. `_preview_layouts` already takes the preset object.
- [ ] **Step 5: Run** `pytest tests/unit/modules/dashboard -q` and `.venv/Scripts/python.exe -m mypy modules/dashboard` and `ruff check modules/dashboard tests/unit/modules/dashboard` → all pass.
- [ ] **Step 6: Commit** `feat(dashboard): accept auto_source_ids on preset preview and apply`.

---

### Task 3: Frontend API types, shared settings helpers, templates

**Files:**
- Modify: `apps/web/src/modules/dashboard/api.ts` (`PresetPreviewRequest` ~l.306, `PresetPreview` ~l.312)
- Modify: `apps/web/src/modules/sources/starter-packs.ts`
- Modify: `apps/web/messages/{en-us,vi-vi}/sources.json` (or wherever `starter.pack*` keys live) — new template labels
- Test: `apps/web/src/modules/sources/starter-packs.test.ts` (create or extend if present)

**Interfaces:**
- Produces:
  - `PresetPreviewRequest.auto_source_ids?: string[]`; `PresetPreview.unplaced_source_ids: string[]`.
  - `export type SharedSettings = { schedule_interval_minutes?: 15 | 30 | 60 | 360 | 1440; max_items?: number; include_keywords?: string[]; exclude_keywords?: string[]; max_age_days?: number; graph_enabled?: boolean; rag_index_enabled?: boolean }`
  - `StarterPack.shared?: SharedSettings` (template defaults); `StarterPackId` gains `'security' | 'hazards' | 'world' | 'science' | 'markets'` (+ matching `labelKey`s).
  - `export function sharedBuiltinOptions(shared: SharedSettings, row: BuiltinSource): BuiltinItemOptions & Pick<SharedSettings, 'graph_enabled' | 'rag_index_enabled'>` — keeps only keys listed in `row.applicable_options` (graph/RAG always kept); interval via `clampInterval(shared.schedule_interval_minutes, row)`.
  - `export function sharedScopedConfig(shared: SharedSettings, entry: ConnectorCatalogEntry | undefined): Partial<ConnectorConfig>` — interval (clamped), `max_items`, `include_keywords`, `exclude_keywords`, `max_age_days`; never graph/RAG.
  - `export function freePickItems(builtins: BuiltinSource[]): BuiltinPackItem[]` — one item per listed built-in (`id = provider = row.id`).
- Template membership is the builder's call (keyless, from `BUILTIN_PROVIDERS` / existing scoped specs; unlisted built-ins are already hidden by `visiblePacks`). Target 12 templates total.

- [ ] **Step 1: Write failing tests**:
  - `filters shared options by applicable_options`: row with `applicable_options: ['max_items']`, shared `{max_items: 50, include_keywords: ['ai'], graph_enabled: true}` → `{max_items: 50, graph_enabled: true}`.
  - `clamps shared interval to provider floor`: shared 15, row `min_interval_minutes: 60` → `schedule_interval_minutes: 60`.
  - `scoped config never carries graph or rag`: result has no `graph_enabled`/`rag_index_enabled`.
  - `freePickItems maps every built-in`: two rows → two `kind: 'builtin'` items.
  - `every template id has en and vi labels`: iterate `STARTER_PACKS`, assert both message files contain `labelKey`.
- [ ] **Step 2: Run** `pnpm --dir apps/web vitest run src/modules/sources/starter-packs.test.ts` → FAIL.
- [ ] **Step 3: Implement** types, helpers (JSDoc), new templates with `shared` defaults, i18n labels.
- [ ] **Step 4: Run** same → PASS; `pnpm --dir apps/web typecheck` → PASS.
- [ ] **Step 5: Commit** `feat(sources): shared bulk settings and new quick-add templates`.

---

### Task 4: Wizard — template picker, free pick, shared settings, id collection

**Files:**
- Modify: `apps/web/src/modules/sources/starter-pack-wizard.tsx`
- Create: `apps/web/src/modules/sources/shared-settings-fields.tsx`
- Modify: `apps/web/messages/{en-us,vi-vi}/sources.json`
- Test: `apps/web/src/modules/sources/starter-pack-wizard.test.tsx` (extend)

**Interfaces:**
- Consumes: Task 3 helpers and types.
- Produces:
  - `export function SharedSettingsFields({ value, onChange }: { value: SharedSettings; onChange: (next: SharedSettings) => void })` — interval `Select` (15/30/60/360/1440), max items `Input type=number` 1–100, include/exclude comma lists (≤20 each), max age 1–365, Graph and RAG `Checkbox`.
  - Wizard choose step: a template `Select` ("Custom" + each visible template). Template → its items, `shared` prefilled from `pack.shared`. Custom → `freePickItems(builtins)`. Scoped rows show a note "shared settings partly apply" (`starter.sharedPartial`).
  - `createStarterItem` merge order: `{graph_enabled: false, rag_index_enabled: true}` < `sharedBuiltinOptions(shared, row)` < `builtinOptionsFor(item, text)` < name. Scoped: `scopedSpecFor(...)` configuration merged over `sharedScopedConfig(shared, entry)`.
  - `createStarterItem` returns `Promise<string>` (the source id: `createScopedSource` result id; for built-ins the enable response's source id — builder checks `enableBuiltinSource`'s return type and uses its id field).
  - New wizard state `sourceIds: string[]` = ids of rows that ended `done` + ids of selected-template rows already present **and active** (`builtinById.get(p)?.source_id` with `enabled === true`, or the matching existing scoped source with status `active`). Paused/inactive are excluded. Exposed to Task 5's step.
- Already-added rows keep today's behavior (`isItemAdded` → disabled, no request).

- [ ] **Step 1: GitNexus** — `impact` upstream on `StarterPackWizard`, `createStarterItem`, `runStarterItems`.
- [ ] **Step 2: Write failing tests** (mock `./api` as the existing test does):
  - `applies shared settings to every built-in`: pick template with 2 built-ins, set max items 50 → both `enableBuiltinSource` calls include `max_items: 50`.
  - `skips paused built-in and excludes it from gadget ids`: built-in with `source_id: 's1', enabled: false` → no enable call for it; collected ids lack `s1`.
  - `includes already active built-in id`: `source_id: 's2', enabled: true` in the template → collected ids contain `s2`.
  - `custom mode lists every built-in`.
  - `enables sequentially`: second enable not called before first resolves.
- [ ] **Step 3: Run** `pnpm --dir apps/web vitest run src/modules/sources/starter-pack-wizard.test.tsx` → FAIL.
- [ ] **Step 4: Implement** (keep existing tests green; extract helpers if the file grows past ~700 lines).
- [ ] **Step 5: Run** same + `pnpm --dir apps/web typecheck` + `pnpm --dir apps/web lint` → PASS.
- [ ] **Step 6: Commit** `feat(sources): template picker, free pick and shared settings in bulk add wizard`.

---

### Task 5: Gadget step (auto preview → apply)

**Files:**
- Create: `apps/web/src/modules/sources/bulk-gadget-step.tsx`
- Modify: `apps/web/src/modules/sources/starter-pack-wizard.tsx` (render step after the progress step; new optional prop)
- Modify: `apps/web/src/modules/dashboard/dashboard-page.tsx` (`ConnectedStarterWizard` passes the active dashboard)
- Modify: `apps/web/messages/{en-us,vi-vi}/sources.json`
- Test: `apps/web/src/modules/sources/bulk-gadget-step.test.tsx` (create)

**Interfaces:**
- Consumes: Task 2 HTTP contract; Task 3 `auto_source_ids` / `unplaced_source_ids` types; Task 4 `sourceIds`.
- Produces:
  - `StarterPackWizard` prop `targetDashboard?: { id: string; revision: number }`.
  - `export function BulkGadgetStep({ sourceIds, targetDashboard, onApplied }: { sourceIds: string[]; targetDashboard?: { id: string; revision: number }; onApplied: (dashboardId: string) => void })`.
  - Behavior: checkbox "Create gadgets" (default on). Target radio: "Current dashboard" (only when `targetDashboard`, default) → `mode: 'append'`, `target_dashboard_id`, `expected_revision`; "New dashboard" → `mode: 'create'`. "Preview" calls `previewDashboardPreset('auto', {auto_source_ids, target_dashboard_id})`; shows slot labels with source counts, per-slot warnings, unplaced count. "Apply" calls `applyDashboardPreset('auto', {..., preview_fingerprint})`; on success invalidate `dashboardKeys` and call `onApplied`. On 409 → message `starter.gadgetsChanged` + re-preview button; on 409 `instance_limit`/422 → message `starter.gadgetsLimit`, Apply disabled.
  - Step renders only when `!running && sourceIds.length > 0`.
- `ConnectedStarterWizard` receives `targetDashboard` from the page's active dashboard (`{id, revision}`); onboarding and source-list mounts pass nothing (→ new dashboard only).

- [ ] **Step 1: GitNexus** — `impact` upstream on `ConnectedStarterWizard`, `StarterPackWizard`.
- [ ] **Step 2: Write failing tests** (mock `@/modules/dashboard/api`):
  - `previews with auto ids and appends to current dashboard`: assert preview called with `('auto', {auto_source_ids: ['a','b'], target_dashboard_id: 'd1'})`, apply with `mode: 'append', expected_revision: 3, preview_fingerprint: 'f'.repeat(64)`.
  - `creates new dashboard without target`: apply `mode: 'create'`.
  - `re-previews after 409`: apply rejects `ApiError` 409 `preview_changed` → message shown; clicking re-preview calls preview again.
  - `shows limit error`: apply rejects 409 `instance_limit` → limit message, Apply disabled.
  - `hides gadget step when no source succeeded` (in wizard test): all enables fail → no "Create gadgets" control.
- [ ] **Step 3: Run** `pnpm --dir apps/web vitest run src/modules/sources/bulk-gadget-step.test.tsx src/modules/sources/starter-pack-wizard.test.tsx` → FAIL.
- [ ] **Step 4: Implement** with shadcn primitives (`Button`, `Checkbox`, `RadioGroup`, `Badge`), semantic tokens, i18n en/vi.
- [ ] **Step 5: Run** same + typecheck + lint → PASS.
- [ ] **Step 6: Commit** `feat(sources): auto-grouped gadget step after bulk add`.

---

### Task 6: Whole-flow verification

- [ ] **Step 1:** `pytest tests/unit/modules/dashboard -q`; `pnpm --dir apps/web vitest run src/modules/sources src/modules/dashboard`; `pnpm --dir apps/web typecheck`; `pnpm --dir apps/web lint`; `ruff check modules/dashboard`; `mypy modules/dashboard` → all pass (report real output).
- [ ] **Step 2:** Browser check on the running dev app (Chrome DevTools MCP): open dashboard → starter wizard → pick "Security" template, set interval 60 / max items 30 → Add → preview shows "News"/"Events" style slots → Apply → gadgets appear in a new group; re-run the same template → all rows "already added", no new sources. Screenshot for the owner.
- [ ] **Step 3:** `detect_changes({scope: "all"})` clean; update `docs/IMPLEMENTATION_STATUS.md` with one line for this feature; commit `docs: record bulk add templates status`.
