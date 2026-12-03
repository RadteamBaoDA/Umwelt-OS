'use client';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertCircle, Check, Minus, X } from 'lucide-react';
import { useEffect, useRef, useState, type MutableRefObject } from 'react';
import dynamic from 'next/dynamic';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { ApiError, apiRequest, csrfHeaders } from '@/core/api';
import { apiFailureKey } from '@/core/api-failure-key';
import { useWorkspaceSession } from '@/core/app-shell/workspace-shell';
import { AgentSettingsWorkspace } from '@/modules/agents';
import { CheckboxField, SettingsActions, SettingsPageHeader, SettingsSection } from './settings-layout';
import {
  EmbeddingDimensionPicker,
  embeddingSpaceChanged,
  ReindexConfirmDialog,
  requestSearchReindex,
  type EmbeddingSizes,
} from './embedding-dimensions';
import type { BrowseOpenRouter, OpenRouterBrowseResult } from './openrouter-model-browser';
import {
  carryMaxTokens,
  mappingFor,
  ModelDefaults,
  ModelsPanel,
  pruneDefaults,
  type DefaultSlot,
  type Defaults,
  type Mapping,
  type ReasoningEffort,
} from './models-section';
import {
  modelTestKey,
  parseDraftSnapshot,
  ProviderEditor,
  testRoleByType,
  type ModelTestState,
  type ProviderModel,
  type ProviderRead,
  type ProviderSecret,
} from './provider-editor';

// Automation rules render inside a collapsed section; loading them lazily keeps the automations module (and the
// Scheduled tasks editors it exports) out of every route that reaches this file through module indexes.
const AutomationSettings = dynamic(() => import('@/modules/automations').then((m) => m.AutomationSettings));

type Privacy = {
  allow_remote_reasoning: boolean;
  allow_remote_embeddings: boolean;
  allow_remote_web_search: boolean;
  allow_widget_remote_media: boolean;
  reasoning_destinations: string[];
  embedding_destinations: string[];
  web_search_destinations: string[];
};
/** Literal catalog key per capability kind (no runtime key building); unknown kinds render raw. */
const CAPABILITY_KEYS = {
  chat: 'capability.chat',
  streaming: 'capability.streaming',
  embeddings: 'capability.embeddings',
  structured: 'capability.structured',
  tools: 'capability.tools',
  reranking: 'capability.reranking',
} as const;

type Capability = {
  role: string;
  capability: string;
  result: string;
  expires_at: string;
  dimensions?: number;
  requested_dimensions?: number;
  /** Probe-only: the model's native vector size. */
  native_dimensions?: number;
  /** Probe-only: sizes the provider honoured in verification (a single entry means a fixed size). */
  dimension_options?: number[];
  detail?: string;
};
type AISettings = {
  configuration_revision: number;
  providers: ProviderRead[];
  web_search_provider: 'none' | 'tavily' | 'brave' | 'searxng' | 'omniroute';
  web_search_endpoint: string | null;
  web_search_credential_configured: boolean;
  defaults: Defaults;
  capabilities: Capability[];
  privacy: Privacy;
  request_timeout_seconds: number;
};

/**
 * Draft-only default auto-fill: the first Chat model newly present in `next` fills an empty chat and brief
 * default, and a vision-flagged one also fills an empty vision default. Never touches embedding/reranker
 * (embedding needs a dimensions probe), background (it falls back on its own) or defaults already set.
 */
export function autoFillDefaults(prev: ProviderRead[], next: ProviderRead[], current: Defaults): Defaults {
  const out = { ...current };
  for (const provider of next) {
    const before = new Set((prev.find((item) => item.id === provider.id)?.models ?? []).map((model) => model.id));
    for (const model of (provider.models ?? []).filter((item) => item.type === 'llm' && !before.has(item.id))) {
      const mapping = mappingFor(provider, model.id);
      for (const role of model.vision ? (['chat', 'brief', 'vision'] as const) : (['chat', 'brief'] as const)) {
        if (!out[role]?.model) out[role] = mapping;
      }
    }
  }
  return out;
}
/**
 * Chooses the key sent with an OpenRouter browse call. A typed key may have been entered for another kind's host, so it
 * is sent only when the draft kind is `openrouter` and the saved row (if any) is too; otherwise `''` makes the server
 * fall back to the stored key, which it only reuses for a saved openrouter provider.
 */
export function browseApiKey(typedKey: string | undefined, draftKind: string, savedKind: string | undefined): string {
  return typedKey && draftKind === 'openrouter' && (savedKind === undefined || savedKind === 'openrouter') ? typedKey : '';
}

/** Roles that call an LLM and can therefore carry an output-token limit. */
const llmRoles: readonly DefaultSlot[] = ['chat', 'brief', 'background', 'vision'];
const draftStorageKey = 'bbd:settings:ai:draft:v2';
const defaultPrivacy: Privacy = {
  allow_remote_reasoning: false,
  allow_remote_embeddings: false,
  allow_remote_web_search: false,
  allow_widget_remote_media: false,
  reasoning_destinations: [],
  embedding_destinations: [],
  web_search_destinations: [],
};

/**
 * Classifies the embedding default for the Save gate: idle when no model is chosen or its dimensions are known,
 * checking while the dimensions probe runs, error when the probe finished without supplying them.
 */
function embeddingProbeStatus(mapping: Mapping | null | undefined, probePending: boolean): 'idle' | 'checking' | 'error' {
  if (!mapping?.model || mapping.dimensions != null) return 'idle';
  return probePending ? 'checking' : 'error';
}

/** Returns a copy of `record` without `key` (never mutates the state object React holds). */
function withoutKey<T>(record: Record<string, T>, key: string): Record<string, T> {
  const next = { ...record };
  delete next[key];
  return next;
}

