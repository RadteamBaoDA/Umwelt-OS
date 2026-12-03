# Bulk add datasources + gadgets, with quick templates — design

Date: 2026-12-01 · Status: draft for owner approval · Branch base: `enhance/chat-datasource`

## Intent

The owner wants to add many datasources at once with the **same settings entered once**, instead of
configuring each source and each gadget separately. After the sources exist, gadgets should be created
for them automatically, grouped by data type, on a dashboard. Curated **templates** make the common
combinations a one-click action.

## Goals

- Pick many keyless built-in sources (checkbox list) **or** a template, fill shared settings once, add all.
- Shared settings apply to every selected source: schedule interval, max items, include/exclude keywords,
  max age (days), graph and RAG toggles.
- Gadgets created automatically, **grouped by data type** (owner choice B): sources of the same shape share
  one gadget (news and events are separate types); a gadget holds at most 32 sources and
  overflow goes to a second one. Measurement sources (prices, FX, indicators) get one gadget each.
- Owner sees a **preview** of the gadgets and layout before anything is placed on the dashboard.
- About 10–15 curated, code-defined templates (owner choice A), all keyless.

## Non-goals

- Owner-saved templates (no new table, no template CRUD). Add later if needed.
- Bulk editing provider-specific options (`gdelt_query`, `fx_base`, `nvd_severity`, …). These keep their
  provider defaults; templates may still preset them per item, as starter packs already do.
- Providers that need an API key. They are shown disabled with a "needs key" marker and never bulk-added.
- A single server endpoint that enables sources and creates gadgets in one transaction (rejected, see
  Approaches).

## Anti-goals

- A half-built dashboard with no way to tell what happened: every per-source failure must be visible
  with a retry, and gadgets are only placed after an explicit apply of a preview.
- Duplicated sources: re-running a template must not create a second copy of an existing source.
- Breaking module boundaries (dashboard must not call into connectors to enable sources).

## Constraints (from the code today)

- Built-in enable is `POST /builtins/{provider}/enable` with `BuiltinEnableRequest`
  (`modules/connectors/builtins.py:151`); it is idempotent and only accepts options listed in the
  built-in's `applicable_options`; `schedule_interval_minutes` ∈ {15, 30, 60, 360, 1440} and must be
  ≥ the built-in's `min_interval_minutes` (422 otherwise).
- Scoped sources go through `createScopedSource` (`apps/web/src/modules/sources/api.ts`).
- Starter packs (`apps/web/src/modules/sources/starter-packs.ts`, `starter-pack-wizard.tsx`) already
  create a list of built-in + scoped items client-side with per-row state creating/done/exists/failed.
- Preset preview/apply (`modules/dashboard/_presets.py:337`, `:567`) already: takes explicit
  `slot_sources` per slot, computes a fingerprinted preview with layouts, and applies in mode
  `create` / `replace` / `append` with revision checks (409 on drift). `PresetPreviewRequest.slot_sources`
  is capped at 16 slots × 32 sources.
- Renderers (`modules/dashboard/gadgets.py` `RENDERERS`) declare `source_mode`, `accepted_shapes`,
  `max_sources`; `source_data_shapes(provider, type)` gives each source's shapes.
- Dashboard caps: 100 instances, 100 layout items, 200 definitions per owner, 20 grid columns.

## Approaches considered

1. **All client-side.** Extend the starter-pack wizard, create definitions/instances from the browser.
   No backend change, but re-implements shape→renderer grouping in TypeScript (duplicating server
   logic) and leaves a half-built dashboard on mid-run failure.
2. **One backend bulk endpoint** (`POST /bulk-setup`) enabling sources and creating gadgets together.
   Fewest requests, but the dashboard module would call source enabling in connectors (boundary break),
   and enabling schedules fetches, so it cannot be one clean transaction.
3. **Hybrid — chosen by the owner.** Browser enables sources through the existing idempotent endpoints;
   backend gains an **auto preset** that groups a given list of source ids by data shape into slots and
   reuses the existing preview → apply flow. Templates live in `starter-packs.ts` as source lists +
   shared settings. Grouping logic stays server-side next to the renderer catalog, preview is free, and
   module boundaries hold.

## Design

### Flow (owner's view)

```
[Bulk add]  Template: [ Developer ▾ ]   or pick sources:
☑ BBC World  ☑ HN Top  ☑ Lobsters  ☑ NVD  ☐ TMDB (needs key)
── Shared settings ──
Interval [30 min ▾]  Max items [50]  Include [..]  Exclude [ads]  Max age [7 d]  ☑ Graph ☑ RAG
── Gadgets ──  ☑ Create gadgets on: (•) current dashboard  ( ) new dashboard
[Add 4 sources]
  BBC World ✓   HN Top ✓   Lobsters ✓ already added   NVD ✗ retry
[Preview gadgets]  → News (2 sources), Events (1), …   layout thumbnail
[Apply]
```

### Frontend (`apps/web/src/modules/sources/`)

- Evolve the starter-pack wizard into the bulk-add wizard (same `WizardShell`); keep its per-row
  creation state and error mapping. Two entry modes: **template** (items from the template) and
  **free pick** (checkbox list of keyless built-ins from `listBuiltinSources`; keyed ones disabled).
