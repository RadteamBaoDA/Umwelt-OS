'use client';

import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslations } from 'next-intl';
import { useEffect, useState, type Dispatch, type SetStateAction } from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { useWorkspaceSession } from '@/core/app-shell/workspace-shell';
import {
  clampInterval,
  connectorKeys,
  createScopedSource,
  enableBuiltinSource,
  getConnectorCatalog,
  getConnectorConfiguration,
  intervalBelowMinimum,
  listBuiltinSources,
  listAllSources,
  sourceKeys,
  type BuiltinSource,
  type ConnectorCatalogEntry,
  type Source,
} from './api';
import { builtinEnableErrorKey } from './builtin-sources';
import { BulkGadgetStep } from './bulk-gadget-step';
import { hasSharedSettings, SharedSettingsFields } from './shared-settings-fields';
import { WizardShell } from './source-wizard';
import {
  builtinOptionsFor,
  defaultEditText,
  editTextValid,
  freePickItems,
  scopedSpecFor,
  sharedBuiltinOptions,
  sharedScopedConfig,
  STARTER_PACKS,
  type PackItem,
  type SharedSettings,
  type StarterPack,
} from './starter-packs';

/** Per-row creation state; `error` is a `sources` message key shown for failed rows. */
type RowStatus = {
  state: 'creating' | 'done' | 'exists' | 'failed';
  error?: 'builtinError.operator' | 'builtinError.terms' | 'builtinError.generic' | 'schedule.belowMinimum';
};

/** Maps a failed create to a translated message key; an already-added built-in is not a failure. */
function failureKey(cause: unknown): 'exists' | NonNullable<RowStatus['error']> {
  if (intervalBelowMinimum(cause)) return 'schedule.belowMinimum';
  const key = builtinEnableErrorKey(cause);
  return key === 'builtin.alreadyAdded' ? 'exists' : key;
}

const FIELD_LABEL = {
  vn_symbols: 'starter.fieldVnSymbols',
  job_keywords: 'starter.fieldJobKeywords',
  crypto_symbols: 'starter.fieldCrypto',
  github_repo: 'starter.fieldRepo',
  arxiv_category: 'starter.fieldArxiv',
  weather: 'starter.fieldWeather',
} as const;

/** Template picker value for "every starter pack" (the default: the list the wizard always showed). */
const ALL_MODE = 'all';
/** Template picker value for the free pick: every listed built-in, no pack entries. */
const CUSTOM_MODE = 'custom';

/** Badge message key per row state; rows without a status yet read as pending. */
const STATUS_KEY = {
  creating: 'starter.statusCreating',
  done: 'starter.statusDone',
  exists: 'starter.statusExists',
  failed: 'starter.statusFailed',
} as const;

/** Everything needed to create one starter item; `name` is already trimmed. */
interface CreateContext {
  csrfToken: string;
  builtinById: Map<string, BuiltinSource>;
  catalog: ConnectorCatalogEntry[];
  shared: SharedSettings;
  name: string;
  text: string;
}

/**
 * Creates one starter item and returns the id of the source it ends with (null when a built-in's enable answer carries none).
 * Built-ins use the idempotent enable route; the options are merged in this order, later keys winning: the shared settings
 * the row lists in `applicable_options` (graph and RAG only when the owner touched them, so the server's data-kind default
 * applies otherwise), the item's own options with its edited text, then the custom
 * name (only when the built-in accepts one). Scoped items go through `createScopedSource`: the shared configuration is the
 * base, a shared interval replaces the pack's default interval, and the item's own configuration wins over the rest.
 * Graph and RAG never reach scoped items. Throws whatever the API
 * throws; the caller classifies it.
 */
async function createStarterItem(
  item: PackItem,
  { csrfToken, builtinById, catalog, shared, name, text }: CreateContext,
): Promise<string | null> {
  if (item.kind === 'builtin') {
    const row = builtinById.get(item.provider);
    const options = builtinOptionsFor(item, text);
    const sendName = name && name !== row?.label && (row?.applicable_options?.includes('name') ?? true);
    const created = await enableBuiltinSource(item.provider, 'personal', csrfToken, undefined, {
      ...(row ? sharedBuiltinOptions(shared, row) : {}),
      ...options,
      ...(sendName ? { name } : {}),
    });
    // A built-in whose enable answer has no source id counts as done, but the gadget step gets no id for it.
    return created.source_id ?? null;
  }
  const entry = catalog.find((candidate) => candidate.provider_id === item.provider);
  const spec = scopedSpecFor(item, text, name, entry);
  // scopedSpecFor always sets the pack's default interval, so a shared interval (already clamped to the floor) must replace
  // it explicitly; the item's own configuration still wins over the other shared fields.
  const sharedConfig = sharedScopedConfig(shared, entry);
  const created = await createScopedSource(
    {
      ...spec,
      configuration: {
        ...sharedConfig,
        ...spec.configuration,
        schedule_interval_minutes: sharedConfig.schedule_interval_minutes ?? spec.configuration.schedule_interval_minutes,
      },
    },
    csrfToken,
  );
  return created.id;
}