/** Loads AI, provider, privacy and specialist settings while guarding unsaved gateway drafts. */
/**
 * Settings page for providers, models, defaults, embeddings, budgets and privacy. Saving a change to the embedding
 * vector space first asks the owner to confirm a re-index; confirming saves and then queues the re-index.
 */
export function AISettingsWorkspace() {
  const s0 = useAiSettingsState();
  const { t, query, saved, dirty, save, csrfToken } = s0;
  const [reindexOpen, setReindexOpen] = useState(false);
  const s1 = useAiDraftPersistence(s0);

  const s2 = useAiModelActions(s1);

  if (query.isPending) return <section className="rounded-lg border bg-card p-6 skeleton" aria-label={t('loading')} />;
  if (query.isError || !saved)
    return (
      <section className="rounded-lg border bg-card p-6">
        <h1>{t('unavailable')}</h1>
        <p className="error">{describeError(query.error, t, 'loadFailed')}</p>
        <Button variant="outline" onClick={() => query.refetch()}>
          {t('retry')}
        </Button>
      </section>
    );
  const s3 = buildAiSettingsView(s2, saved);
  const { advancedClass, summaryClass } = s3;
  const vm: AISettingsWorkspaceVm = s3;
  return (
    <div className="flex flex-col gap-5">
      <SettingsPageHeader
        eyebrow={t('eyebrow')}
        title={t('title')}
        description={t('description')}
        status={
          <p className="m-0 text-sm text-muted-foreground" role="status">
            {save.isPending ? t('saving') : dirty ? t('unsaved') : save.isSuccess ? t('saved') : ''}
          </p>
        }
      />
      <form
        className="flex flex-col gap-5"
        onSubmit={(event) => {
          event.preventDefault();
          // A changed vector space makes stored vectors incompatible, so the owner confirms before the re-index.
          if (embeddingSpaceChanged(query.data?.defaults?.embedding, saved.defaults?.embedding)) setReindexOpen(true);
          else save.mutate(saved);
        }}
      >
        <ProvidersAndModelsSections vm={vm} />
        <EmbeddingsDetails vm={vm} />
        <BudgetsDetails vm={vm} />
        <PrivacyDetails vm={vm} />
        <AiSettingsFooter vm={vm} />
      </form>
      <ReindexConfirmDialog
        open={reindexOpen}
        onOpenChange={setReindexOpen}
        model={saved.defaults?.embedding?.model ?? ''}
        dimensions={saved.defaults?.embedding?.dimensions ?? null}
        onConfirm={() => {
          setReindexOpen(false);
          save.mutate(saved, {
            // A failed request is not shown: the scheduled reconciler queues the same re-index on its next pass.
            onSuccess: () => requestSearchReindex(csrfToken).catch(() => undefined),
          });
        }}
      />
      <details className={advancedClass}>
        <summary className={summaryClass}>{t('agents.automations')}</summary>
        <div className="pb-5">
          <AgentSettingsWorkspace />
          <AutomationSettings />
        </div>
      </details>
    </div>
  );
}

/** Capability result chip that always pairs an icon with text so state never depends on color. */
function CapabilityChip({
  status,
  label,
  t,
}: {
  status: string | null;
  label: string;
  t: (key: 'cap.passed' | 'cap.failed' | 'cap.unsupported' | 'cap.notChecked') => string;
}) {
  const [Icon, key] =
    status === 'supported'
      ? [Check, 'cap.passed' as const]
      : status === 'failed'
        ? [AlertCircle, 'cap.failed' as const]
        : status === 'unsupported'
          ? [X, 'cap.unsupported' as const]
          : [Minus, 'cap.notChecked' as const];
  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-border px-2 py-0.5 text-xs">
      <Icon className="size-3" aria-hidden="true" />
      {label ? `${label}: ` : ''}
      {t(key)}
    </span>
  );
}

/** Localized failure text plus the HTTP status and server detail when the API supplied them. */
function describeError(
  error: unknown,
  t: ReturnType<typeof useTranslations<'aiSettings'>>,
  fallback: 'loadFailed' | 'save.failed' | 'discoveryFailed',
): string {
  /** Resolves a user-facing message for an API error, falling back to the given key. */
  const base = t(apiFailureKey(error) ?? fallback);
  if (!(error instanceof ApiError)) return base;
  const detail = error.message && error.message !== String(error.status) ? `: ${error.message}` : '';
  return `${base} (HTTP ${error.status}${detail})`;
}

type AISettingsWorkspaceVm = ReturnType<typeof buildAiSettingsView>;

/** Providers section and, once a provider exists, the models and defaults section. */
function ProvidersAndModelsSections({ vm }: { vm: AISettingsWorkspaceVm }) {
  const {
    t,
    shownTests,
    checkedAt,
    saved,
    save,
    secrets,
    setSecrets,
    discoveringId,
    discoverError,
    discovered,
    testDetails,
    savedIds,
    discover,
    browseOpenRouter,
    testModel,
    set,
    defaults,
    embeddingStatus,
    embeddingSizes,
    draftProbe,
    pickEmbeddingSize,
    recheckEmbedding,
    changeModels,
    pickDefault,
    pickMaxTokens,
    pickEffort,
  } = vm;
  return (
    <>
      <SettingsSection title={t('providers.section')} description={t('providers.help')}>
        <ProviderEditor
          providers={saved.providers}
          savedIds={savedIds}
          secrets={secrets}
          disabled={save.isPending}
          discoveringId={discoveringId}
          discoverError={discoverError}
          discovered={discovered}
          t={t}
          onChange={(providers) => set({ providers })}
          onSecret={(id, secret) => setSecrets({ ...secrets, [id]: secret })}
          onDiscover={(provider) => discover.mutate(provider)}
        />
      </SettingsSection>
      {/* Models need a provider; with none, only the Providers block (and its empty state) is shown. */}
      {saved.providers.length > 0 && (
        <SettingsSection title={t('models.section')} description={t('models.help')}>
          <ModelsPanel
            providers={saved.providers}
            discovered={discovered}
            modelTests={shownTests}
            checkedAt={checkedAt}
            details={testDetails}
            disabled={save.isPending}
            onChange={changeModels}
            onTestModel={(provider, model) => testModel.mutate({ provider, model })}
            browseOpenRouter={browseOpenRouter}
            t={t}
          />
          <ModelDefaults
            providers={saved.providers}
            defaults={defaults}
            disabled={save.isPending}
            embeddingStatus={embeddingStatus}
            onPick={pickDefault}
            onEffort={pickEffort}
            onMaxTokens={pickMaxTokens}
            t={t}
          />
          <EmbeddingDimensionPicker
            mapping={defaults.embedding}
            sizes={embeddingSizes}
            disabled={save.isPending}
            checking={embeddingStatus === 'checking'}
            rejected={draftProbe.isError && defaults.embedding?.requested_dimensions != null}
            onPick={pickEmbeddingSize}
            onRecheck={recheckEmbedding}
          />
        </SettingsSection>
      )}
    </>
  );
}

