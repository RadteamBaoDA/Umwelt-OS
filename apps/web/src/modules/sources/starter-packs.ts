import {
  clampInterval,
  type BuiltinSource,
  type BuiltinTypeOptions,
  type ConnectorConfig,
  type ConnectorCatalogEntry,
  type ScopedSourceSpec,
} from './api';

/** Edit-field ids (they select the `starter.field*` label) of the in-row editable value a pack item exposes (kept to the few values owners really change). */
export type ItemEdit = 'vn_symbols' | 'job_keywords' | 'crypto_symbols' | 'github_repo' | 'arxiv_category' | 'weather';

/** Built-in options a starter item may send; names mirror `BuiltinEnableRequest`. */
export type BuiltinItemOptions = BuiltinTypeOptions & { feed_sections?: string[] };

export type BuiltinPackItem = { id: string; kind: 'builtin'; provider: string; options?: BuiltinItemOptions; edit?: ItemEdit };
export type ScopedPackItem = {
  id: string;
  kind: 'scoped';
  provider: string;
  sourceType: ScopedSourceSpec['type'];
  /** Message key (`starter.name*`) for the default source name. */
  nameKey: 'starter.nameArxiv' | 'starter.nameGithubReleases' | 'starter.nameOpenMeteo' | 'starter.nameGoogleNews' | 'starter.nameTvmaze';
  configuration: Partial<ConnectorConfig>;
  /** Preferred interval; raised to the provider floor from the catalog when needed. */
  intervalMinutes: ConnectorConfig['schedule_interval_minutes'];
  edit?: ItemEdit;
};
export type PackItem = BuiltinPackItem | ScopedPackItem;

/**
 * Settings the bulk-add wizard applies to every row it creates. Every field is optional; an absent field means the
 * server default. Which fields reach a given source is decided by the helpers below, not by the caller.
 */
export type SharedSettings = {
  schedule_interval_minutes?: 15 | 30 | 60 | 360 | 1440;
  max_items?: number;
  include_keywords?: string[];
  exclude_keywords?: string[];
  max_age_days?: number;
  graph_enabled?: boolean;
  rag_index_enabled?: boolean;
};

export type StarterPackId =
  'developer' | 'jobs' | 'crypto' | 'finance' | 'weather' | 'news' | 'media' | 'security' | 'hazards' | 'world' | 'science' | 'markets';
export type StarterPack = {
  id: StarterPackId;
  labelKey: `starter.pack${'Developer' | 'Jobs' | 'Crypto' | 'Finance' | 'Weather' | 'News' | 'Media' | 'Security' | 'Hazards' | 'World' | 'Science' | 'Markets'}`;
  items: PackItem[];
  guide?: 'linkedin';
  /** Template defaults the wizard starts from; the user can change them before creating anything. */
  shared?: SharedSettings;
};

/**
 * The shipped starter packs (all keyless). Adding a provider to a pack is one entry; built-ins the server does not
 * list are hidden by the wizard, so entries for providers that are not deployed yet are harmless.
 */