/** One selectable starter row: checkbox, editable name, (when not yet added) the in-row value editor with validation, and a note when the provider floor raised the interval (`raisedTo`). */
function StarterItemRow({
  item,
  added,
  name,
  checked,
  text,
  defaultName,
  locationError,
  raisedTo,
  sharedPartial,
  onToggle,
  onName,
  onText,
  onUseLocation,
}: {
  item: PackItem;
  added: boolean;
  raisedTo: number | null;
  sharedPartial: boolean;
  name: string;
  checked: boolean;
  text: string;
  defaultName: string;
  locationError: boolean;
  onToggle: (next: boolean) => void;
  onName: (value: string) => void;
  onText: (value: string) => void;
  onUseLocation: () => void;
}) {
  const t = useTranslations('sources');
  const invalid = checked && !editTextValid(item, text);
  return (
    <div className="flex flex-col gap-2 rounded-md border border-border p-3">
      <div className="flex flex-wrap items-center gap-3">
        <Checkbox
          aria-label={t('starter.itemSelect', { name: defaultName })}
          checked={checked}
          disabled={added}
          onCheckedChange={(next) => onToggle(next === true)}
        />
        <Input
          aria-label={t('starter.nameLabel', { name: defaultName })}
          aria-invalid={checked && name.trim().length === 0}
          className="h-8 min-w-0 flex-1 basis-56"
          maxLength={200}
          disabled={added}
          value={name}
          onChange={(event) => onName(event.target.value)}
        />
        {added && <Badge variant="secondary">{t('starter.alreadyAdded')}</Badge>}
      </div>
      {raisedTo !== null && !added && (
        <small className="text-muted-foreground" role="note">
          {t('starter.intervalRaised', { minutes: raisedTo })}
        </small>
      )}
      {sharedPartial && !added && (
        <small className="text-muted-foreground" role="note">
          {t('starter.sharedPartial')}
        </small>
      )}
      {item.edit && !added && (
        <div className="field">
          <Label htmlFor={`starter-${item.id}-value`}>{t(FIELD_LABEL[item.edit])}</Label>
          <div className="flex flex-wrap items-center gap-2">
            <Input
              id={`starter-${item.id}-value`}
              className="min-w-0 flex-1 basis-56"
              aria-invalid={invalid}
              value={text}
              onChange={(event) => onText(event.target.value)}
            />
            {item.edit === 'weather' && (
              <Button type="button" variant="outline" size="sm" onClick={onUseLocation}>
                {t('starter.useMyLocation')}
              </Button>
            )}
          </div>
          {invalid && (
            <small className="text-destructive" role="alert">
              {t('starter.fieldInvalid')}
            </small>
          )}
          {item.edit === 'weather' && locationError && (
            <small className="text-destructive" role="alert">
              {t('starter.locationFailed')}
            </small>
          )}
        </div>
      )}
    </div>
  );
}

/** LinkedIn-via-Gmail guide card shown under the jobs pack; offers the generic connector wizard when available. */
function LinkedinGuide({ onAddConnector }: { onAddConnector?: () => void }) {
  const t = useTranslations('sources');
  return (
    <div className="flex flex-col gap-2 rounded-md border border-dashed border-border p-3" data-testid="starter-linkedin-guide">
      <strong>{t('starter.linkedinTitle')}</strong>
      <p className="m-0 text-sm text-muted-foreground">{t('starter.linkedinIntro')}</p>
      <ol className="m-0 pl-5 text-sm">
        <li>{t('starter.linkedinStep1')}</li>
        <li>{t('starter.linkedinStep2')}</li>
        <li>{t('starter.linkedinStep3')}</li>
      </ol>
      {onAddConnector && (
        <div>
          <Button type="button" variant="outline" size="sm" onClick={onAddConnector}>
            {t('starter.linkedinAddGmail')}
          </Button>
        </div>
      )}
    </div>
  );
}

/**
 * Step 2: running/summary line, one status row per frozen item and a retry button for failed rows.
 * `alreadyAdded` is the number of active sources the owner already had; it is shown instead of the
 * created/failed summary when nothing needed creating (every template row was already added).
 */