/** Embeddings capability explanation and probe button. */
function EmbeddingsDetails({ vm }: { vm: AISettingsWorkspaceVm }) {
  const {
    t,
    dirty,
    save,
    embeddingProbe,
    capabilityStatus,
    embeddingMapping,
    embeddingsAvailable,
    capabilityLabel,
    advancedClass,
    summaryClass,
  } = vm;
  return (
    <details className={advancedClass}>
      <summary className={summaryClass}>{t('embeddings.title')}</summary>
      <div className="flex flex-col gap-3 pb-5">
        <p className="text-muted-foreground m-0">{t('embeddings.purpose')}</p>
        <p className="text-muted-foreground m-0 text-sm">{t('embeddings.whyShown')}</p>
        {embeddingMapping?.model && (
          <p className="m-0">{t('embeddings.model', { model: embeddingMapping.model, dimensions: embeddingMapping.dimensions ?? 0 })}</p>
        )}
        {embeddingsAvailable ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <CapabilityChip status={capabilityStatus('embedding', 'embeddings')} label={capabilityLabel('embeddings')} t={t} />
              {/* The role probe reads the saved mapping, so unsaved edits must be saved first. */}
              <Button
                type="button"
                variant="outline"
                disabled={save.isPending || dirty || embeddingProbe.isPending}
                onClick={() => embeddingProbe.mutate()}
              >
                {t('model.test')}
              </Button>
            </div>
            <p className="text-muted-foreground m-0 text-sm">{t('embeddings.testHelp')}</p>
          </>
        ) : (
          <>
            <p className="label m-0">{t('embeddings.unavailable')}</p>
            <p className="text-muted-foreground m-0">
              {t(embeddingMapping?.model ? 'embeddings.reasonConsent' : 'embeddings.reasonNoModel')}
            </p>
            <p className="text-muted-foreground m-0">{t('embeddings.lexicalFallback')}</p>
          </>
        )}
      </div>
    </details>
  );
}

/** Request timeout budget section. */
function BudgetsDetails({ vm }: { vm: AISettingsWorkspaceVm }) {
  const { t, saved, save, set, advancedClass, summaryClass } = vm;
  return (
    <details className={advancedClass}>
      <summary className={summaryClass}>{t('budgetsTitle')}</summary>
      <div className="flex flex-col gap-3 pb-5">
        <label className="field max-w-xs">
          <span className="label">{t('timeout')}</span>
          <Input
            type="number"
            disabled={save.isPending}
            min={5}
            max={180}
            value={saved.request_timeout_seconds}
            onChange={(event) => set({ request_timeout_seconds: Number(event.target.value) })}
          />
        </label>
        <p className="text-muted-foreground m-0">{t('budgetsUnavailable')}</p>
      </div>
    </details>
  );
}

/** Remote-consent checkboxes and history storage link. */
function PrivacyDetails({ vm }: { vm: AISettingsWorkspaceVm }) {
  const { t, saved, save, setPrivacy, advancedClass, summaryClass } = vm;
  return (
    <details className={advancedClass}>
      <summary className={summaryClass}>{t('privacyTitle')}</summary>
      <div className="flex flex-col gap-3 pb-5">
        <p className="text-muted-foreground m-0">{t('endpointGrantHelp')}</p>
        <p className="text-muted-foreground m-0">{t('localProvidersNote')}</p>
        <CheckboxField>
          <Checkbox
            id="ai-remote-reasoning"
            disabled={save.isPending}
            checked={saved.privacy.allow_remote_reasoning}
            onCheckedChange={(checked) => setPrivacy({ allow_remote_reasoning: checked === true })}
          />
          <label htmlFor="ai-remote-reasoning">{t('allow.remoteReasoning')}</label>
        </CheckboxField>
        <CheckboxField>
          <Checkbox
            id="ai-remote-embeddings"
            disabled={save.isPending}
            checked={saved.privacy.allow_remote_embeddings}
            onCheckedChange={(checked) => setPrivacy({ allow_remote_embeddings: checked === true })}
          />
          <label htmlFor="ai-remote-embeddings">{t('allow.remoteEmbeddings')}</label>
        </CheckboxField>
        <CheckboxField>
          <Checkbox
            id="ai-widget-media"
            disabled={save.isPending}
            checked={saved.privacy.allow_widget_remote_media}
            onCheckedChange={(checked) => setPrivacy({ allow_widget_remote_media: checked === true })}
          />
          <label htmlFor="ai-widget-media">{t('allow.widgetRemoteMedia')}</label>
        </CheckboxField>
        <p className="text-muted-foreground m-0">
          {t('historyStorage')} <a href="/settings/memory">{t('memoryPrivacyLink')}</a>
        </p>
      </div>
    </details>
  );
}

