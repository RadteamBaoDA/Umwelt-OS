import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { NextIntlClientProvider } from 'next-intl';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '@/core/api';
import { getCatalog } from '@locales';
import type { PresetPreview } from '@/modules/dashboard/api';

vi.mock('@/core/app-shell/workspace-shell', () => ({ useWorkspaceSession: () => ({ csrfToken: 'c' }) }));
const api = vi.hoisted(() => ({
  previewDashboardPreset: vi.fn(),
  applyDashboardPreset: vi.fn(),
}));
vi.mock('@/modules/dashboard/api', async (original) => ({ ...(await original<typeof import('@/modules/dashboard/api')>()), ...api }));

import { BulkGadgetStep } from './bulk-gadget-step';

/** A preview with one slot holding both ids, so Apply is enabled. */
const preview = (over: Partial<PresetPreview> = {}) =>
  ({
    template_version: 1,
    preset_id: 'auto',
    name: 'Auto gadgets',
    slots: [
      { slot_id: 'news', renderer: 'news', source_ids: ['a', 'b'], scope: {}, filters: {}, highlight_rules: [], sources: [], warnings: [] },
    ],
    target_dashboard_id: 'd1',
    target_revision: 3,
    layouts: { desktop: { columns: 12, items: [] }, mobile: { columns: 4, items: [] } },
    preview_fingerprint: 'f'.repeat(64),
    unplaced_source_ids: [],
    ...over,
  }) as unknown as PresetPreview;

/**
 * Renders the step inside its providers and returns the spies the tests assert on.
 *
 * @param sourceIds Source ids the step builds gadgets from.
 * @param targetDashboard Active dashboard, when the step may append to it.
 */
const renderStep = (sourceIds: string[], targetDashboard?: { id: string; revision: number }) => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
  const onApplied = vi.fn();
  render(
    <QueryClientProvider client={queryClient}>
      <NextIntlClientProvider
        locale="en-US"
        messages={{ sources: getCatalog('en-us', 'sources'), gadgetSettings: getCatalog('en-us', 'gadgetSettings') }}
      >
        <BulkGadgetStep sourceIds={sourceIds} targetDashboard={targetDashboard} onApplied={onApplied} />
      </NextIntlClientProvider>
    </QueryClientProvider>,
  );
  return { onApplied, invalidate };
};

beforeEach(() => {
  Object.values(api).forEach((mock) => mock.mockReset());
  api.previewDashboardPreset.mockResolvedValue(preview());
  api.applyDashboardPreset.mockResolvedValue({ id: 'd1' });
});
afterEach(() => cleanup());