function StarterProgressStep({
  running,
  runItems,
  statuses,
  nameOf,
  onRetry,
  alreadyAdded,
}: {
  running: boolean;
  runItems: PackItem[];
  statuses: Record<string, RowStatus>;
  nameOf: (item: PackItem) => string;
  onRetry: (items: PackItem[]) => void;
  alreadyAdded: number;
}) {
  const t = useTranslations('sources');
  const failed = runItems.filter((item) => statuses[item.id]?.state === 'failed');
  const doneCount = runItems.filter((item) => statuses[item.id]?.state === 'done' || statuses[item.id]?.state === 'exists').length;
  // Nothing was run: the owner proceeded only with sources they already had, so "0 created" would mislead.
  const allPresent = runItems.length === 0 && alreadyAdded > 0;
  return (
    <section className="flex flex-col gap-3" aria-live="polite" aria-label={t('step.starterCreate')}>
      {running && <p role="status">{t('starter.running')}</p>}
      {!running && (
        <p role="status">
          {allPresent
            ? t('starter.summaryAllPresent', { count: alreadyAdded })
            : t('starter.summary', { done: doneCount, failed: failed.length })}
        </p>
      )}
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {runItems.map((item) => {
          const status = statuses[item.id];
          return (
            <li
              key={item.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border p-3"
              data-testid={`starter-row-${item.id}`}
            >
              <span className="font-medium">{nameOf(item)}</span>
              <span className="flex items-center gap-2 text-sm">
                {status?.state === 'failed' && status.error && (
                  <span className="text-destructive" role="alert">
                    {t(status.error)}
                  </span>
                )}
                <Badge variant={status?.state === 'failed' ? 'outline' : 'secondary'}>
                  {t(status ? STATUS_KEY[status.state] : 'starter.statusPending')}
                </Badge>
              </span>
            </li>
          );
        })}
      </ul>
      {!running && failed.length > 0 && (
        <div>
          <Button type="button" variant="outline" onClick={() => onRetry(failed)}>
            {t('starter.retryFailed')}
          </Button>
        </div>
      )}
    </section>
  );
}

/** Provider-floor interval when it exceeds the pack's preferred interval, else null (built-ins have no pack interval). */
function raisedInterval(item: PackItem, catalog: ConnectorCatalogEntry[] | undefined): number | null {
  if (item.kind !== 'scoped') return null;
  const entry = catalog?.find((candidate) => candidate.provider_id === item.provider);
  const effective = clampInterval(item.intervalMinutes, entry);
  return effective > item.intervalMinutes ? effective : null;
}

/** Owner edits to the choose step, keyed by item id: unchecked set, custom names and custom edit texts. */
function useStarterEdits() {
  const [unchecked, setUnchecked] = useState<Set<string>>(new Set());
  const [names, setNames] = useState<Record<string, string>>({});
  const [texts, setTexts] = useState<Record<string, string>>({});
  /** Checks or unchecks one item. */
  const toggle = (id: string, on: boolean) =>
    setUnchecked((current) => {
      const copy = new Set(current);
      if (on) copy.delete(id);
      else copy.add(id);
      return copy;
    });
  return {
    unchecked,
    names,
    texts,
    toggle,
    setName: (id: string, value: string) => setNames((c) => ({ ...c, [id]: value })),
    setText: (id: string, value: string) => setTexts((c) => ({ ...c, [id]: value })),
  };
}

type QueryStatus = { isPending: boolean; isError: boolean; refetch: () => unknown };

type StarterChooseStepProps = {
  builtins: QueryStatus;
  existing: QueryStatus;
  loaded: boolean;
  packs: ChoosePack[];
  template: TemplateControl;
  shared: SharedControl;
  ready: boolean;
  pickedCount: number;
  catalog: ConnectorCatalogEntry[] | undefined;
  edits: ReturnType<typeof useStarterEdits>;
  locationError: boolean;
  isAdded: (item: PackItem) => boolean;
  nameOf: (item: PackItem) => string;
  textOf: (item: PackItem) => string;
  defaultName: (item: PackItem) => string;
  onUseLocation: (item: PackItem) => void;
  onAddConnector?: () => void;
};

/** Choose-step template options: a pack id or the two pseudo modes, with the message key of the label. */
type ChooseLabelKey = StarterPack['labelKey'] | 'starter.freePickGroup' | 'starter.templateAll' | 'starter.templateCustom';
/** A group shown in the choose step: a template's pack, or the free-pick group of every built-in. */
type ChoosePack = { id: string; labelKey: ChooseLabelKey; items: PackItem[]; guide?: 'linkedin' };
/** Template picker wiring: current mode, the options offered and the change handler. */
type TemplateControl = { value: string; options: { id: string; labelKey: ChooseLabelKey }[]; onChange: (id: string) => void };
/** Shared-settings wiring for the choose step. */
type SharedControl = { value: SharedSettings; onChange: (next: SharedSettings) => void };

/**
 * Template picker of the choose step: "All starter packs" (the default), one entry per visible template, and "Custom" for a
 * free pick of every listed built-in. Pure presentation; the wizard owns the mode.
 *
 * @param value Selected mode id.
 * @param options Options in display order.
 * @param onChange Called with the newly selected mode id.
 */
function StarterTemplatePicker({
  value,
  options,
  onChange,
}: {
  value: string;
  options: TemplateControl['options'];
  onChange: (id: string) => void;
}) {
  const t = useTranslations('sources');
  return (
    <div className="field">
      <Label htmlFor="starter-template">{t('starter.templateLabel')}</Label>
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger id="starter-template" className="w-full">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {options.map((option) => (
            <SelectItem key={option.id} value={option.id}>
              {t(option.labelKey)}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

/**
 * Choose step: load/error state of the two source queries, then every pack with its rows. Rows the owner already has are
 * shown as added; a "nothing to add" note appears when everything loaded is already present. Pure presentation over the
 * wizard's state; the retry button refetches both queries.
 */
function StarterChooseStep({
  builtins,
  existing,
  loaded,
  packs,
  template,
  shared,
  ready,
  pickedCount,
  catalog,
  edits,
  locationError,
  isAdded,
  nameOf,
  textOf,
  defaultName,
  onUseLocation,
  onAddConnector,
}: StarterChooseStepProps) {
  const t = useTranslations('sources');
  return (
    <section className="flex flex-col gap-4" aria-label={t('step.starterChoose')}>
      <p className="m-0 text-muted-foreground">{t('starter.intro')}</p>
      <p className="m-0 text-sm text-muted-foreground" role="note">
        {t('starter.termsNote')}
      </p>
      <StarterTemplatePicker value={template.value} options={template.options} onChange={template.onChange} />
      <SharedSettingsFields key={template.value} value={shared.value} onChange={shared.onChange} />
      {(builtins.isPending || existing.isPending) && <p className="text-muted-foreground">{t('loading')}</p>}
      {(builtins.isError || existing.isError) && (
        <p className="text-destructive" role="alert">
          {t('starter.loadFailed')}{' '}
          <Button
            variant="outline"
            onClick={() => {
              void builtins.refetch();
              void existing.refetch();
            }}
          >
            {t('retry.label')}
          </Button>
        </p>
      )}
      {loaded &&
        packs.map((pack) => (
          <div key={pack.id} className="flex flex-col gap-2" role="group" aria-label={t(pack.labelKey)}>
            <h3 className="m-0 text-sm font-semibold text-muted-foreground">{t(pack.labelKey)}</h3>
            {pack.items.map((item) => {
              const added = isAdded(item);
              const raised = raisedInterval(item, catalog);
              return (
                <StarterItemRow
                  key={item.id}
                  item={item}
                  added={added}
                  name={nameOf(item)}
                  checked={!added && !edits.unchecked.has(item.id)}
                  text={textOf(item)}
                  defaultName={defaultName(item)}
                  locationError={locationError}
                  raisedTo={raised}
                  sharedPartial={item.kind === 'scoped' && hasSharedSettings(shared.value)}
                  onToggle={(on) => edits.toggle(item.id, on)}
                  onName={(value) => edits.setName(item.id, value)}
                  onText={(value) => edits.setText(item.id, value)}
                  onUseLocation={() => onUseLocation(item)}
                />
              );
            })}
            {pack.guide === 'linkedin' && <LinkedinGuide onAddConnector={onAddConnector} />}
          </div>
        ))}
      {loaded && !ready && pickedCount === 0 && (
        <p className="m-0 text-sm text-muted-foreground" role="status">
          {t('starter.nothing')}
        </p>
      )}
    </section>
  );
}

/**
 * Template choice of the choose step: the picker mode, the shared settings it prefills, the packs it shows and the picker
 * options. Mode `all` (the default) shows every visible pack, a pack id shows that pack, and `custom` shows a free pick of
 * every listed built-in. Switching mode replaces the shared settings with the pack's own defaults, or empty settings for the
 * other modes.
 *
 * @param packs Visible packs (packs whose built-ins the server does not list are already removed).
 * @param builtinById Listed built-ins keyed by provider, used for the free pick.
 * @returns Mode and shared settings with the setter, the packs to show, the picker options and the mode change handler.
 */
function useTemplateChoice(packs: ChoosePack[], builtinById: Map<string, BuiltinSource>) {
  const [mode, setMode] = useState<string>(ALL_MODE);
  const [shared, setShared] = useState<SharedSettings>({});
  const shownPacks: ChoosePack[] =
    mode === CUSTOM_MODE
      ? [{ id: CUSTOM_MODE, labelKey: 'starter.freePickGroup', items: freePickItems(Array.from(builtinById.values())) }]
      : packs.filter((pack) => mode === ALL_MODE || pack.id === mode);
  const templateOptions: TemplateControl['options'] = [
    { id: ALL_MODE, labelKey: 'starter.templateAll' },
    ...packs.map((pack) => ({ id: pack.id, labelKey: pack.labelKey })),
    { id: CUSTOM_MODE, labelKey: 'starter.templateCustom' },
  ];
  /** Switches the template; a pack starts from its own shared defaults, the other modes from empty settings. */
  const chooseMode = (next: string) => {
    setMode(next);
    setShared(STARTER_PACKS.find((pack) => pack.id === next)?.shared ?? {});
  };
  return { mode, shared, setShared, shownPacks, templateOptions, chooseMode };
}

/**
 * Creation run of the choose step: the rows frozen when creation starts, per-row statuses, the running flag, and the source
 * ids for the gadget step. `begin` freezes the rows and seeds the ids with active sources the owner already has; each run
 * then adds the ids of the rows it created. `retry` reruns failed rows without touching the frozen list or the ids already
 * collected. Ids are reported through `onSourceIdsChange` after every change. Rows run sequentially (see `runStarterItems`).
 *
 * @param deps Creation inputs (credentials, catalog, row names and texts, shared settings) and the callback run after each run.
 * @param onSourceIdsChange Receives the collected source ids whenever they change.
 * @returns Statuses, frozen rows, the running flag, the collected source ids, and the `begin` and `retry` actions.
 */
function useStarterRun(
  deps: Pick<RunDeps, 'csrfToken' | 'builtinById' | 'catalog' | 'sharedFor' | 'nameOf' | 'textOf'> & { onChanged: () => void },
  onSourceIdsChange?: (ids: string[]) => void,
) {
  const queryClient = useQueryClient();
  const { csrfToken, builtinById, catalog, sharedFor, nameOf, textOf, onChanged } = deps;
  const [statuses, setStatuses] = useState<Record<string, RowStatus>>({});
  // Items frozen when creation starts: the refetched caches mark created items as added, which would otherwise drop their rows.
  const [runItems, setRunItems] = useState<PackItem[]>([]);
  const [running, setRunning] = useState(false);
  // Source ids for the gadget step: active sources already present plus the rows this run created.
  const [sourceIds, setSourceIds] = useState<string[]>([]);
  useEffect(() => {
    onSourceIdsChange?.(sourceIds);
  }, [sourceIds, onSourceIdsChange]);

  /** Creates the given items one after another and refreshes the source caches when done. */
  const run = (targets: PackItem[]) =>
    runStarterItems(targets, {
      csrfToken,
      builtinById,
      catalog,
      sharedFor,
      nameOf,
      textOf,
      setStatuses,
      setRunning,
      onFinished: (createdIds) => {
        setSourceIds((current) => mergeIds(current, createdIds));
        void queryClient.invalidateQueries({ queryKey: connectorKeys.builtins });
        void queryClient.invalidateQueries({ queryKey: sourceKeys.all });
        onChanged();
      },
    });

  /**
   * Starts creation of the choose step's rows: freezes them, seeds the ids with the active sources already present, then runs.
   *
   * @param targets Rows to create, in order.
   * @param activeIds Source ids the owner already has that the gadget step should include.
   */
  const begin = (targets: PackItem[], activeIds: string[]) => {
    setRunItems(targets);
    setSourceIds(activeIds);
    void run(targets);
  };
  /**
   * Reruns failed rows from the progress step. The frozen list and the collected ids stay as they are; ids of rows that
   * now succeed are added.
   *
   * @param targets Failed rows to create again.
   */
  const retry = (targets: PackItem[]) => void run(targets);
  return { statuses, runItems, running, sourceIds, begin, retry };
}

/**
 * The three queries behind the wizard: server built-ins, the owner's existing sources, and the connector catalog (cached
 * 5 min, used for interval floors). Existing sources use the flat all-pages `sourceKeys.listAll` query: the Sources page
 * caches `sourceKeys.list` as infinite pages (`{ pages }`), so reading that key here would see no `items` and treat every
 * scoped row as new. `listAll` is nested under `list`, so list invalidation still refreshes it.
 */
function useStarterSources() {
  const builtins = useQuery({ queryKey: connectorKeys.builtins, queryFn: ({ signal }) => listBuiltinSources(signal) });
  const existing = useQuery({ queryKey: sourceKeys.listAll, queryFn: () => listAllSources() });
  const catalog = useQuery({
    queryKey: connectorKeys.catalog,
    queryFn: ({ signal }) => getConnectorCatalog(signal),
    staleTime: 5 * 60_000,
  });
  return { builtins, existing, catalog };
}

/** Identifying configuration of an existing scoped source, keyed by source id (see `IDENTITY_KEYS`). */
type SourceConfigs = Map<string, Record<string, unknown>>;

/**
 * Loads the configuration of each non-archived source whose provider is one of `providers`, one request per source, so a
 * renamed copy of a scoped row can still be recognised. Never blocks: sources whose request is pending or failed are simply
 * absent from the result and the matcher falls back to the name.
 *
 * @param sources The owner's sources (empty until loaded).
 * A query that is still pending blocks Next (`pending` is true) because until it settles a renamed copy would look not-added.
 * A failed query counts as settled, so it cannot hold Next disabled.
 *
 * @param sources The owner's sources (empty until loaded).
 * @param providers Providers of the scoped rows currently shown.
 * @returns Loaded configurations keyed by source id, and whether any configuration request is still pending.
 */
function useScopedConfigs(sources: Source[], providers: Set<string>): { configs: SourceConfigs; pending: boolean } {
  const candidates = sources.filter((source) => source.status !== 'archived' && source.provider != null && providers.has(source.provider));
  const results = useQueries({
    queries: candidates.map((source) => ({
      queryKey: connectorKeys.configuration(source.id),
      queryFn: ({ signal }: { signal: AbortSignal }) => getConnectorConfiguration(source.id, signal),
      staleTime: 60_000,
    })),
  });
  const configs: SourceConfigs = new Map();
  results.forEach((result, i) => {
    const config = result.data?.configuration;
    if (config) configs.set(candidates[i].id, config as Record<string, unknown>);
  });
  return { configs, pending: results.some((result) => result.isPending) };
}

/** Providers of the scoped rows among `items`. */
function scopedProviders(items: PackItem[]): Set<string> {
  return new Set(items.flatMap((item) => (item.kind === 'scoped' ? [item.provider] : [])));
}

type RunDeps = {
  csrfToken: string;
  builtinById: Map<string, BuiltinSource>;
  catalog: ConnectorCatalogEntry[];
  /** Shared settings one row is created with (see `sharedForRow`). */
  sharedFor: (item: PackItem) => SharedSettings;
  nameOf: (item: PackItem) => string;
  textOf: (item: PackItem) => string;
  setStatuses: Dispatch<SetStateAction<Record<string, RowStatus>>>;
  setRunning: (running: boolean) => void;
  onFinished: (createdIds: string[]) => void;
};

/**
 * Creates the given items sequentially, recording each outcome in `setStatuses`; one failure never stops the rest and a
 * 409-style "exists" counts as present. `setRunning` brackets the whole run and `onFinished` always fires afterwards,
 * receiving the ids of the rows that ended `done`.
 */
async function runStarterItems(targets: PackItem[], deps: RunDeps) {
  const { csrfToken, builtinById, catalog, sharedFor, nameOf, textOf, setStatuses, setRunning, onFinished } = deps;
  const createdIds: string[] = [];
  setRunning(true);
  try {
    for (const item of targets) {
      setStatuses((current) => ({ ...current, [item.id]: { state: 'creating' } }));
      try {
        const id = await createStarterItem(item, {
          csrfToken,
          builtinById,
          catalog,
          shared: sharedFor(item),
          name: nameOf(item).trim(),
          text: textOf(item),
        });
        if (id) createdIds.push(id);
        setStatuses((current) => ({ ...current, [item.id]: { state: 'done' } }));
      } catch (cause) {
        const key = failureKey(cause);
        setStatuses((current) => ({ ...current, [item.id]: key === 'exists' ? { state: 'exists' } : { state: 'failed', error: key } }));
      }
    }
  } finally {
    setRunning(false);
    onFinished(createdIds);
  }
}

/** Fills a weather row with the device position (replaces the Ho Chi Minh City default); flags `setLocationError` when geolocation is missing or denied. */
function fillDeviceLocation(item: PackItem, setText: (id: string, value: string) => void, setLocationError: (failed: boolean) => void) {
  setLocationError(false);
  if (!navigator.geolocation) {
    setLocationError(true);
    return;
  }
  navigator.geolocation.getCurrentPosition(
    (position) => setText(item.id, `${position.coords.latitude.toFixed(4)}, ${position.coords.longitude.toFixed(4)}`),
    () => setLocationError(true),
  );
}

/** Configuration keys that say which thing a scoped source watches; everything else (interval, limits, defaults) is a tunable. */
const IDENTITY_KEYS = [
  'github_owner',
  'github_repository',
  'arxiv_category',
  'weather_latitude',
  'weather_longitude',
  'news_query',
  'news_site',
  'news_locale',
] as const;

/** Coordinates a server may round or return as strings differ by far less than this (about 11 m of latitude). */
const COORDINATE_TOLERANCE = 1e-4;

/** A number, or a non-blank string that parses to one, as a finite number; otherwise null. */
function finiteNumber(value: unknown): number | null {
  const parsed = typeof value === 'number' ? value : typeof value === 'string' && value.trim() !== '' ? Number(value) : NaN;
  return Number.isFinite(parsed) ? parsed : null;
}

/**
 * Compares two identity values. Numeric pairs (including numeric strings, as stored after a server round-trip) match within
 * `COORDINATE_TOLERANCE`; other strings compare exactly for `news_query` after trimming and case-insensitively otherwise; the
 * rest compare strictly.
 *
 * @param key Configuration key being compared; decides the string rule.
 * @param a Value of the row's default configuration.
 * @param b Value stored on the owner's source.
 * @returns True when the two values identify the same thing.
 */
function identityEqual(key: string, a: unknown, b: unknown): boolean {
  const numericA = finiteNumber(a);
  const numericB = finiteNumber(b);
  if (numericA !== null && numericB !== null) return Math.abs(numericA - numericB) < COORDINATE_TOLERANCE;
  if (typeof a !== 'string' || typeof b !== 'string') return a === b;
  return key === 'news_query' ? a.trim() === b.trim() : a.trim().toLowerCase() === b.trim().toLowerCase();
}

/** True when the owner already has this item (a built-in with a source, or a non-archived source that is the scoped row), so it is shown as added and not preselected. */
function isItemAdded(
  item: PackItem,
  builtinById: Map<string, BuiltinSource>,
  sources: Source[],
  defaultName: string,
  configs: SourceConfigs,
): boolean {
  if (item.kind === 'builtin') return builtinById.get(item.provider)?.source_id != null;
  return sources.some((source) => source.status !== 'archived' && scopedSourceMatches(item, source, defaultName, configs));
}

/**
 * Whether a source is the owner's copy of a scoped item. When the source's loaded configuration sets any of the row's
 * identifying keys, those keys decide (so a renamed copy matches and a same-named source watching something else does not).
 * Otherwise (configuration not loaded, failed, or without identifying keys) it falls back to same provider and, compared
 * case-insensitively, the default name. TVMaze was a name-matched built-in before it became a scoped item, so for it any
 * source of the provider counts.
 *
 * @param item Scoped row being checked.
 * @param source One of the owner's sources.
 * @param defaultName Default display name of the row.
 * @param configs Loaded configurations keyed by source id.
 * @returns True when the source stands for the row.
 */
function scopedSourceMatches(item: PackItem, source: Source, defaultName: string, configs: SourceConfigs): boolean {
  if (item.kind !== 'scoped' || source.provider !== item.provider) return false;
  if (item.provider === 'tvmaze_schedule') return true;
  const wanted = scopedSpecFor(item, defaultEditText(item), defaultName, undefined).configuration as Record<string, unknown>;
  const have = configs.get(source.id);
  const keys = IDENTITY_KEYS.filter((key) => wanted[key] !== undefined && have?.[key] !== undefined);
  if (have && keys.length > 0) return keys.every((key) => identityEqual(key, wanted[key], have[key]));
  return source.name.trim().toLowerCase() === defaultName.trim().toLowerCase();
}

/**
 * Ids of the shown rows the owner already has in an active state, for the gadget step. A built-in counts when its source is
 * enabled, so a paused one is left out and the gadget step does not pull it in. A scoped row counts through its active
 * matching source.
 *
 * @param items Rows shown in the choose step.
 * @param builtinById Built-in rows keyed by provider.
 * @param sources The owner's sources.
 * @param defaultNameOf Default display name per row, used to match scoped sources.
 * @param configs Loaded configurations keyed by source id.
 * @returns Source ids in row order, without duplicates.
 */
function activeSourceIds(
  items: PackItem[],
  builtinById: Map<string, BuiltinSource>,
  sources: Source[],
  defaultNameOf: (item: PackItem) => string,
  configs: SourceConfigs,
): string[] {
  const ids: string[] = [];
  for (const item of items) {
    if (item.kind === 'builtin') {
      const row = builtinById.get(item.provider);
      if (row?.source_id && row.enabled) ids.push(row.source_id);
      continue;
    }
    const match = sources.find((source) => source.status === 'active' && scopedSourceMatches(item, source, defaultNameOf(item), configs));
    if (match) ids.push(match.id);
  }
  return mergeIds(ids, []);
}

/**
 * Union of two id lists in first-seen order.
 *
 * @param current Ids already held.
 * @param more Ids to add.
 * @returns A new list with no duplicates.
 */
function mergeIds(current: string[], more: string[]): string[] {
  return [...new Set([...current, ...more])];
}

/**
 * Shared settings one row is created with. In all-packs mode each row starts from its own pack's template defaults and the
 * owner's shared fields are laid over them; an owner field left unset (undefined) keeps the pack default. The other modes
 * use the shared block as the template choice left it.
 *
 * @param mode Template picker value (`ALL_MODE`, `CUSTOM_MODE` or a pack id).
 * @param shared Shared settings the owner sees in the form.
 * @param item Row being created.
 * @returns Settings to pass to `createStarterItem` for this row.
 */
function sharedForRow(mode: string, shared: SharedSettings, item: PackItem): SharedSettings {
  if (mode !== ALL_MODE) return shared;
  const packDefaults = STARTER_PACKS.find((pack) => pack.items.some((candidate) => candidate.id === item.id))?.shared ?? {};
  const ownerSet = Object.fromEntries(Object.entries(shared).filter(([, value]) => value !== undefined));
  return { ...packDefaults, ...ownerSet } as SharedSettings;
}

/**
 * Step rail of the starter wizard: choose and create always, the gadget step only when the run left sources to build from.
 *
 * @param t Sources-namespace translator used for the step titles.
 * @param ready Whether the choose step has a valid selection.
 * @param showGadgets Whether the gadget step is offered after the progress step.
 * @returns Step definitions in display order.
 */
function starterSteps(t: ReturnType<typeof useTranslations<'sources'>>, ready: boolean, showGadgets: boolean) {
  return [
    { id: 'choose', title: t('step.starterChoose'), valid: ready },
    { id: 'create', title: t('step.starterCreate'), valid: true },
    ...(showGadgets ? [{ id: 'gadgets', title: t('step.starterGadgets'), valid: true }] : []),
  ];
}

/** Starter packs with built-ins the server does not list removed; packs left with no items survive only when they carry a guide card. */
function visiblePacks(builtinById: Map<string, BuiltinSource>) {
  return STARTER_PACKS.map((pack) => ({
    ...pack,
    items: pack.items.filter((item) => item.kind === 'scoped' || builtinById.has(item.provider)),
  })).filter((pack) => pack.items.length > 0 || pack.guide);
}

/** Props of {@link StarterPackWizard}. */
export interface StarterPackWizardProps {
  /** Closes the dialog. */
  onClose: () => void;
  /** Called after each source-changing step so the caller can refresh its source queries. */
  onChanged: () => void;
  /** Opens the generic connector wizard from the LinkedIn-via-Gmail guide card. */
  onAddConnector?: () => void;
  /** Receives the collected source ids whenever they change. */
  onSourceIdsChange?: (ids: string[]) => void;
  /** Dashboard the gadget step may append to; without it the gadget step only creates a new one. */
  targetDashboard?: { id: string; revision: number };
  /** Receives the id of the dashboard the gadgets were applied to. */
  onDashboardApplied?: (dashboardId: string) => void;
}

/**
 * Gadget step of the wizard. Once the gadgets are applied it refreshes the wizard's source queries through `onChanged`
 * and then reports the dashboard id, so the caller can open that dashboard.
 *
 * @param props.sourceIds Source ids the gadgets are built from.
 * @param props.targetDashboard Active dashboard the gadgets may be appended to.
 * @param props.onChanged Refreshes the wizard's source queries after an apply.
 * @param props.onDashboardApplied Receives the dashboard id the gadgets were applied to.
 */
function WizardGadgetStep({
  sourceIds,
  targetDashboard,
  onChanged,
  onDashboardApplied,
}: {
  sourceIds: string[];
  targetDashboard?: { id: string; revision: number };
  onChanged: () => void;
  onDashboardApplied?: (dashboardId: string) => void;
}) {
  return (
    <BulkGadgetStep
      sourceIds={sourceIds}
      targetDashboard={targetDashboard}
      onApplied={(dashboardId) => {
        onChanged();
        onDashboardApplied?.(dashboardId);
      }}
    />
  );
}

/**
 * Starter-pack dialog: choose ready-made sources grouped by pack, create them one at a time, then (when the run left at
 * least one source) optionally turn them into gadgets with {@link BulkGadgetStep}.
 * Everything is preselected except sources the owner already has (built-ins with a source, scoped sources matched by
 * provider and default name). Built-ins the server does not list are hidden. Creation is sequential and continues after a
 * failure; failed rows can be retried without touching rows that succeeded. Built-ins use the idempotent enable route
 * (409 already-added counts as present); scoped sources go through `createScopedSource`, which archives a half-made source.
 * Terms are accepted as personal use for all rows with the single note shown above the list. A template picker (all packs,
 * one template, or a custom free pick of every built-in) chooses the rows and prefills the shared settings block.
 * `onSourceIdsChange` receives the ids of the sources the run created plus the active sources already present in the shown
 * rows; the gadget step consumes them.
 * `onAddConnector` opens the generic connector wizard for the LinkedIn-via-Gmail guide card.
 * `targetDashboard` is the dashboard the gadget step may append to; without it the gadget step only creates a new one.
 * `onDashboardApplied` receives the id of the dashboard the gadgets were applied to, so the page can open it.
 */
export function StarterPackWizard({
  onClose,
  onChanged,
  onAddConnector,
  onSourceIdsChange,
  targetDashboard,
  onDashboardApplied,
}: StarterPackWizardProps) {
  const t = useTranslations('sources');
  const { csrfToken } = useWorkspaceSession();
  const { builtins, existing, catalog } = useStarterSources();
  const [index, setIndex] = useState(0);
  const edits = useStarterEdits();
  const [locationError, setLocationError] = useState(false);
  const builtinById = new Map((builtins.data ?? []).map((row) => [row.id, row]));
  /** Default display name: the server label for built-ins, a message for scoped items. */
  const defaultName = (item: PackItem) =>
    item.kind === 'builtin' ? (builtinById.get(item.provider)?.label ?? item.provider) : t(item.nameKey);
  const nameOf = (item: PackItem) => edits.names[item.id] ?? defaultName(item);
  const textOf = (item: PackItem) => edits.texts[item.id] ?? defaultEditText(item);
  const loaded = builtins.isSuccess && existing.isSuccess;
  const packs = visiblePacks(builtinById);
  const { mode, shared, setShared, shownPacks, templateOptions, chooseMode } = useTemplateChoice(packs, builtinById);
  const shownItems = shownPacks.flatMap((pack) => pack.items);
  const sources = existing.data?.items ?? [];
  const { configs, pending: configsPending } = useScopedConfigs(sources, scopedProviders(shownItems));
  const isAdded = (item: PackItem) => isItemAdded(item, builtinById, sources, defaultName(item), configs);
  const sharedFor = (item: PackItem) => sharedForRow(mode, shared, item);
  const { statuses, runItems, running, sourceIds, begin, retry } = useStarterRun(
    { csrfToken, builtinById, catalog: catalog.data ?? [], sharedFor, nameOf, textOf, onChanged },
    onSourceIdsChange,
  );
  const picked = shownPacks.flatMap((pack) => pack.items).filter((item) => !isAdded(item) && !edits.unchecked.has(item.id));
  const activeIds = activeSourceIds(shownItems, builtinById, sources, defaultName, configs);
  // Next is allowed with nothing new picked when active existing rows can still feed the gadget step.
  const ready =
    loaded &&
    !configsPending &&
    (picked.length > 0 || activeIds.length > 0) &&
    picked.every((item) => nameOf(item).trim().length > 0 && editTextValid(item, textOf(item)));

  /** Starts creation when leaving the choose step; the progress step shows the outcome. */
  async function onNext(): Promise<boolean> {
    if (index !== 0) return true;
    begin(picked, activeIds);
    return true;
  }

  // The gadget step (index 2) is offered only once a run has finished with at least one source to build gadgets from.
  const steps = starterSteps(t, ready, !running && sourceIds.length > 0);

  return (
    <WizardShell
      title={t('starter.title')}
      mode="add"
      steps={steps}
      stepIndex={index}
      onStepChange={setIndex}
      busy={running}
      onNext={onNext}
      onRequestClose={onClose}
      final={{ label: t('done'), disabled: running, onClick: onClose }}
    >
      {index === 0 && (
        <StarterChooseStep
          builtins={builtins}
          existing={existing}
          loaded={loaded}
          packs={shownPacks}
          template={{ value: mode, options: templateOptions, onChange: chooseMode }}
          shared={{ value: shared, onChange: setShared }}
          ready={ready}
          pickedCount={picked.length}
          catalog={catalog.data}
          edits={edits}
          locationError={locationError}
          isAdded={isAdded}
          nameOf={nameOf}
          textOf={textOf}
          defaultName={defaultName}
          onUseLocation={(item) => fillDeviceLocation(item, edits.setText, setLocationError)}
          onAddConnector={onAddConnector}
        />
      )}
      {index === 1 && (
        <StarterProgressStep
          running={running}
          runItems={runItems}
          statuses={statuses}
          nameOf={nameOf}
          onRetry={retry}
          alreadyAdded={sourceIds.length}
        />
      )}
      {index === 2 && steps.length > 2 && (
        <WizardGadgetStep
          sourceIds={sourceIds}
          targetDashboard={targetDashboard}
          onChanged={onChanged}
          onDashboardApplied={onDashboardApplied}
        />
      )}
    </WizardShell>
  );
}