/** Restored-draft notice, save status and the cancel/save actions. */
function AiSettingsFooter({ vm }: { vm: AISettingsWorkspaceVm }) {
  const { t, dirty, save, restoredSecret, cancelChanges, embeddingStatus } = vm;
  return (
    <>
      {restoredSecret && (
        <p className="error m-0" role="status">
          {t('restoredDraft')}
        </p>
      )}
      {save.error && (
        <p className="error m-0" role="alert">
          {describeError(save.error, t, 'save.failed')}
        </p>
      )}
      {/* Success stays visible next to the (now disabled) button until the next edit makes the form dirty again. */}
      {save.isSuccess && !dirty && (
        <p className="m-0 text-sm text-data" role="status">
          {t('save.success')}
        </p>
      )}
      <SettingsActions>
        <Button type="button" variant="outline" disabled={save.isPending || !dirty} onClick={cancelChanges}>
          {t('cancelChanges')}
        </Button>
        <Button type="submit" disabled={save.isPending || !dirty || embeddingStatus !== 'idle'}>
          {t('save.button')}
        </Button>
      </SettingsActions>
    </>
  );
}

/**
 * Builds the PUT body for AI settings. Credential actions and new keys come from the per-provider secret state
 * (never from the saved settings); web-search credentials are left unchanged here.
 */
function aiSaveBody(value: AISettings, secrets: Record<string, ProviderSecret>) {
  return {
    expected_revision: value.configuration_revision,
    providers: value.providers.map((item) => ({
      id: item.id,
      kind: item.kind,
      label: item.label,
      base_url: item.base_url || null,
      models: item.models ?? [],
      credential_action: secrets[item.id]?.action ?? 'unchanged',
      api_key: secrets[item.id]?.key || null,
    })),
    web_search_provider: value.web_search_provider,
    web_search_endpoint: value.web_search_endpoint || null,
    web_search_credential_action: 'unchanged',
    web_search_api_key: null,
    defaults: value.defaults ?? {},
    privacy: value.privacy,
    request_timeout_seconds: value.request_timeout_seconds,
  };
}

/** Declares the AI settings queries, local draft/secret state, stored test results and the save mutation. */
function useAiSettingsState() {
  const t = useTranslations('aiSettings');
  const { csrfToken } = useWorkspaceSession();
  const client = useQueryClient();
  const query = useQuery({ queryKey: ['ai-settings'], queryFn: () => apiRequest<AISettings>('/api/v1/settings/ai') });
  const [draft, setDraft] = useState<AISettings | null>(null);
  const [secrets, setSecrets] = useState<Record<string, ProviderSecret>>({});
  const [discoveringId, setDiscoveringId] = useState<string | null>(null);
  const [discoverError, setDiscoverError] = useState<{ id: string; text: string } | null>(null);
  const [discovered, setDiscovered] = useState<Record<string, string[]>>({});
  const [modelTests, setModelTests] = useState<Record<string, ModelTestState>>({});
  // Real failure reason from the last test in this session; the stored row keeps only the result.
  const [testDetails, setTestDetails] = useState<Record<string, string>>({});
  // Last stored test outcome per model (DB), shown after reload until a fresh test in this session overrides it.
  const storedTests = useQuery({
    queryKey: ['model-test-results'],
    queryFn: () =>
      apiRequest<{ provider_id: string; model: string; result: ModelTestState; checked_at: string }[]>(
        '/api/v1/settings/models/test-results',
      ),
  });
  const storedByKey = Object.fromEntries(
    (Array.isArray(storedTests.data) ? storedTests.data : []).map((row) => [modelTestKey(row.provider_id, row.model), row]),
  );
  const shownTests: Record<string, ModelTestState> = {
    ...Object.fromEntries(Object.entries(storedByKey).map(([key, row]) => [key, row.result])),
    ...modelTests,
  };
  const checkedAt = Object.fromEntries(Object.entries(storedByKey).map(([key, row]) => [key, row.checked_at]));
  const allowNavigation = useRef(false);
  const [restoredDraft, setRestoredDraft] = useState(false);
  const [restoredSecret, setRestoredSecret] = useState(false);
  const base = draft ?? query.data;
  const saved = base ? { ...base, providers: base.providers ?? [] } : undefined;
  const secretList = Object.values(secrets);
  const dirty = Boolean(
    query.data &&
    (JSON.stringify(draft ?? query.data) !== JSON.stringify(query.data) ||
      secretList.some((item) => item.key || item.action !== 'unchanged')),
  );
  const save = useMutation({
    mutationFn: (value: AISettings) =>
      apiRequest<AISettings>('/api/v1/settings/ai', {
        method: 'PUT',
        headers: { ...csrfHeaders(csrfToken), 'Content-Type': 'application/json' },
        body: JSON.stringify(aiSaveBody(value, secrets)),
      }),
    onSuccess: (value) => {
      setDraft(null);
      setSecrets({});
      client.setQueryData(['ai-settings'], value);
    },
  });

  return {
    t,
    client,
    query,
    storedTests,
    storedByKey,
    shownTests,
    checkedAt,
    allowNavigation,
    base,
    saved,
    secretList,
    dirty,
    save,
    draft,
    setDraft,
    secrets,
    setSecrets,
    discoveringId,
    setDiscoveringId,
    discoverError,
    setDiscoverError,
    discovered,
    setDiscovered,
    modelTests,
    setModelTests,
    testDetails,
    setTestDetails,
    restoredDraft,
    setRestoredDraft,
    restoredSecret,
    setRestoredSecret,
    csrfToken,
  };
}

/**
 * While the AI settings draft is dirty or saving, warns on unload, confirms same-origin navigation (Navigation API,
 * or a capture-phase link click fallback) and clears the stored draft when leaving is accepted. The auth-ending
 * event always lets navigation through.
 * @param allowNavigation Set once leaving has been accepted, so later events pass without asking again.
 * @param confirmText Localized "discard changes?" prompt.
 */