describe('BulkGadgetStep', () => {
  it('sends localized shape labels on preview and apply and lists the slot label', async () => {
    api.previewDashboardPreset.mockResolvedValue(
      preview({ slots: [{ ...preview().slots[0], label: 'Tin tức' }] as PresetPreview['slots'] }),
    );
    renderStep(['a', 'b']);
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByText('Tin tức')).toBeTruthy();
    const labels = api.previewDashboardPreset.mock.calls[0][1].auto_slot_labels;
    expect(labels).toMatchObject({ news: 'News', event: 'Events', job: 'Jobs', video: 'Media', series: 'Markets' });
    expect(Object.keys(labels).length).toBeLessThanOrEqual(16);
    await userEvent.click(await screen.findByRole('button', { name: 'Apply' }));
    await waitFor(() => expect(api.applyDashboardPreset).toHaveBeenCalledTimes(1));
    expect(api.applyDashboardPreset.mock.calls[0][1].auto_slot_labels).toEqual(labels);
  });

  it('previews with auto ids and appends to current dashboard', async () => {
    renderStep(['a', 'b'], { id: 'd1', revision: 3 });
    expect((screen.getByRole('radio', { name: 'Current dashboard' }) as HTMLElement).getAttribute('aria-checked')).toBe('true');
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await waitFor(() => expect(api.previewDashboardPreset).toHaveBeenCalledTimes(1));
    expect(api.previewDashboardPreset).toHaveBeenCalledWith(
      'auto',
      expect.objectContaining({ auto_source_ids: ['a', 'b'], target_dashboard_id: 'd1' }),
      'c',
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Apply' }));
    await waitFor(() => expect(api.applyDashboardPreset).toHaveBeenCalledTimes(1));
    expect(api.applyDashboardPreset).toHaveBeenCalledWith(
      'auto',
      expect.objectContaining({
        auto_source_ids: ['a', 'b'],
        target_dashboard_id: 'd1',
        mode: 'append',
        name: expect.any(String),
        expected_revision: 3,
        preview_fingerprint: 'f'.repeat(64),
      }),
      'c',
    );
  });

  it('creates new dashboard without target and reports the new dashboard id', async () => {
    api.applyDashboardPreset.mockResolvedValueOnce({ id: 'new-d' });
    const { onApplied } = renderStep(['a', 'b']);
    expect(screen.queryByRole('radio', { name: 'Current dashboard' })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await waitFor(() =>
      expect(api.previewDashboardPreset).toHaveBeenCalledWith(
        'auto',
        expect.objectContaining({ auto_source_ids: ['a', 'b'], target_dashboard_id: null }),
        'c',
      ),
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Apply' }));
    await waitFor(() => expect(api.applyDashboardPreset).toHaveBeenCalledTimes(1));
    expect(api.applyDashboardPreset.mock.calls[0][1]).toMatchObject({ mode: 'create', target_dashboard_id: null, expected_revision: null });
    await waitFor(() => expect(onApplied).toHaveBeenCalledWith('new-d'));
  });

  it('shows what each preview warning means and the unplaced count', async () => {
    api.previewDashboardPreset.mockResolvedValueOnce(
      preview({
        slots: [
          {
            slot_id: 'news',
            renderer: 'news',
            source_ids: ['a'],
            scope: {},
            filters: {},
            highlight_rules: [],
            sources: [],
            warnings: [
              { code: 'source_unavailable', capability: null, source_id: 'a', setup_group: 'data_sources' },
              { code: 'something_new', capability: null, source_id: null, setup_group: null },
            ],
          },
        ] as PresetPreview['slots'],
        unplaced_source_ids: ['c'],
      }),
    );
    renderStep(['a', 'c']);
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByText('A chosen source is not active.')).toBeTruthy();
    expect(screen.getByText('This gadget needs attention after applying.')).toBeTruthy();
    expect(screen.getByText('1 sources did not fit any gadget and were left out.')).toBeTruthy();
  });

  it('shows a generic failure and keeps Apply enabled on a 422', async () => {
    api.applyDashboardPreset.mockRejectedValueOnce(new ApiError(422, 'Bad config', { code: 'invalid_dashboard_configuration' }));
    renderStep(['a', 'b']);
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Apply' }));
    expect(await screen.findByText('Could not create the gadgets. Try again.')).toBeTruthy();
    expect((screen.getByRole('button', { name: 'Apply' }) as HTMLButtonElement).disabled).toBe(false);
  });

  it('drops the plan and offers a new preview on a 409 revision conflict', async () => {
    api.applyDashboardPreset.mockRejectedValueOnce(
      new ApiError(409, 'The resource changed', { code: 'revision_conflict', details: { current_revision: 4 } }),
    );
    const { invalidate } = renderStep(['a', 'b'], { id: 'd1', revision: 3 });
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Apply' }));
    expect(await screen.findByText('The gadget plan changed since it was previewed. Preview again before applying.')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Apply' })).toBeNull();
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['dashboard', 'd1'] });
    await userEvent.click(screen.getByRole('button', { name: 'Preview again' }));
    await waitFor(() => expect(api.previewDashboardPreset).toHaveBeenCalledTimes(2));
  });

  it('discards the plan when the owner switches target', async () => {
    renderStep(['a', 'b'], { id: 'd1', revision: 3 });
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByRole('button', { name: 'Apply' })).toBeTruthy();
    await userEvent.click(screen.getByRole('radio', { name: 'New dashboard' }));
    expect(screen.queryByRole('button', { name: 'Apply' })).toBeNull();
  });

  it('disables Apply when the preview has no slots', async () => {
    api.previewDashboardPreset.mockResolvedValueOnce(preview({ slots: [] }));
    renderStep(['a', 'b']);
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByText('None of these sources fits a gadget.')).toBeTruthy();
    expect((screen.getByRole('button', { name: 'Apply' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('shows limit error and disables Apply on instance_limit', async () => {
    api.applyDashboardPreset.mockRejectedValueOnce(new ApiError(409, 'instance_limit', { code: 'instance_limit' }));
    renderStep(['a', 'b']);
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Apply' }));
    expect(await screen.findByText('This dashboard has reached its gadget limit. Remove gadgets or choose a new dashboard.')).toBeTruthy();
    expect((screen.getByRole('button', { name: 'Apply' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('shows the limit message and disables Apply on a 409 definition_limit', async () => {
    api.applyDashboardPreset.mockRejectedValueOnce(new ApiError(409, 'Definition limit reached', { code: 'definition_limit' }));
    renderStep(['a', 'b']);
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Apply' }));
    expect(await screen.findByText('This dashboard has reached its gadget limit. Remove gadgets or choose a new dashboard.')).toBeTruthy();
    expect((screen.getByRole('button', { name: 'Apply' }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByRole('button', { name: 'Preview again' })).toBeNull();
  });

  it('shows the dashboard-limit message and disables Apply on a 409 dashboard_limit', async () => {
    api.applyDashboardPreset.mockRejectedValueOnce(new ApiError(409, 'Too many dashboards', { code: 'dashboard_limit' }));
    renderStep(['a', 'b']);
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Apply' }));
    expect(await screen.findByText(/too many dashboards/i)).toBeTruthy();
    expect((screen.getByRole('button', { name: 'Apply' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('shows the too-many-groups message on a 422 too_many_auto_slots preview', async () => {
    api.previewDashboardPreset.mockRejectedValueOnce(new ApiError(422, 'too many', { code: 'too_many_auto_slots' }));
    renderStep(['a', 'b']);
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByText('Too many gadget groups. Select fewer sources.')).toBeTruthy();
  });

  it('sends a localized dashboard name on create and the previewed revision on append', async () => {
    renderStep(['a', 'b']);
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Apply' }));
    await waitFor(() => expect(api.applyDashboardPreset).toHaveBeenCalledTimes(1));
    expect(api.applyDashboardPreset.mock.calls[0][1]).toMatchObject({ name: 'Quick add' });
    cleanup();
    api.applyDashboardPreset.mockClear();
    api.previewDashboardPreset.mockResolvedValue(preview({ target_revision: 5 }));
    renderStep(['a', 'b'], { id: 'd1', revision: 3 });
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Apply' }));
    await waitFor(() => expect(api.applyDashboardPreset).toHaveBeenCalledTimes(1));
    expect(api.applyDashboardPreset.mock.calls[0][1]).toMatchObject({ mode: 'append', expected_revision: 5 });
  });

  it('shows a generic failure and keeps Apply enabled on an unknown 409', async () => {
    api.applyDashboardPreset.mockRejectedValueOnce(new ApiError(409, 'Mystery', { code: 'mystery_conflict' }));
    renderStep(['a', 'b']);
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Apply' }));
    expect(await screen.findByText('Could not create the gadgets. Try again.')).toBeTruthy();
    expect((screen.getByRole('button', { name: 'Apply' }) as HTMLButtonElement).disabled).toBe(false);
    expect(api.previewDashboardPreset).toHaveBeenCalledTimes(1);
  });

  it('re-previews after 409 preview_changed', async () => {
    api.applyDashboardPreset.mockRejectedValueOnce(new ApiError(409, 'preview_changed', { code: 'preview_changed' }));
    renderStep(['a', 'b']);
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Apply' }));
    expect(await screen.findByText('The gadget plan changed since it was previewed. Preview again before applying.')).toBeTruthy();
    await userEvent.click(screen.getByRole('button', { name: 'Preview again' }));
    await waitFor(() => expect(api.previewDashboardPreset).toHaveBeenCalledTimes(2));
  });

  it('hides the target choice and apply when the create checkbox is off', async () => {
    renderStep(['a', 'b'], { id: 'd1', revision: 3 });
    await userEvent.click(screen.getByRole('checkbox', { name: 'Create gadgets' }));
    expect(screen.queryByRole('button', { name: 'Preview' })).toBeNull();
    expect(screen.queryByRole('radio', { name: 'Current dashboard' })).toBeNull();
  });
});