export const STARTER_PACKS: StarterPack[] = [
  {
    id: 'media',
    labelKey: 'starter.packMedia',
    items: [
      { id: 'livechart_episodes', kind: 'builtin', provider: 'livechart_episodes' },
      {
        id: 'tvmaze_schedule',
        kind: 'scoped',
        provider: 'tvmaze_schedule',
        sourceType: 'api',
        nameKey: 'starter.nameTvmaze',
        configuration: { tvmaze_mode: 'schedule_country', media_country: 'US' },
        intervalMinutes: 60,
      },
    ],
  },
  {
    id: 'developer',
    labelKey: 'starter.packDeveloper',
    items: [
      { id: 'hn_top', kind: 'builtin', provider: 'hn_top' },
      { id: 'lobsters', kind: 'builtin', provider: 'lobsters' },
      {
        id: 'github_trending',
        kind: 'builtin',
        provider: 'github_trending',
        options: { feed_sections: ['daily-all', 'weekly-typescript', 'weekly-python'] },
      },
      {
        id: 'arxiv',
        kind: 'scoped',
        provider: 'arxiv',
        sourceType: 'api',
        nameKey: 'starter.nameArxiv',
        configuration: { arxiv_category: 'cs.AI' },
        intervalMinutes: 360,
        edit: 'arxiv_category',
      },
      {
        id: 'github_releases',
        kind: 'scoped',
        provider: 'github_releases',
        sourceType: 'api',
        nameKey: 'starter.nameGithubReleases',
        configuration: { github_owner: 'vercel', github_repository: 'next.js' },
        intervalMinutes: 60,
        edit: 'github_repo',
      },
    ],
  },
  {
    id: 'jobs',
    labelKey: 'starter.packJobs',
    guide: 'linkedin',
    items: [
      {
        id: 'vietnamworks_jobs',
        kind: 'builtin',
        provider: 'vietnamworks_jobs',
        options: { job_keywords: ['developer'], job_cities: ['ho_chi_minh'] },
        edit: 'job_keywords',
      },
      {
        id: 'itviec_jobs',
        kind: 'builtin',
        provider: 'itviec_jobs',
        options: { job_keywords: ['developer'], job_cities: ['ho_chi_minh'] },
      },
      { id: 'wwr_jobs', kind: 'builtin', provider: 'wwr_jobs', options: { feed_sections: ['programming'] } },
    ],
  },
  {
    id: 'crypto',
    labelKey: 'starter.packCrypto',
    items: [
      {
        id: 'binance',
        kind: 'builtin',
        provider: 'binance',
        options: { crypto_symbols: ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT'] },
        edit: 'crypto_symbols',
      },
      { id: 'coinpaprika', kind: 'builtin', provider: 'coinpaprika' },
      { id: 'alternative_me', kind: 'builtin', provider: 'alternative_me' },
    ],
  },
  {
    id: 'finance',
    labelKey: 'starter.packFinance',
    items: [
      {
        id: 'vn_stock',
        kind: 'builtin',
        provider: 'vn_stock',
        options: { vn_symbols: ['VNINDEX', 'VN30', 'FPT', 'VCB', 'HPG', 'VNM', 'MWG'] },
        edit: 'vn_symbols',
      },
      { id: 'vnexpress_business', kind: 'builtin', provider: 'vnexpress_business' },
      {
        id: 'google_news',
        kind: 'scoped',
        provider: 'google_news',
        sourceType: 'rss',
        nameKey: 'starter.nameGoogleNews',
        intervalMinutes: 30,
        configuration: { news_query: 'VN-Index chứng khoán', news_site: 'any', news_locale: 'vi-VN' },
      },
      { id: 'frankfurter', kind: 'builtin', provider: 'frankfurter', options: { fx_base: 'USD', fx_quotes: ['VND'] } },
      { id: 'fed_press', kind: 'builtin', provider: 'fed_press' },
      { id: 'world_bank', kind: 'builtin', provider: 'world_bank', options: { wb_country: 'VN' } },
    ],
  },
  {
    id: 'weather',
    labelKey: 'starter.packWeather',
    items: [
      {
        id: 'open_meteo',
        kind: 'scoped',
        provider: 'open_meteo',
        sourceType: 'api',
        nameKey: 'starter.nameOpenMeteo',
        intervalMinutes: 60,
        edit: 'weather',
        configuration: {
          weather_metrics: ['temperature_2m'],
          weather_timezone: 'Asia/Ho_Chi_Minh',
          weather_latitude: 10.8231,
          weather_longitude: 106.6297,
        },
      },
    ],
  },
  {
    id: 'news',
    labelKey: 'starter.packNews',
    items: [
      { id: 'tuoitre_news', kind: 'builtin', provider: 'tuoitre_news' },
      { id: 'bbc_world', kind: 'builtin', provider: 'bbc_world' },
    ],
  },
  {
    id: 'security',
    labelKey: 'starter.packSecurity',
    shared: { schedule_interval_minutes: 60, max_items: 50 },
    items: [
      { id: 'nvd', kind: 'builtin', provider: 'nvd' },
      { id: 'cisa_kev', kind: 'builtin', provider: 'cisa_kev' },
    ],
  },
  {
    id: 'hazards',
    labelKey: 'starter.packHazards',
    shared: { schedule_interval_minutes: 30 },
    items: [
      { id: 'usgs', kind: 'builtin', provider: 'usgs' },
      { id: 'emsc_quakes', kind: 'builtin', provider: 'emsc_quakes' },
      { id: 'gdacs_events', kind: 'builtin', provider: 'gdacs_events' },
      { id: 'nws_alerts', kind: 'builtin', provider: 'nws_alerts' },
    ],
  },
  {
    id: 'world',
    labelKey: 'starter.packWorld',
    shared: { schedule_interval_minutes: 60, max_items: 30, max_age_days: 2 },
    items: [
      { id: 'aljazeera_world', kind: 'builtin', provider: 'aljazeera_world' },
      { id: 'npr_news', kind: 'builtin', provider: 'npr_news' },
    ],
  },
  {
    id: 'science',
    labelKey: 'starter.packScience',
    shared: { schedule_interval_minutes: 360 },
    items: [
      { id: 'launch_library', kind: 'builtin', provider: 'launch_library' },
      { id: 'nasa_eonet', kind: 'builtin', provider: 'nasa_eonet' },
      { id: 'iss_position', kind: 'builtin', provider: 'iss_position' },
      { id: 'noaa_kp', kind: 'builtin', provider: 'noaa_kp' },
    ],
  },
  {
    id: 'markets',
    labelKey: 'starter.packMarkets',
    shared: { schedule_interval_minutes: 360, max_items: 50 },
    items: [
      { id: 'ecb', kind: 'builtin', provider: 'ecb' },
      { id: 'open_er_api', kind: 'builtin', provider: 'open_er_api' },
      { id: 'oecd_cli', kind: 'builtin', provider: 'oecd_cli' },
      { id: 'gdelt_economy', kind: 'builtin', provider: 'gdelt_economy' },
    ],
  },
];

/**
 * Built-in options the shared settings contribute to one built-in row. Filters (`max_items`, keywords, `max_age_days`)
 * are kept only when the row lists them in `applicable_options`; graph and RAG flags always pass through. The interval
 * is clamped to the provider floor and always applies, because the server lists the schedule for every built-in.
 * Undefined `applicable_options` allows no filter (the same convention the built-in option form uses).
 *
 * @param shared Shared settings chosen for the bulk add; absent fields are not sent.
 * @param row The built-in catalog row the options will be sent for.
 * @returns Options to merge into the enable request; no keys for fields the row cannot take.
 */
export function sharedBuiltinOptions(shared: SharedSettings, row: BuiltinSource): BuiltinItemOptions & SharedSettings {
  const allowed = new Set(row.applicable_options ?? []);
  const out: BuiltinItemOptions & SharedSettings = {};
  if (shared.schedule_interval_minutes !== undefined) out.schedule_interval_minutes = clampInterval(shared.schedule_interval_minutes, row);
  if (allowed.has('max_items') && shared.max_items !== undefined) out.max_items = shared.max_items;
  if (allowed.has('include_keywords') && shared.include_keywords) out.include_keywords = shared.include_keywords;
  if (allowed.has('exclude_keywords') && shared.exclude_keywords) out.exclude_keywords = shared.exclude_keywords;
  if (allowed.has('max_age_days') && shared.max_age_days !== undefined) out.max_age_days = shared.max_age_days;
  if (shared.graph_enabled !== undefined) out.graph_enabled = shared.graph_enabled;
  if (shared.rag_index_enabled !== undefined) out.rag_index_enabled = shared.rag_index_enabled;
  return out;
}

/**
 * Scoped-source configuration the shared settings contribute. Graph and RAG flags are never included: they are
 * built-in enable options only.
 *
 * @param shared Shared settings chosen for the bulk add; absent fields are not sent.
 * @param entry Catalog entry whose `min_interval_minutes` raises the interval to the provider floor; undefined uses the global floor.
 * @returns Partial configuration to merge into a scoped source; empty when no shared field applies.
 */
export function sharedScopedConfig(shared: SharedSettings, entry: ConnectorCatalogEntry | undefined): Partial<ConnectorConfig> {
  const out: Partial<ConnectorConfig> = {};
  if (shared.schedule_interval_minutes !== undefined)
    out.schedule_interval_minutes = clampInterval(shared.schedule_interval_minutes, entry);
  if (shared.max_items !== undefined) out.max_items = shared.max_items;
  if (shared.include_keywords !== undefined) out.include_keywords = shared.include_keywords;
  if (shared.exclude_keywords !== undefined) out.exclude_keywords = shared.exclude_keywords;
  if (shared.max_age_days !== undefined) out.max_age_days = shared.max_age_days;
  return out;
}

/**
 * Maps each listed built-in to a pick item for the free-form bulk add; the provider is the built-in id, so the item
 * can be enabled without any template entry.
 *
 * @param builtins Built-in catalog rows as the server lists them (unlisted providers are already excluded).
 * @returns One `builtin` item per row, in input order.
 */
export function freePickItems(builtins: BuiltinSource[]): BuiltinPackItem[] {
  return builtins.map((row): BuiltinPackItem => ({ id: row.id, kind: 'builtin', provider: row.id }));
}

/** Splits comma/space separated codes into unique, upper-case terms. */
function codes(text: string): string[] {
  return [
    ...new Set(
      text
        .split(/[\s,]+/)
        .map((term) => term.trim().toUpperCase())
        .filter(Boolean),
    ),
  ];
}

/** Splits comma-separated search keywords (spaces allowed inside a keyword), trimmed and de-duplicated case-insensitively. */
function keywords(text: string): string[] {
  const seen = new Map<string, string>();
  for (const term of text
    .split(',')
    .map((part) => part.trim())
    .filter(Boolean))
    if (!seen.has(term.toLowerCase())) seen.set(term.toLowerCase(), term);
  return [...seen.values()];
}

/** Initial editable text for a built-in item: the option list its `edit` kind refers to, comma-joined, else empty. */
function builtinEditText(item: BuiltinPackItem): string {
  const lists: Partial<Record<ItemEdit, string[] | undefined>> = {
    job_keywords: item.options?.job_keywords,
    vn_symbols: item.options?.vn_symbols,
    crypto_symbols: item.options?.crypto_symbols,
  };
  return (item.edit ? lists[item.edit] : undefined)?.join(', ') ?? '';
}

/** Initial editable text for a scoped item from its default configuration (empty for edit kinds that are built-in only). */
function scopedEditText(item: ScopedPackItem): string {
  const c = item.configuration;
  if (item.edit === 'github_repo') return `${c.github_owner}/${c.github_repository}`;
  if (item.edit === 'arxiv_category') return c.arxiv_category ?? '';
  if (item.edit === 'weather') return `${c.weather_latitude}, ${c.weather_longitude}`;
  return '';
}

/** Initial editable text for an item, derived from its default options or scope (empty when it has no editable value). */
export function defaultEditText(item: PackItem): string {
  return item.kind === 'builtin' ? builtinEditText(item) : scopedEditText(item);
}

/** True when `text` parses into 1..max unique codes that each match `pattern`. */
function codeListValid(text: string, max: number, pattern: RegExp): boolean {
  const list = codes(text);
  return list.length >= 1 && list.length <= max && list.every((code) => pattern.test(code));
}

/** True when `text` is exactly "lat, lon" within the valid coordinate ranges. */
function weatherValid(text: string): boolean {
  const [lat, lon] = text.split(',').map((part) => Number(part.trim()));
  return Number.isFinite(lat) && Number.isFinite(lon) && Math.abs(lat) <= 90 && Math.abs(lon) <= 180 && text.split(',').length === 2;
}

/** Validators per edit kind; the map is exhaustive over `ItemEdit`, so every kind with an edit control has an entry (items with no `edit` accept any text, see `editTextValid`). */
const EDIT_VALIDATORS: Record<ItemEdit, (text: string) => boolean> = {
  vn_symbols: (text) => codeListValid(text, 20, /^[A-Z0-9]{2,10}$/),
  job_keywords: (text) => {
    const list = keywords(text);
    return list.length >= 1 && list.length <= 5 && list.every((term) => term.length <= 60);
  },
  crypto_symbols: (text) => codeListValid(text, 10, /^[A-Z0-9]{3,20}$/),
  github_repo: (text) => /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(text.trim()),
  arxiv_category: (text) => /^[a-z-]+(\.[A-Za-z-]+)?$/.test(text.trim()),
  weather: weatherValid,
};

/** Whether the edited text is acceptable for the item; the server stays the final validator. */
export function editTextValid(item: PackItem, text: string): boolean {
  return item.edit ? EDIT_VALIDATORS[item.edit](text) : true;
}

/** Built-in enable options for an item after applying its edited text. */
export function builtinOptionsFor(item: BuiltinPackItem, text: string): BuiltinItemOptions {
  const options: BuiltinItemOptions = { ...item.options };
  if (item.edit === 'vn_symbols') options.vn_symbols = codes(text);
  if (item.edit === 'crypto_symbols') options.crypto_symbols = codes(text);
  if (item.edit === 'job_keywords') options.job_keywords = keywords(text);
  return options;
}

/** Scoped-source creation spec for an item with its edited text, display name and the catalog entry for the interval floor. */
export function scopedSpecFor(
  item: ScopedPackItem,
  text: string,
  name: string,
  entry: ConnectorCatalogEntry | undefined,
): ScopedSourceSpec {
  const configuration: ConnectorConfig = {
    timeout_seconds: 30,
    timezone: 'Asia/Ho_Chi_Minh',
    history_mode: 'returned_snapshot',
    ...item.configuration,
    schedule_interval_minutes: clampInterval(item.intervalMinutes, entry),
  };
  if (item.edit === 'github_repo') {
    const [owner, repo] = text.trim().split('/');
    configuration.github_owner = owner;
    configuration.github_repository = repo;
  }
  if (item.edit === 'arxiv_category') configuration.arxiv_category = text.trim();
  if (item.edit === 'weather') {
    const [lat, lon] = text.split(',').map((part) => Number(part.trim()));
    configuration.weather_latitude = lat;
    configuration.weather_longitude = lon;
  }
  return {
    provider: item.provider,
    type: item.sourceType,
    name,
    configuration,
    termsVersion: entry?.kind === 'preset' ? (entry.terms_checked_on ?? undefined) : undefined,
  };
}