function useDirtyNavigationGuard(dirty: boolean, pending: boolean, allowNavigation: MutableRefObject<boolean>, confirmText: string) {
  useEffect(() => {
    if (!dirty && !pending) return;
    /** Prevents browser navigation while unsaved AI settings remain. */
    const warn = (event: BeforeUnloadEvent) => {
      if (allowNavigation.current) return;
      event.preventDefault();
      event.returnValue = '';
    };
    /** Allows the auth-ending navigation and removes the saved AI settings draft snapshot. */
    const authEnding = () => {
      allowNavigation.current = true;
      sessionStorage.removeItem(draftStorageKey);
    };
    const navigationApi = (window as Window & { navigation?: EventTarget }).navigation;
    /** Intercepts guarded route navigation while the settings draft is dirty. */
    const guardNavigation = (event: Event) => {
      if (allowNavigation.current) return;
      const navigateEvent = event as Event & { destination?: { url?: string } };
      let sameOrigin = false;
      try {
        sameOrigin = Boolean(navigateEvent.destination?.url && new URL(navigateEvent.destination.url).origin === window.location.origin);
      } catch {
        sameOrigin = false;
      }
      if (!sameOrigin || !event.cancelable) return;
      if (pending || !window.confirm(confirmText)) {
        event.preventDefault();
        return;
      }
      sessionStorage.removeItem(draftStorageKey);
      allowNavigation.current = true;
    };
    /** Intercepts eligible links so leaving a dirty settings draft requires confirmation. */
    const guardLinks = (event: MouseEvent) => {
      if (allowNavigation.current) return;
      if (navigationApi) return;
      const anchor = (event.target as HTMLElement | null)?.closest('a[href]');
      if (!(anchor instanceof HTMLAnchorElement) || anchor.target || anchor.origin !== window.location.origin) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      if (pending || !window.confirm(confirmText)) return;
      sessionStorage.removeItem(draftStorageKey);
      allowNavigation.current = true;
      window.location.assign(anchor.href);
    };
    window.addEventListener('beforeunload', warn);
    window.addEventListener('umwelt:auth-ending', authEnding);
    navigationApi?.addEventListener('navigate', guardNavigation);
    document.addEventListener('click', guardLinks, true);
    return () => {
      window.removeEventListener('beforeunload', warn);
      window.removeEventListener('umwelt:auth-ending', authEnding);
      navigationApi?.removeEventListener('navigate', guardNavigation);
      document.removeEventListener('click', guardLinks, true);
    };
  }, [dirty, pending, confirmText, allowNavigation]);
}

/** Restores a same-revision draft once during render, persists the dirty draft to sessionStorage and guards navigation while unsaved changes remain. */
function useAiDraftPersistence(p: ReturnType<typeof useAiSettingsState>) {
  const {
    t,
    query,
    allowNavigation,
    dirty,
    save,
    draft,
    setDraft,
    secrets,
    setSecrets,
    restoredDraft,
    setRestoredDraft,
    setRestoredSecret,
  } = p;
  if (query.data && !restoredDraft) {
    // Restores a same-revision draft once, during render, before the persistence effect runs.
    setRestoredDraft(true);
    let raw: string | null = null;
    try {
      raw = sessionStorage.getItem(draftStorageKey);
    } catch {
      /* storage unavailable */
    }
    const snapshot = parseDraftSnapshot<AISettings>(raw, query.data.configuration_revision);
    if (snapshot) {
      if (snapshot.draft) setDraft(snapshot.draft);
      setSecrets(Object.fromEntries(Object.entries(snapshot.providerActions).map(([id, action]) => [id, { key: '', action }])));
      setRestoredSecret(snapshot.hadSecret);
    } else {
      try {
        sessionStorage.removeItem(draftStorageKey);
      } catch {
        /* storage unavailable */
      }
    }
  }
  useEffect(() => {
    if (!query.data || !restoredDraft) return;
    if (dirty || save.isPending) {
      try {
        sessionStorage.setItem(
          draftStorageKey,
          JSON.stringify({
            revision: query.data.configuration_revision,
            draft,
            providerActions: Object.fromEntries(
              Object.entries(secrets)
                .filter(([, item]) => item.action !== 'unchanged')
                .map(([id, item]) => [id, item.action]),
            ),
            hadSecret: Object.values(secrets).some((item) => item.key),
          }),
        );
      } catch {
        // The in-memory draft remains available for this mount.
      }
    } else {
      sessionStorage.removeItem(draftStorageKey);
    }
  }, [query.data, restoredDraft, dirty, draft, secrets, save.isPending]);
  useDirtyNavigationGuard(dirty, save.isPending, allowNavigation, t('discardChanges'));

  return p;
}

/**
 * Model discovery for one provider (fills the transient picker list; models join the draft via the Add row) and
 * the OpenRouter browse call. A saved provider is addressed by id and its stored key; a draft one by its typed key.
 * @param savedIds Provider ids that already exist server-side.
 */
