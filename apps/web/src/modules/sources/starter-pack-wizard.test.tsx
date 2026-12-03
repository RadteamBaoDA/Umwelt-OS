import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { NextIntlClientProvider } from 'next-intl';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '@/core/api';
import { getCatalog } from '@locales';
import type { BuiltinSource } from './api';

vi.mock('@/core/app-shell/workspace-shell', () => ({ useWorkspaceSession: () => ({ csrfToken: 'c' }) }));
const api = vi.hoisted(() => ({
  listBuiltinSources: vi.fn(),
  listAllSources: vi.fn(),
  getConnectorCatalog: vi.fn(),
  enableBuiltinSource: vi.fn(),
  createScopedSource: vi.fn(),
  getConnectorConfiguration: vi.fn(),
}));
vi.mock('./api', async (original) => ({ ...(await original<typeof import('./api')>()), ...api }));
const dashboardApi = vi.hoisted(() => ({
  previewDashboardPreset: vi.fn(),
  applyDashboardPreset: vi.fn(),
}));
vi.mock('@/modules/dashboard/api', async (original) => ({
  ...(await original<typeof import('@/modules/dashboard/api')>()),
  ...dashboardApi,
}));

import { StarterPackWizard } from './starter-pack-wizard';

const row = (id: string, over: Partial<BuiltinSource> = {}): BuiltinSource => ({
  id,
  label: `Label ${id}`,
  category: 'news',
  eligibility: 'open',
  terms_url: 'https://e.org',
  terms_checked_on: '2026-11-04',
  attribution: 'x',
  execution: 'supported',
  source_id: null,
  enabled: false,
  data_shapes: ['news'],
  default_graph_enabled: true,
  default_rag_index_enabled: true,
  ...over,
});
const wrap = (
  onAddConnector?: () => void,
  onSourceIdsChange?: (ids: string[]) => void,
  onDashboardApplied?: (dashboardId: string) => void,
) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <NextIntlClientProvider locale="en-US" messages={{ sources: getCatalog('en-us', 'sources') }}>
        <StarterPackWizard
          onClose={() => undefined}
          onChanged={() => undefined}
          onAddConnector={onAddConnector}
          onSourceIdsChange={onSourceIdsChange}
          onDashboardApplied={onDashboardApplied}
        />
      </NextIntlClientProvider>
    </QueryClientProvider>,
  );
const checkbox = (name: string) => screen.findByRole('checkbox', { name: `Add ${name}` });
/** Unchecks every row except the given built-in ids, so a run touches a known, ordered subset. */
async function keepOnly(keep: string[]) {
  await checkbox('Label hn_top');
  const boxes = (await screen.findAllByRole('checkbox')).filter(
    (box) => box.getAttribute('aria-checked') === 'true' && (box.getAttribute('aria-label') ?? '').startsWith('Add '),
  );
  for (const box of boxes) {
    const label = box.getAttribute('aria-label') ?? '';
    if (!keep.some((id) => label === `Add Label ${id}`)) await userEvent.click(box);
  }
}

beforeEach(() => {
  Object.values(api).forEach((mock) => mock.mockReset());
  api.listAllSources.mockResolvedValue({ items: [], next_cursor: null });
  api.getConnectorCatalog.mockResolvedValue([]);
  api.listBuiltinSources.mockResolvedValue([
    row('hn_top'),
    row('lobsters', { source_id: 'x', enabled: true }),
    row('vn_stock', { min_interval_minutes: 360 }),
    row('wwr_jobs'),
    row('itviec_jobs', { min_interval_minutes: 360 }),
    row('vietnamworks_jobs', { min_interval_minutes: 360 }),
    row('bbc_world'),
  ]);
  api.enableBuiltinSource.mockResolvedValue(row('hn_top'));
  api.createScopedSource.mockResolvedValue({ id: 'new' });
  api.getConnectorConfiguration.mockRejectedValue(new Error('not loaded'));
});
afterEach(() => cleanup());

