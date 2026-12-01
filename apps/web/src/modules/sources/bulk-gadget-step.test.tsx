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

const renderStep = (sourceIds: string[], targetDashboard?: { id: string; revision: number }) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <NextIntlClientProvider
        locale="en-US"
        messages={{ sources: getCatalog('en-us', 'sources'), gadgetSettings: getCatalog('en-us', 'gadgetSettings') }}
      >
        <BulkGadgetStep sourceIds={sourceIds} targetDashboard={targetDashboard} onApplied={vi.fn()} />
      </NextIntlClientProvider>
    </QueryClientProvider>,
  );

beforeEach(() => {
  Object.values(api).forEach((mock) => mock.mockReset());
  api.previewDashboardPreset.mockResolvedValue(preview());
  api.applyDashboardPreset.mockResolvedValue({ id: 'd1' });
});
afterEach(() => cleanup());

describe('BulkGadgetStep', () => {
  it('previews with auto ids and appends to current dashboard', async () => {
    renderStep(['a', 'b'], { id: 'd1', revision: 3 });
    expect((screen.getByRole('radio', { name: 'Current dashboard' }) as HTMLElement).getAttribute('aria-checked')).toBe('true');
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await waitFor(() => expect(api.previewDashboardPreset).toHaveBeenCalledTimes(1));
    expect(api.previewDashboardPreset).toHaveBeenCalledWith('auto', { auto_source_ids: ['a', 'b'], target_dashboard_id: 'd1' }, 'c');
    await userEvent.click(await screen.findByRole('button', { name: 'Apply' }));
    await waitFor(() => expect(api.applyDashboardPreset).toHaveBeenCalledTimes(1));
    expect(api.applyDashboardPreset).toHaveBeenCalledWith(
      'auto',
      expect.objectContaining({
        auto_source_ids: ['a', 'b'],
        target_dashboard_id: 'd1',
        mode: 'append',
        expected_revision: 3,
        preview_fingerprint: 'f'.repeat(64),
      }),
      'c',
    );
  });

  it('creates new dashboard without target', async () => {
    renderStep(['a', 'b']);
    expect(screen.queryByRole('radio', { name: 'Current dashboard' })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await waitFor(() =>
      expect(api.previewDashboardPreset).toHaveBeenCalledWith('auto', { auto_source_ids: ['a', 'b'], target_dashboard_id: null }, 'c'),
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Apply' }));
    await waitFor(() => expect(api.applyDashboardPreset).toHaveBeenCalledTimes(1));
    expect(api.applyDashboardPreset.mock.calls[0][1]).toMatchObject({ mode: 'create', target_dashboard_id: null, expected_revision: null });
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

  it('shows limit error and disables Apply on instance_limit', async () => {
    api.applyDashboardPreset.mockRejectedValueOnce(new ApiError(409, 'instance_limit', { code: 'instance_limit' }));
    renderStep(['a', 'b']);
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Apply' }));
    expect(await screen.findByText('This dashboard has reached its gadget limit. Remove gadgets or choose a new dashboard.')).toBeTruthy();
    expect((screen.getByRole('button', { name: 'Apply' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('hides the target choice and apply when the create checkbox is off', async () => {
    renderStep(['a', 'b'], { id: 'd1', revision: 3 });
    await userEvent.click(screen.getByRole('checkbox', { name: 'Create gadgets' }));
    expect(screen.queryByRole('button', { name: 'Preview' })).toBeNull();
    expect(screen.queryByRole('radio', { name: 'Current dashboard' })).toBeNull();
  });
});