function useAiDiscovery(p: ReturnType<typeof useAiDraftPersistence>, savedIds: string[]) {
  const { t, query, secrets, setDiscoveringId, setDiscoverError, setDiscovered, csrfToken } = p;
  const discover = useMutation({
    mutationFn: (provider: ProviderRead) =>
      apiRequest<{ model_ids: string[] }>('/api/v1/settings/ai/discover', {
        method: 'POST',
        headers: { ...csrfHeaders(csrfToken), 'Content-Type': 'application/json' },
        body: JSON.stringify({
          provider_id: savedIds.includes(provider.id) ? provider.id : undefined,
          base_url: provider.base_url,
          kind: provider.kind,
          api_key: secrets[provider.id]?.key ?? '',
        }),
      }),
    onMutate: (provider) => {
      setDiscoveringId(provider.id);
      setDiscoverError(null);
    },
    // Discovery only fills the transient picker list; models join the draft via the Add row.
    onSuccess: (data, provider) => setDiscovered((current) => ({ ...current, [provider.id]: data.model_ids })),
    onError: (error, provider) => setDiscoverError({ id: provider.id, text: describeError(error, t, 'discoveryFailed') }),
    onSettled: () => setDiscoveringId(null),
  });
  /** Builds the browse call for one OpenRouter provider: a saved provider uses its stored key, a draft one the typed key. */
  const browseOpenRouter =
    (provider: ProviderRead): BrowseOpenRouter =>
    (filters, offset, limit) =>
      apiRequest<OpenRouterBrowseResult>('/api/v1/settings/ai/openrouter/models', {
        method: 'POST',
        headers: { ...csrfHeaders(csrfToken), 'Content-Type': 'application/json' },
        body: JSON.stringify({
          provider_id: savedIds.includes(provider.id) ? provider.id : undefined,
          api_key: browseApiKey(
            secrets[provider.id]?.key,
            provider.kind,
            query.data?.providers.find((item) => item.id === provider.id)?.kind,
          ),
          filters,
          offset,
          limit,
        }),
      });
  return { discover, browseOpenRouter };
}

/**
 * Per-model test mutation plus its result bookkeeping (local state first, then the stored result row).
 * @param savedIds Provider ids that already exist server-side.
 */