- A shared-settings block. For each item, send only the shared fields that item's built-in lists in
  `applicable_options`; the interval is raised to that provider's `min_interval_minutes` (existing
  `clampInterval`). Template item options and the in-row edit fields (`ItemEdit`) still apply and
  override shared values for that item.
- **Existing sources are skipped (owner decision).** `enable_builtin` never answers "already added": it
  reuses the source, overwrites saved options with any sent values, and un-pauses a paused source. So the
  wizard must **not** call enable for a built-in that already has a `source_id` in `listBuiltinSources`
  (and must not re-create a scoped item that already exists, matched as the current wizard does). Such
  rows show "already added"; an active one contributes its existing id to the gadget preview, a paused
  one stays paused and is left out of the preview. The dead `builtin.alreadyAdded` mapping is not relied on.
- Enable **sequentially**, one request at a time, like the current wizard (our call: the enable route
  re-checks the owner access fence and answers 409 on revision races, so parallel enables would fail
  spuriously).
- Shared settings on **scoped** template items (our call): only `schedule_interval_minutes` (clamped to
  the catalog floor) and `max_items` where the scoped config has that field are applied at create time;
  graph/RAG are not applied to scoped items, and the UI marks those rows "shared settings partly apply".
- Failed rows show the reason and a retry button; gadget preview uses only the successful source ids.
- Gadget step (optional, checkbox on by default): call auto-preset preview with the source ids, show
  slot list + warnings + layout, then apply in `append` mode on the current dashboard (with its
  revision) or `create` mode for a new dashboard. On 409 drift, re-preview and ask again.
- i18n strings in both `en-us` and `vi-vi`; UI follows `umwelt-os-ui-system` (shadcn primitives,
  semantic tokens).

### Templates (code-defined)

- Extend `STARTER_PACKS` (rename to templates in UI text only if cheap) with an optional
  `shared` settings object per template. Keep existing packs; add new ones to reach ~10–15, all keyless,
  e.g. Developer, Security, Tech news, World news, Natural hazards, Weather, Finance VN, Markets/FX,
  Crypto, Jobs, Media, Science. Exact membership is the builder's call from `BUILTIN_PROVIDERS` and the
  existing scoped specs; entries for providers the server does not list stay hidden (existing behavior).

### Backend: auto preset (`modules/dashboard/`)

- New request field on preview/apply for the auto preset: `auto_source_ids: list[UUID]`
  (distinct, bounded — builder picks the cap; must not let the result exceed 16 slots or the dashboard's
  remaining instance/layout capacity). Valid only with preset id `auto`; `slot_sources` must be empty
  with it. Other presets reject `auto_source_ids`.
- Pure function in `gadgets.py` that turns `(id, provider, type)` tuples into slots:
  1. For each source pick the first renderer, in a fixed priority list of `available` renderers
     (news_feed first, then measurement/observation, media, project, …), whose `accepted_shapes`
     intersect the source's shapes, and record the matched **primary shape** (the first of the source's
     shapes, in a fixed shape order, that the renderer accepts).
  2. **Group key = (renderer, primary shape)** (our call, per the owner's "group by data type"): news
     and event sources both fit `news_feed` but become separate gadgets (e.g. "News" vs "Events"). Chunk
     each multi-source group by the renderer's `max_sources` (32 default).
  3. **Measurement renderers (`MEASUREMENT_RENDERERS`): one gadget per source** (our call). Preview seeds
     a measurement scope only for single-source slots, and `finance_chart` needs exactly one metric, so
     this keeps every created gadget working on apply without extending the seeding logic.
  4. Slot ids deterministic: `<renderer>_<shape>_<n>`; labels from a shape label (e.g. "News",
     "Events", "Media") + n, or the source name for single-source measurement gadgets.
  5. Sources with no compatible renderer are returned as an `unplaced` warning, not an error.
- Preview fingerprint covers the generated slots (existing behavior), so apply recomputes them from the
  same ids and rejects drift. `_preview_layouts` needs the dynamic slot list instead of `preset.slots`.
- `auto` is not listed in `GET /dashboard-presets` (it has no static slots) or is listed with empty
  slots — builder's call.
- Live map slots are not produced by auto (maps stay in the static presets).

## Error handling

- Per-source failures (terms, operator disabled, interval floor) map through the existing
  `builtinEnableErrorKey` / `intervalBelowMinimum`; never block other rows.
- Preview warnings (`source_unavailable`, `source_incompatible`, `unplaced`, capacity) are shown; apply
  is disabled when the preview would exceed dashboard caps.
- 409 on apply → re-preview.

## Testing

- pytest: grouping function (shape routing, news vs event split, chunking at 32, one gadget per measurement source, unplaced, determinism), preview/apply
  of `auto` (fingerprint stable, drift rejected, caps enforced, `auto_source_ids` rejected on other
  presets).
- Vitest: shared-settings merge per `applicable_options` + interval clamp, sequential run + retry state,
  existing sources skipped (no enable call, paused ones left out of preview).
- Playwright (owner approval needed for the Docker harness): template → add → preview → apply on a
  dashboard.

## Left to the builder

- Exact template membership and the per-template shared defaults.
- Renderer priority order and the `auto_source_ids` cap.
- Whether `auto` appears in the preset catalog.
- Whether the wizard file is renamed or extended in place.