describe('StarterPackWizard', () => {
  it('has no Build my dashboard action on the finished run', async () => {
    wrap();
    await keepOnly(['hn_top']);
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(within(screen.getByTestId('starter-row-hn_top')).getByText('Done')).toBeTruthy());
    expect(screen.queryByRole('button', { name: 'Build my dashboard' })).toBeNull();
  });

  it('allows Next when every row is already added and still offers the gadget step with the active ids', async () => {
    const onIds = vi.fn();
    api.listBuiltinSources.mockResolvedValue([
      row('hn_top', { source_id: 's1', enabled: true }),
      row('bbc_world', { source_id: 's2', enabled: true }),
    ]);
    wrap(undefined, onIds);
    await checkbox('Label hn_top');
    await waitFor(() => expect((screen.getByRole('button', { name: 'Next' }) as HTMLButtonElement).disabled).toBe(false));
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(onIds.mock.lastCall?.[0]).toEqual(expect.arrayContaining(['s1', 's2'])));
    expect(api.enableBuiltinSource).not.toHaveBeenCalled();
    await userEvent.click(await screen.findByRole('button', { name: 'Next' }));
    expect(await screen.findByRole('checkbox', { name: 'Create gadgets' })).toBeTruthy();
  });

  it('shows the all-present message instead of "0 created" when every template row is already active', async () => {
    api.listBuiltinSources.mockResolvedValue([
      row('hn_top', { source_id: 's1', enabled: true }),
      row('bbc_world', { source_id: 's2', enabled: true }),
    ]);
    wrap();
    await keepOnly([]);
    await waitFor(() => expect((screen.getByRole('button', { name: 'Next' }) as HTMLButtonElement).disabled).toBe(false));
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(await screen.findByText('All 2 sources are already added; nothing new to create.')).toBeTruthy();
    expect(screen.queryByText(/0 created or present/)).toBeNull();
    expect(api.enableBuiltinSource).not.toHaveBeenCalled();
  });

  it('keeps Next disabled when nothing is selected and every added row is paused', async () => {
    api.listBuiltinSources.mockResolvedValue([
      row('hn_top', { source_id: 's1', enabled: false }),
      row('bbc_world', { source_id: 's2', enabled: false }),
    ]);
    wrap();
    await keepOnly([]);
    expect((screen.getByRole('button', { name: 'Next' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('treats a legacy built-in TVMaze source with another name as already added', async () => {
    api.listAllSources.mockResolvedValue({
      items: [{ id: 's1', provider: 'tvmaze_schedule', name: 'TVMaze schedule', status: 'active' }],
      next_cursor: null,
    });
    wrap();
    const box = await screen.findByRole('checkbox', { name: /Add .*TVMaze/i });
    await waitFor(() => expect(box.getAttribute('aria-checked')).toBe('false'));
  });

  it('ignores the source page infinite-query cache that shares the list key', async () => {
    // The Sources page caches `sourceKeys.list` as infinite pages ({ pages }); the wizard must not read that shape.
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
    const source = { id: 's9', provider: 'arxiv', name: 'My papers', status: 'active' };
    client.setQueryData(['sources', 'list'], { pages: [{ items: [source], next_cursor: null }], pageParams: [undefined] });
    api.listAllSources.mockResolvedValue({ items: [source], next_cursor: null });
    api.getConnectorConfiguration.mockResolvedValue({ configuration: { arxiv_category: 'cs.AI' } });
    render(
      <QueryClientProvider client={client}>
        <NextIntlClientProvider locale="en-US" messages={{ sources: getCatalog('en-us', 'sources') }}>
          <StarterPackWizard onClose={() => undefined} onChanged={() => undefined} />
        </NextIntlClientProvider>
      </QueryClientProvider>,
    );
    const box = await screen.findByRole('checkbox', { name: 'Add arXiv papers' });
    await waitFor(() => expect(box.getAttribute('aria-checked')).toBe('false'));
  });

  it('treats a renamed source with the same identifying config as already added', async () => {
    api.listAllSources.mockResolvedValue({
      items: [{ id: 's9', provider: 'arxiv', name: 'My papers', status: 'active' }],
      next_cursor: null,
    });
    api.getConnectorConfiguration.mockResolvedValue({ configuration: { arxiv_category: ' CS.ai ', schedule_interval_minutes: 720 } });
    wrap();
    const box = await screen.findByRole('checkbox', { name: 'Add arXiv papers' });
    await waitFor(() => expect(box.getAttribute('aria-checked')).toBe('false'));
    expect(api.getConnectorConfiguration).toHaveBeenCalledWith('s9', expect.anything());
  });

  it('keeps Next disabled while the configuration query is pending and unselects a renamed added source once it resolves', async () => {
    api.listAllSources.mockResolvedValue({
      items: [{ id: 's9', provider: 'arxiv', name: 'My papers', status: 'active' }],
      next_cursor: null,
    });
    let resolveConfig: (value: unknown) => void = () => undefined;
    api.getConnectorConfiguration.mockReturnValue(new Promise((resolve) => (resolveConfig = resolve)));
    wrap();
    const box = await screen.findByRole('checkbox', { name: 'Add arXiv papers' });
    await waitFor(() => expect(api.getConnectorConfiguration).toHaveBeenCalled());
    expect((screen.getByRole('button', { name: 'Next' }) as HTMLButtonElement).disabled).toBe(true);
    resolveConfig({ configuration: { arxiv_category: 'CS.ai' } });
    await waitFor(() => expect(box.getAttribute('aria-checked')).toBe('false'));
    await waitFor(() => expect((screen.getByRole('button', { name: 'Next' }) as HTMLButtonElement).disabled).toBe(false));
  });

  it('matches a renamed weather source whose stored coordinates are strings or rounded floats', async () => {
    api.listAllSources.mockResolvedValue({
      items: [{ id: 's7', provider: 'open_meteo', name: 'Home weather', status: 'active' }],
      next_cursor: null,
    });
    api.getConnectorConfiguration.mockResolvedValue({
      configuration: { weather_latitude: '10.82310001', weather_longitude: 106.6297, weather_timezone: 'Asia/Ho_Chi_Minh' },
    });
    wrap();
    const box = await screen.findByRole('checkbox', { name: 'Add Weather (Ho Chi Minh City)' });
    await waitFor(() => expect(box.getAttribute('aria-checked')).toBe('false'));
  });

  it('does not treat the same provider with a different config as added', async () => {
    api.listAllSources.mockResolvedValue({
      items: [{ id: 's9', provider: 'arxiv', name: 'arXiv', status: 'active' }],
      next_cursor: null,
    });
    api.getConnectorConfiguration.mockResolvedValue({ configuration: { arxiv_category: 'cs.CL' } });
    wrap();
    const box = await screen.findByRole('checkbox', { name: 'Add arXiv papers' });
    await waitFor(() => expect(api.getConnectorConfiguration).toHaveBeenCalled());
    await waitFor(() => expect(box.getAttribute('aria-checked')).toBe('true'));
  });

  it('notes when the provider floor raises a starter interval', async () => {
    api.getConnectorCatalog.mockResolvedValue([{ provider_id: 'arxiv', min_interval_minutes: 720 }]);
    wrap();
    expect(await screen.findByText('Raised to every 1440 min to respect the provider limit.')).toBeTruthy();
  });

  it('preselects available rows, unchecks already added ones and hides builtins the server lacks', async () => {
    wrap();
    expect((await checkbox('Label hn_top')).getAttribute('aria-checked')).toBe('true');
    const added = await checkbox('Label lobsters');
    expect(added.getAttribute('aria-checked')).toBe('false');
    expect(screen.getAllByText('Already added').length).toBeGreaterThan(0);
    expect(screen.queryByRole('checkbox', { name: 'Add Label nvd' })).toBeNull();
    expect(screen.getByTestId('starter-linkedin-guide')).toBeTruthy();
  });

  it('creates sequentially, continues after a failure and retries only the failed row', async () => {
    api.enableBuiltinSource.mockImplementation(async (provider: string) => {
      if (provider === 'vn_stock') throw new ApiError(500, 'boom');
      return row(provider);
    });
    wrap();
    await keepOnly(['hn_top', 'vn_stock', 'bbc_world']);
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(screen.getByTestId('starter-row-vn_stock').textContent).toContain('Failed'));
    expect(api.enableBuiltinSource.mock.calls.map((call) => call[0])).toEqual(['hn_top', 'vn_stock', 'bbc_world']);
    expect(within(screen.getByTestId('starter-row-hn_top')).getByText('Done')).toBeTruthy();

    api.enableBuiltinSource.mockClear();
    api.enableBuiltinSource.mockResolvedValue(row('vn_stock'));
    await userEvent.click(screen.getByRole('button', { name: 'Retry failed' }));
    await waitFor(() => expect(within(screen.getByTestId('starter-row-vn_stock')).getByText('Done')).toBeTruthy());
    expect(api.enableBuiltinSource.mock.calls.map((call) => call[0])).toEqual(['vn_stock']);
  });

  it('treats 409 builtin_already_added as present and sends tickers, edited name and personal use', async () => {
    api.enableBuiltinSource.mockImplementation(async (provider: string) => {
      if (provider === 'hn_top') throw new ApiError(409, 'builtin_already_added', { code: 'builtin_already_added' });
      return row(provider);
    });
    wrap();
    await keepOnly(['hn_top', 'vn_stock']);
    const tickers = await screen.findByLabelText('Tickers (comma-separated)');
    await userEvent.clear(tickers);
    await userEvent.type(tickers, 'fpt, vcb');
    const name = screen.getByLabelText('Name for Label vn_stock');
    await userEvent.clear(name);
    await userEvent.type(name, 'My stocks');
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(within(screen.getByTestId('starter-row-hn_top')).getByText('Already added')).toBeTruthy());
    const call = api.enableBuiltinSource.mock.calls.find((args) => args[0] === 'vn_stock')!;
    expect(call[1]).toBe('personal');
    expect(call[4]).toMatchObject({ vn_symbols: ['FPT', 'VCB'], name: 'My stocks' });
    expect(call[4]).not.toHaveProperty('graph_enabled');
    expect(call[4]).not.toHaveProperty('rag_index_enabled');
  });

  it('sends editable job keywords with the default Ho Chi Minh city and blocks more than five', async () => {
    wrap();
    await keepOnly(['vietnamworks_jobs']);
    const keywordsField = await screen.findByLabelText('Search keywords (comma-separated, up to 5)');
    expect((keywordsField as HTMLInputElement).value).toBe('developer');
    fireEvent.change(keywordsField, { target: { value: 'a, b, c, d, e, f' } });
    expect(screen.getByRole('button', { name: 'Next' }).hasAttribute('disabled')).toBe(true);
    fireEvent.change(keywordsField, { target: { value: 'Data Engineer, python, data engineer' } });
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(api.enableBuiltinSource).toHaveBeenCalled());
    const call = api.enableBuiltinSource.mock.calls.find((args) => args[0] === 'vietnamworks_jobs')!;
    expect(call[4]).toMatchObject({ job_keywords: ['Data Engineer', 'python'], job_cities: ['ho_chi_minh'] });
  }, 20000);

  it('enables ITviec jobs with the default developer keyword and Ho Chi Minh city', async () => {
    wrap();
    await keepOnly(['itviec_jobs']);
    await userEvent.click(await screen.findByRole('button', { name: 'Next' }));
    await waitFor(() => expect(api.enableBuiltinSource).toHaveBeenCalled());
    const call = api.enableBuiltinSource.mock.calls.find((args) => args[0] === 'itviec_jobs')!;
    expect(call[4]).toMatchObject({ job_keywords: ['developer'], job_cities: ['ho_chi_minh'] });
  }, 20000);

  it('blocks Next on an invalid ticker', async () => {
    wrap();
    const tickers = await screen.findByLabelText('Tickers (comma-separated)');
    await userEvent.clear(tickers);
    await userEvent.type(tickers, 'F');
    expect(screen.getByRole('button', { name: 'Next' }).hasAttribute('disabled')).toBe(true);
  });

  it('opens the connector flow from the LinkedIn guide', async () => {
    const onAddConnector = vi.fn();
    wrap(onAddConnector);
    await userEvent.click(await screen.findByRole('button', { name: 'Add Gmail source' }));
    expect(onAddConnector).toHaveBeenCalled();
  });

  it('applies shared settings to every built-in', async () => {
    api.listBuiltinSources.mockResolvedValue([
      row('wwr_jobs', { applicable_options: ['max_items'] }),
      row('itviec_jobs', { applicable_options: ['max_items'] }),
      row('vietnamworks_jobs', { applicable_options: ['max_items'] }),
    ]);
    wrap();
    await userEvent.click(await screen.findByRole('combobox', { name: 'Template' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Jobs' }));
    fireEvent.change(await screen.findByLabelText('Max items'), { target: { value: '50' } });
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(api.enableBuiltinSource).toHaveBeenCalledTimes(3));
    for (const call of api.enableBuiltinSource.mock.calls) expect(call[4]).toMatchObject({ max_items: 50 });
  });

  it('skips paused built-in and excludes it from gadget ids', async () => {
    const onIds = vi.fn();
    api.listBuiltinSources.mockResolvedValue([row('hn_top', { source_id: 's1', enabled: false }), row('bbc_world')]);
    api.enableBuiltinSource.mockImplementation(async (provider: string) => row(provider, { source_id: `id-${provider}` }));
    wrap(undefined, onIds);
    await keepOnly(['bbc_world']);
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(within(screen.getByTestId('starter-row-bbc_world')).getByText('Done')).toBeTruthy());
    expect(api.enableBuiltinSource.mock.calls.map((call) => call[0])).toEqual(['bbc_world']);
    const ids = onIds.mock.lastCall?.[0] as string[];
    expect(ids).toContain('id-bbc_world');
    expect(ids).not.toContain('s1');
  });

  it('includes already active built-in id', async () => {
    const onIds = vi.fn();
    api.listBuiltinSources.mockResolvedValue([row('hn_top', { source_id: 's2', enabled: true }), row('bbc_world')]);
    wrap(undefined, onIds);
    await keepOnly(['bbc_world']);
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(within(screen.getByTestId('starter-row-bbc_world')).getByText('Done')).toBeTruthy());
    expect(onIds.mock.lastCall?.[0]).toContain('s2');
  });

  it('custom mode lists every built-in', async () => {
    wrap();
    await userEvent.click(await screen.findByRole('combobox', { name: 'Template' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Custom: pick sources' }));
    for (const id of ['hn_top', 'lobsters', 'vn_stock', 'wwr_jobs', 'itviec_jobs', 'vietnamworks_jobs', 'bbc_world']) {
      expect(await checkbox(`Label ${id}`)).toBeTruthy();
    }
    expect(screen.queryByRole('checkbox', { name: 'Add arXiv papers' })).toBeNull();
    expect(screen.queryByTestId('starter-linkedin-guide')).toBeNull();
  });

  it('enables sequentially', async () => {
    const resolvers: Array<() => void> = [];
    api.enableBuiltinSource.mockImplementation(
      (provider: string) => new Promise<BuiltinSource>((resolve) => resolvers.push(() => resolve(row(provider)))),
    );
    wrap();
    await keepOnly(['hn_top', 'bbc_world']);
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(api.enableBuiltinSource).toHaveBeenCalledTimes(1));
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(api.enableBuiltinSource).toHaveBeenCalledTimes(1);
    resolvers[0]();
    await waitFor(() => expect(api.enableBuiltinSource).toHaveBeenCalledTimes(2));
    resolvers[1]();
  });
  it('applies a shared interval over the scoped default interval of a row', async () => {
    wrap();
    await userEvent.click(await screen.findByRole('combobox', { name: 'Template' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Weather' }));
    await userEvent.click(await screen.findByRole('combobox', { name: 'Interval' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Every 30 min' }));
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(api.createScopedSource).toHaveBeenCalledTimes(1));
    expect(api.createScopedSource.mock.calls[0][0].configuration.schedule_interval_minutes).toBe(30);
  });

  it('gives each row in all mode its own pack shared defaults', async () => {
    api.listBuiltinSources.mockResolvedValue([
      row('hn_top'),
      row('nvd', { applicable_options: ['max_items'] }),
      row('cisa_kev', { applicable_options: ['max_items'] }),
    ]);
    wrap();
    await keepOnly(['nvd', 'cisa_kev']);
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(api.enableBuiltinSource).toHaveBeenCalledTimes(2));
    for (const call of api.enableBuiltinSource.mock.calls) {
      expect(call[4]).toMatchObject({ max_items: 50, schedule_interval_minutes: 60 });
    }
  });

  it('overlays an owner-set shared field on each row pack defaults in all mode', async () => {
    api.listBuiltinSources.mockResolvedValue([
      row('hn_top'),
      row('nvd', { applicable_options: ['max_items'] }),
      row('cisa_kev', { applicable_options: ['max_items'] }),
    ]);
    wrap();
    await keepOnly(['nvd', 'cisa_kev']);
    fireEvent.change(await screen.findByLabelText('Max items'), { target: { value: '20' } });
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(api.enableBuiltinSource).toHaveBeenCalledTimes(2));
    for (const call of api.enableBuiltinSource.mock.calls) {
      expect(call[4]).toMatchObject({ max_items: 20, schedule_interval_minutes: 60 });
    }
  });

  it('offers the gadget step after a run that created a source', async () => {
    wrap();
    await keepOnly(['hn_top']);
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(within(screen.getByTestId('starter-row-hn_top')).getByText('Done')).toBeTruthy());
    await userEvent.click(await screen.findByRole('button', { name: 'Next' }));
    expect(await screen.findByRole('checkbox', { name: 'Create gadgets' })).toBeTruthy();
  });

  it('passes the dashboard the gadgets were applied to to onDashboardApplied', async () => {
    dashboardApi.previewDashboardPreset.mockResolvedValue({
      name: 'Auto gadgets',
      preview_fingerprint: 'f'.repeat(64),
      slots: [{ slot_id: 'news', renderer: 'news', source_ids: ['hn_top'], warnings: [] }],
      unplaced_source_ids: [],
    });
    dashboardApi.applyDashboardPreset.mockResolvedValue({ id: 'new-d' });
    const onDashboardApplied = vi.fn();
    wrap(undefined, undefined, onDashboardApplied);
    await keepOnly(['hn_top']);
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(within(screen.getByTestId('starter-row-hn_top')).getByText('Done')).toBeTruthy());
    await userEvent.click(await screen.findByRole('button', { name: 'Next' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Preview' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Apply' }));
    await waitFor(() => expect(onDashboardApplied).toHaveBeenCalledWith('new-d'));
  });

  it('hides the gadget step when no source succeeded', async () => {
    // Only the failing row exists; the shared fixture's active built-in would otherwise supply a source id.
    api.listBuiltinSources.mockResolvedValue([row('hn_top')]);
    api.enableBuiltinSource.mockRejectedValue(new ApiError(500, 'boom'));
    wrap();
    await keepOnly(['hn_top']);
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(screen.getByTestId('starter-row-hn_top').textContent).toContain('Failed'));
    expect(screen.queryByRole('button', { name: 'Next' })).toBeNull();
    expect(screen.queryByRole('checkbox', { name: 'Create gadgets' })).toBeNull();
  });
});