function useAiModelTest(p: ReturnType<typeof useAiDraftPersistence>, savedIds: string[]) {
  const { client, query, secrets, setModelTests, setTestDetails, csrfToken } = p;
  /**
   * Tests one provider model. A saved provider's saved chat (llm) model is probed through the role endpoint so the
   * streaming (and best-effort tools) evidence the chat run requires is stored; everything else uses the transient
   * draft-test. Resolves to the capability result shown in the table; a tools failure never changes it.
   */
  const testModel = useMutation({
    mutationFn: async ({ provider, model }: { provider: ProviderRead; model: ProviderModel }): Promise<Capability> => {
      const slot = testRoleByType[model.type];
      if (!slot) return Promise.reject(new Error('untestable'));
      /** Sends a JSON POST to an AI capability endpoint and returns the updated capability. */
      const post = (path: string, body: object) =>
        apiRequest<Capability>(path, {
          method: 'POST',
          headers: { ...csrfHeaders(csrfToken), 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
      // Evidence is stored server-side, so the provider and model must exist there and use the stored key.
      const persisted = query.data?.providers
        .find((item) => item.id === provider.id)
        ?.models.some((item) => item.id === model.id && item.type === 'llm');
      if (model.type === 'llm' && persisted && !secrets[provider.id]?.key) {
        const target = { provider_id: provider.id, model: model.id };
        const streaming = await post('/api/v1/settings/models/chat/test', { capability: 'streaming', ...target });
        // Tools support is optional (text-only fallback), so its outcome must not mark the model unhealthy.
        if (streaming.result === 'supported')
          await post('/api/v1/settings/models/chat/test', { capability: 'tools', ...target }).catch(() => undefined);
        // Background jobs (entity/timeline extraction) use the background role, which has no test of its own: refresh
        // its chat evidence (enables the app-side JSON fallback) and try native structured output. Best effort.
        if (streaming.result === 'supported') {
          for (const capability of ['chat', 'structured'])
            await post('/api/v1/settings/models/background/test', { capability }).catch(() => undefined);
        }
        return streaming;
      }
      return post('/api/v1/settings/models/draft-test', {
        role: slot.role,
        provider_id: savedIds.includes(provider.id) ? provider.id : undefined,
        base_url: provider.base_url,
        kind: provider.kind,
        api_key: secrets[provider.id]?.key ?? '',
        model: model.id,
        version: null,
        capability: slot.capability,
      });
    },
    onMutate: ({ provider, model }) => setModelTests((current) => ({ ...current, [modelTestKey(provider.id, model.id)]: 'pending' })),
    onSuccess: (data, { provider, model }) => {
      setDetail(provider, model, data.detail);
      finishTest(provider, model, data.result as ModelTestState);
    },
    onError: (error, { provider, model }) => {
      setDetail(provider, model, error instanceof Error ? error.message : '');
      finishTest(provider, model, 'failed');
    },
  });
  /** Records (or clears, when empty) the server-reported reason of a model's latest test. */
  function setDetail(provider: ProviderRead, model: ProviderModel, detail: string | undefined) {
    const key = modelTestKey(provider.id, model.id);
    setTestDetails((current) => {
      const rest = withoutKey(current, key);
      return detail ? { ...rest, [key]: detail } : rest;
    });
  }
  /** Shows a finished test at once, then stores it (with server time) and lets the stored row take over; keeps the local value if saving fails. */
  function finishTest(provider: ProviderRead, model: ProviderModel, result: ModelTestState) {
    const key = modelTestKey(provider.id, model.id);
    setModelTests((current) => ({ ...current, [key]: result }));
    apiRequest('/api/v1/settings/models/test-results', {
      method: 'PUT',
      headers: { ...csrfHeaders(csrfToken), 'Content-Type': 'application/json' },
      body: JSON.stringify({ provider_id: provider.id, model: model.id, result }),
    })
      .then(() => client.invalidateQueries({ queryKey: ['model-test-results'] }))
      .then(() => setModelTests((current) => withoutKey(current, key)))
      .catch(() => undefined);
  }

  return { testModel, setDetail, finishTest };
}

/** Declares discovery, embedding/draft probes and per-model test mutations with their result bookkeeping. */
function useAiModelActions(p: ReturnType<typeof useAiDraftPersistence>) {
  const { client, query, setDraft, secrets, csrfToken } = p;
  const savedIds = (query.data?.providers ?? []).map((item) => item.id);
  const { discover, browseOpenRouter } = useAiDiscovery(p, savedIds);
  /** Probes the saved embedding default through the role endpoint, the only path that persists embeddings evidence. */
  const embeddingProbe = useMutation({
    mutationFn: () =>
      apiRequest<Capability>('/api/v1/settings/models/embedding/test', {
        method: 'POST',
        headers: { ...csrfHeaders(csrfToken), 'Content-Type': 'application/json' },
        body: JSON.stringify({ capability: 'embeddings' }),
      }),
    // Refetch even on failure so the chip shows the stored outcome.
    onSettled: () => client.invalidateQueries({ queryKey: ['ai-settings'] }),
  });
  // Sizes from the last native-size check; a reduced-size verification does not report them, so they are kept here.
  const [embeddingSizes, setEmbeddingSizes] = useState<EmbeddingSizes | null>(null);
  const draftProbe = useMutation({
    mutationFn: ({
      role,
      mapping,
      capability,
      provider,
      requested,
    }: {
      role: DefaultSlot;
      mapping: Mapping;
      capability: string;
      provider: ProviderRead | undefined;
      /** Size to request and verify; null or omitted asks for the native size. */
      requested?: number | null;
    }) =>
      apiRequest<Capability>('/api/v1/settings/models/draft-test', {
        method: 'POST',
        headers: { ...csrfHeaders(csrfToken), 'Content-Type': 'application/json' },
        body: JSON.stringify({
          role,
          provider_id: provider && savedIds.includes(provider.id) ? provider.id : undefined,
          base_url: provider?.base_url,
          kind: provider?.kind,
          api_key: provider ? (secrets[provider.id]?.key ?? '') : '',
          model: mapping.model,
          version: mapping.version,
          capability,
          requested_dimensions: requested ?? undefined,
        }),
      }),
    // A supported embeddings probe records the vector size on the embedding default draft. The draft is written only
    // when the probe checked the size the draft holds; a native-size check must not overwrite a reduced pick.
    onSuccess: (data, { role, mapping, requested }) => {
      if (data.capability !== 'embeddings' || data.result !== 'supported' || typeof data.dimensions !== 'number') return;
      if (data.dimension_options)
        setEmbeddingSizes({
          model: mapping.model,
          provider_id: mapping.provider_id ?? null,
          native: data.native_dimensions ?? data.dimensions,
          options: data.dimension_options,
        });
      setDraft((current) => {
        const from = current ?? query.data; // Ignore a late probe for a model the owner has since replaced.
        const picked = from?.defaults?.[role];
        const checkedSize = requested ?? null;
        return from && picked?.model === mapping.model && (picked.requested_dimensions ?? null) === checkedSize
          ? {
              ...from,
              defaults: {
                ...from.defaults,
                [role]: { ...picked, dimensions: data.dimensions, requested_dimensions: data.requested_dimensions ?? null },
              },
            }
          : current;
      });
    },
  });
  const { testModel, setDetail, finishTest } = useAiModelTest(p, savedIds);

  return {
    ...p,
    savedIds,
    discover,
    browseOpenRouter,
    embeddingProbe,
    draftProbe,
    embeddingSizes,
    testModel,
    setDetail,
    finishTest,
  };
}

/**
 * Vector-size controls for the embedding default: the size report that matches the chosen model and provider, a pick
 * that writes the size into the draft and verifies it with a draft probe, and a native-size re-check.
 * @param args.saved Persisted AI settings; supplies the providers a probe needs.
 * @param args.defaults Current draft defaults.
 * @param args.embeddingSizes Last size report from a probe, or null.
 * @param args.set Applies a partial update to the draft.
 * @param args.draftProbe Mutation that runs the draft capability probe.
 */
function embeddingSizeControls({
  saved,
  defaults,
  embeddingSizes,
  set,
  draftProbe,
}: {
  saved: AISettings;
  defaults: Defaults;
  embeddingSizes: EmbeddingSizes | null;
  set: (patch: Partial<AISettings>) => void;
  draftProbe: Pick<ReturnType<typeof useAiModelActions>, 'draftProbe'>['draftProbe'];
}) {
  const embeddingMapping = defaults.embedding;
  const embeddingProvider = saved.providers.find((item) => item.id === embeddingMapping?.provider_id);
  // Sizes belong to one model and provider; a report for an earlier choice is not offered for this one.
  const sizesForEmbedding =
    embeddingSizes &&
    embeddingMapping &&
    embeddingSizes.model === embeddingMapping.model &&
    embeddingSizes.provider_id === (embeddingMapping.provider_id ?? null)
      ? embeddingSizes
      : null;
  /**
   * Picks a vector size for the embedding default and verifies it with a draft probe, which writes the verified size
   * into the draft on success. The native size is requested as null, so the probe confirms the default too.
   * @param size The chosen size; equal to the native size, the default is saved without a requested size.
   */
  const pickEmbeddingSize = (size: number) => {
    if (!embeddingMapping || !embeddingProvider) return;
    const requested = size === sizesForEmbedding?.native ? null : size;
    set({ defaults: { ...defaults, embedding: { ...embeddingMapping, dimensions: null, requested_dimensions: requested } } });
    draftProbe.mutate({ role: 'embedding', mapping: embeddingMapping, capability: 'embeddings', provider: embeddingProvider, requested });
  };
  /** Re-checks the native size of the current embedding model, so the picker can list sizes again after a reload. */
  const recheckEmbedding = () => {
    if (!embeddingMapping || !embeddingProvider) return;
    draftProbe.mutate({
      role: 'embedding',
      mapping: embeddingMapping,
      capability: 'embeddings',
      provider: embeddingProvider,
      requested: null,
    });
  };
  return { sizesForEmbedding, pickEmbeddingSize, recheckEmbedding };
}

/** Derives the loaded-settings view model: draft patchers, defaults pickers, capability status and embedding state. */
function buildAiSettingsView(p: ReturnType<typeof useAiModelActions>, saved: NonNullable<ReturnType<typeof useAiModelActions>['saved']>) {
  const { t, query, save, setDraft, setSecrets, setDiscoverError, setRestoredSecret, discover, draftProbe, embeddingSizes } = p;
  /** Applies a partial update to the AI settings draft. */
  const set = (patch: Partial<AISettings>) => setDraft({ ...saved, ...patch });
  /** Merges a partial privacy update into the current AI settings draft. */
  /**
   * Merges a privacy patch and binds remote consent to the provider destinations. The backend only keeps a
   * grant when `allow_*` is true AND the provider's destination id is listed, so the toggle must send the list.
   */
  const setPrivacy = (patch: Partial<Privacy>) => {
    const remoteDestinations = saved.providers
      .filter((p) => !p.local && !p.policy_denied && p.destination_id)
      .map((p) => p.destination_id as string);
    const next: Privacy = { ...defaultPrivacy, ...saved.privacy, ...patch };
    if (patch.allow_remote_reasoning !== undefined) next.reasoning_destinations = patch.allow_remote_reasoning ? remoteDestinations : [];
    if (patch.allow_remote_embeddings !== undefined) next.embedding_destinations = patch.allow_remote_embeddings ? remoteDestinations : [];
    set({ privacy: next });
  };
  const defaults: Defaults = saved.defaults ?? {};
  /** Latest recorded probe result for one role and capability, or null when never checked. */
  const capabilityStatus = (role: string, capability: string) => {
    // Results belong to the persisted mapping; a changed draft mapping is unchecked.
    if (JSON.stringify(defaults[role as DefaultSlot] ?? null) !== JSON.stringify(query.data?.defaults?.[role as DefaultSlot] ?? null))
      return null;
    const found = (query.data?.capabilities ?? saved.capabilities)
      .filter((item) => item.role === role && item.capability === capability)
      .at(-1);
    return found?.result ?? null;
  };
  const embeddingMapping = defaults.embedding;
  const embeddingsAvailable = Boolean(
    embeddingMapping?.model && embeddingMapping.destination === 'remote' && saved.privacy.allow_remote_embeddings,
  );
  /** Clears every local change after the owner confirms discarding the draft. */
  const cancelChanges = () => {
    if (!window.confirm(t('discardDraft'))) return;
    try {
      sessionStorage.removeItem(draftStorageKey);
    } catch {
      /* storage unavailable */
    }
    setDraft(null);
    setSecrets({});
    setRestoredSecret(false);
    save.reset();
    draftProbe.reset();
    discover.reset();
    setDiscoverError(null);
  };
  /** Localizes a capability kind name. */
  const capabilityLabel = (kind: string) =>
    Object.hasOwn(CAPABILITY_KEYS, kind) ? t(CAPABILITY_KEYS[kind as keyof typeof CAPABILITY_KEYS]) : kind;
  // The backend requires embedding dimensions, so a chosen embedding model blocks Save until its probe supplies them.
  const embeddingStatus = embeddingProbeStatus(embeddingMapping, draftProbe.isPending);
  const { sizesForEmbedding, pickEmbeddingSize, recheckEmbedding } = embeddingSizeControls({
    saved,
    defaults,
    embeddingSizes,
    set,
    draftProbe,
  });
  /** Applies a models-list edit: fills empty defaults for new Chat models and clears defaults whose model was removed. */
  const changeModels = (providers: ProviderRead[]) =>
    set({ providers, defaults: pruneDefaults(saved.providers, providers, autoFillDefaults(saved.providers, providers, defaults)) });
  /** Writes one role default directly; a chat pick keeps the reasoning effort, and an LLM-role pick keeps the max output tokens only on non-hosted providers. An embedding pick also starts the dimensions probe and stays unsavable until it reports them. */
  const pickDefault = (role: DefaultSlot, provider: ProviderRead | null, model: string) => {
    const picked: Mapping | null = provider && model ? mappingFor(provider, model) : null;
    // Switching the chat model keeps the owner's reasoning-effort choice.
    const withEffort: Mapping | null =
      picked && role === 'chat' && defaults.chat?.reasoning_effort
        ? { ...picked, reasoning_effort: defaults.chat.reasoning_effort }
        : picked;
    // The output limit follows the role to another non-hosted provider but is cleared when the new one is a hosted cloud.
    const mapping: Mapping | null =
      withEffort && provider && llmRoles.includes(role) ? carryMaxTokens(withEffort, defaults[role], provider) : withEffort;
    set({
      defaults: {
        ...defaults,
        [role]: mapping && role === 'embedding' ? { ...mapping, dimensions: null, requested_dimensions: null } : mapping,
      },
    });
    if (role === 'embedding' && mapping && provider) draftProbe.mutate({ role, mapping, capability: 'embeddings', provider });
  };
  /** Sets or clears (null) one LLM role's optional output-token limit on the current draft. */
  const pickMaxTokens = (role: DefaultSlot, value: number | null) => {
    const current = defaults[role];
    if (current) set({ defaults: { ...defaults, [role]: { ...current, max_output_tokens: value } } });
  };
  /** Sets the chat role's reasoning effort on the current draft. */
  const pickEffort = (effort: ReasoningEffort) => {
    if (defaults.chat) set({ defaults: { ...defaults, chat: { ...defaults.chat, reasoning_effort: effort } } });
  };
  const advancedClass = 'border-t border-border';
  const summaryClass = 'flex min-h-9 pointer-coarse:min-h-11 cursor-pointer items-center font-semibold';

  return {
    ...p,
    saved,
    set,
    setPrivacy,
    defaults,
    capabilityStatus,
    embeddingMapping,
    embeddingsAvailable,
    cancelChanges,
    capabilityLabel,
    embeddingStatus,
    embeddingSizes: sizesForEmbedding,
    draftProbe,
    pickEmbeddingSize,
    recheckEmbedding,
    changeModels,
    pickDefault,
    pickMaxTokens,
    pickEffort,
    advancedClass,
    summaryClass,
  };
}
