import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { NextIntlClientProvider } from 'next-intl';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { getCatalog } from '@locales';

import type { Dashboard, DashboardPlacement } from './api';

const nav = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock('next/navigation', () => ({
  useRouter: () => nav,
  usePathname: () => '/dashboard/d1',
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('next/link', () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href}>{children}</a>,
}));
vi.mock('@/core/query-provider', () => ({ useDisplayPreferences: () => ({ locale: 'en-us', timezone: 'UTC' }) }));
vi.mock('@/core/app-shell/workspace-shell', () => ({ useWorkspaceSession: () => ({ csrfToken: 'csrf' }) }));
vi.mock('@/core/workspace-context', () => ({ useWorkspace: () => ({ isOwner: true, isAdminViewer: false }) }));
vi.mock('@/core/guarded-navigation', () => ({
  useGuardedNavigation: () => ({ registerLeaveGuard: () => () => undefined, continueNavigation: vi.fn() }),
}));
vi.mock('@/modules/sources', () => ({
  listAllSources: () => Promise.resolve({ items: [{ id: 's' }] }),
  sourceKeys: { list: ['sources', 'list'], listAll: ['sources', 'list', 'all'] },
  StarterPackWizard: () => null,
}));
vi.mock('@/modules/news', () => ({ TopicSettings: () => null }));
vi.mock('@/modules/settings', () => ({ HighlightRuleEditor: () => null }));
vi.mock('./today-header', () => ({ TodayHeader: () => <p>today-greeting</p> }));
vi.mock('./freshness-strip', () => ({ FreshnessStrip: () => null }));
vi.mock('./first-run-setup', () => ({ FirstRunSetup: () => <p>first-run</p> }));
vi.mock('./preset-picker', () => ({ PresetPicker: () => null }));
vi.mock('./gadget-settings', () => ({ GadgetSettings: () => null }));

const api = vi.hoisted(() => ({ listDashboards: vi.fn(), getDashboard: vi.fn(), replaceDashboardLayout: vi.fn() }));
vi.mock('./api', async (original) => ({ ...(await original<typeof import('./api')>()), ...api }));

/** Stub grid: exposes the placements it receives and lets the test move gadget `a` (layout change). */
vi.mock('./dashboard-grid', async (original) => ({
  ...(await original<typeof import('./dashboard-grid')>()),
  DashboardGrid: (props: { placements: DashboardPlacement[]; onLayoutChange: (next: DashboardPlacement[]) => void }) => (
    <div>
      <p data-testid="grid">{props.placements.map((p) => `${p.instance_id}@${p.x},${p.y}`).join('|')}</p>
      <button type="button" onClick={() => props.onLayoutChange(props.placements.map((p) => (p.instance_id === 'a' ? { ...p, x: 8 } : p)))}>
        move-a
      </button>
    </div>
  ),
}));
/** Stub editor: exposes dirty/undo/redo state and the save/undo/redo/cancel callbacks. */
vi.mock('./layout-editor', () => ({
  LayoutEditor: (props: {
    isDirty: boolean;
    canUndo: boolean;
    canRedo: boolean;
    dirtyModalOpen: boolean;
    saveError: string | null;
    onSave: () => void;
    onUndo: () => void;
    onRedo: () => void;
    onCancel: () => void;
    onDirtyModalResolution: (action: 'save' | 'discard' | 'stay') => void;
  }) => (
    <div>
      <p data-testid="editor">{`dirty=${props.isDirty} undo=${props.canUndo} redo=${props.canRedo} modal=${props.dirtyModalOpen} err=${props.saveError ?? ''}`}</p>
      <button type="button" onClick={props.onSave}>
        save
      </button>
      <button type="button" onClick={props.onUndo}>
        undo
      </button>
      <button type="button" onClick={props.onRedo}>
        redo
      </button>
      <button type="button" onClick={props.onCancel}>
        cancel
      </button>
      <button type="button" onClick={() => props.onDirtyModalResolution('discard')}>
        discard
      </button>
      <button type="button" onClick={() => props.onDirtyModalResolution('stay')}>
        stay
      </button>
    </div>
  ),
}));

import { DashboardHeader } from './dashboard-header';
import { DashboardPage } from './dashboard-page';

/** Builds a gadget instance of an unregistered-minimum renderer (4x3 minimum). */
const instance = (id: string) => ({
  id,
  group_id: 'g',
  definition_id: `def-${id}`,
  title: null,
  position: 0,
  definition: { renderer: 'unknown_renderer', source_ids: [] },
});
const rect = (id: string, x: number, y: number): DashboardPlacement => ({ instance_id: id, x, y, w: 4, h: 3 });
/** Builds a two-gadget dashboard fixture. */
const dashboard = (): Dashboard =>
  ({
    id: 'd1',
    name: 'Overview',
    revision: 3,
    groups: [{ id: 'g', dashboard_id: 'd1', name: 'Overview', position: 0, is_overview: true }],
    instances: [instance('a'), instance('b')],
    layouts: {
      desktop: { columns: 20, items: [rect('a', 0, 0), rect('b', 4, 0)] },
      mobile: {
        columns: 8,
        items: [
          { ...rect('a', 0, 0), w: 8 },
          { ...rect('b', 0, 3), w: 8 },
        ],
      },
    },
  }) as unknown as Dashboard;

/** Renders the page with providers. */
const renderPage = () =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <NextIntlClientProvider
        locale="en-US"
        messages={{
          dashboard: getCatalog('en-us', 'dashboard'),
          uiSweep: getCatalog('en-us', 'uiSweep'),
          translations: getCatalog('en-us', 'translations'),
        }}
      >
        <DashboardPage dashboardId="d1" />
      </NextIntlClientProvider>
    </QueryClientProvider>,
  );

beforeEach(() => {
  Object.values(api).forEach((mock) => mock.mockReset());
  nav.push.mockReset();
  nav.replace.mockReset();
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  })) as unknown as typeof window.matchMedia;
  api.listDashboards.mockResolvedValue([{ id: 'd1', name: 'Overview', revision: 3 }]);
  api.getDashboard.mockResolvedValue(dashboard());
});

describe('DashboardPage layout session', () => {
  it('renders the dashboard name and its desktop placements once loaded', async () => {
    renderPage();
    expect(await screen.findByTestId('grid')).toHaveTextContent('a@0,0|b@4,0');
    expect(screen.getByRole('button', { name: getCatalog('en-us', 'dashboard').switchDashboard })).toHaveTextContent('Overview');
    expect(document.querySelector('[data-dashboard-ready="true"]')).not.toBeNull();
  });

  it('tracks dirty state, undo and redo while editing', async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId('grid');
    await user.click(screen.getByRole('button', { name: getCatalog('en-us', 'dashboard').toggleEdit }));
    expect(screen.getByTestId('editor')).toHaveTextContent('dirty=false undo=false redo=false');
    await user.click(screen.getByText('move-a'));
    expect(screen.getByTestId('grid')).toHaveTextContent('a@8,0|b@4,0');
    expect(screen.getByTestId('editor')).toHaveTextContent('dirty=true undo=true redo=false');
    await user.click(screen.getByText('undo'));
    expect(screen.getByTestId('grid')).toHaveTextContent('a@0,0|b@4,0');
    expect(screen.getByTestId('editor')).toHaveTextContent('dirty=false undo=false redo=true');
    await user.click(screen.getByText('redo'));
    expect(screen.getByTestId('editor')).toHaveTextContent('dirty=true');
  });

  it('disables bulk add and presets while layout edits are unsaved, and re-enables them once clean', async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId('grid');
    await user.click(screen.getByRole('button', { name: getCatalog('en-us', 'dashboard').toggleEdit }));
    await user.click(screen.getByText('move-a'));
    await user.click(screen.getByRole('button', { name: 'More dashboard actions' }));
    expect(screen.getByRole('menuitem', { name: 'Bulk add' })).toHaveAttribute('aria-disabled', 'true');
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('button', { name: getCatalog('en-us', 'dashboard').switchDashboard }));
    expect(screen.getAllByRole('menuitem').at(-1)).toHaveTextContent('Presets');
    expect(screen.getAllByRole('menuitem').at(-1)).toHaveAttribute('aria-disabled', 'true');
    await user.keyboard('{Escape}');
    await user.click(screen.getByText('undo'));
    await user.click(screen.getByRole('button', { name: 'More dashboard actions' }));
    expect(screen.getByRole('menuitem', { name: 'Bulk add' })).not.toHaveAttribute('aria-disabled', 'true');
  });

  it('saves the captured desktop snapshot with the base revision and rebaselines on success', async () => {
    const user = userEvent.setup();
    const saved = dashboard();
    saved.revision = 4;
    saved.layouts.desktop.items = [rect('a', 8, 0), rect('b', 4, 0)];
    api.replaceDashboardLayout.mockResolvedValue(saved);
    renderPage();
    await screen.findByTestId('grid');
    await user.click(screen.getByRole('button', { name: getCatalog('en-us', 'dashboard').toggleEdit }));
    await user.click(screen.getByText('move-a'));
    await user.click(screen.getByText('save'));
    await waitFor(() => expect(api.replaceDashboardLayout).toHaveBeenCalledTimes(1));
    expect(api.replaceDashboardLayout).toHaveBeenCalledWith(
      'd1',
      { expected_revision: 3, breakpoint: 'desktop', columns: 20, items: [rect('a', 8, 0), rect('b', 4, 0)] },
      'csrf',
    );
    await waitFor(() => expect(screen.getByTestId('editor')).toHaveTextContent('dirty=false'));
  });

  it('keeps the draft and shows the error when saving fails', async () => {
    const user = userEvent.setup();
    api.replaceDashboardLayout.mockRejectedValue(new Error('conflict'));
    renderPage();
    await screen.findByTestId('grid');
    await user.click(screen.getByRole('button', { name: getCatalog('en-us', 'dashboard').toggleEdit }));
    await user.click(screen.getByText('move-a'));
    await user.click(screen.getByText('save'));
    await waitFor(() => expect(screen.getByTestId('editor')).toHaveTextContent('err=conflict'));
    expect(screen.getByTestId('editor')).toHaveTextContent('dirty=true');
    expect(screen.getByTestId('grid')).toHaveTextContent('a@8,0|b@4,0');
  });

  it('asks before leaving a dirty edit and discards back to the saved layout', async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId('grid');
    await user.click(screen.getByRole('button', { name: getCatalog('en-us', 'dashboard').toggleEdit }));
    await user.click(screen.getByText('move-a'));
    await user.click(screen.getByText('cancel'));
    expect(screen.getByTestId('editor')).toHaveTextContent('modal=true');
    await user.click(screen.getByText('stay'));
    expect(screen.getByTestId('editor')).toHaveTextContent('modal=false');
    await user.click(screen.getByText('cancel'));
    await user.click(screen.getByText('discard'));
    await waitFor(() => expect(screen.queryByTestId('editor')).toBeNull());
    expect(screen.getByTestId('grid')).toHaveTextContent('a@0,0|b@4,0');
  });

  it('leaves edit mode immediately when nothing changed', async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId('grid');
    await user.click(screen.getByRole('button', { name: getCatalog('en-us', 'dashboard').toggleEdit }));
    await user.click(screen.getByText('cancel'));
    expect(screen.queryByTestId('editor')).toBeNull();
  });
});

describe('DashboardPage header greeting', () => {
  it('renders the today greeting once, under the title, on the overview', async () => {
    renderPage();
    await screen.findByTestId('grid');
    expect(screen.getAllByText('today-greeting')).toHaveLength(1);
    const title = screen.getByRole('heading', { level: 1 });
    expect(title.parentElement).toContainElement(screen.getByText('today-greeting'));
  });
});

describe('DashboardHeader summary placement', () => {
  const summary = 'Updated 5 minutes ago';
  /** Renders the header with a summary and no actions (admin viewer hides the edit and manage buttons). */
  const renderHeader = () =>
    render(
      <NextIntlClientProvider locale="en-US" messages={{ dashboard: getCatalog('en-us', 'dashboard') }}>
        <DashboardHeader
          dashboards={[]}
          activeDashboard={null}
          selectedDashboardId={null}
          layoutOperationPending={false}
          isAdminViewer
          isOwner={false}
          isEditMode={false}
          canEditLayout={false}
          summary={summary}
          onSwitch={() => undefined}
          onCreate={() => undefined}
          onRename={() => undefined}
          onDelete={() => undefined}
          onOpenPresets={() => undefined}
          onToggleEdit={() => undefined}
          onAddGadget={() => undefined}
          onOpenManagement={() => undefined}
        />
      </NextIntlClientProvider>,
    );

  afterEach(() => {
    document.getElementById('statusline-info')?.remove();
  });

  it('offers the header Add gadget shortcut only to editors outside edit mode and fires its handler', () => {
    const onAddGadget = vi.fn();
    const header = (over: Record<string, unknown>) => (
      <NextIntlClientProvider locale="en-US" messages={{ dashboard: getCatalog('en-us', 'dashboard') }}>
        <DashboardHeader
          dashboards={[]}
          activeDashboard={null}
          selectedDashboardId={null}
          layoutOperationPending={false}
          isAdminViewer={false}
          isOwner={false}
          isEditMode={false}
          canEditLayout
          summary={null}
          onSwitch={() => undefined}
          onCreate={() => undefined}
          onRename={() => undefined}
          onDelete={() => undefined}
          onOpenPresets={() => undefined}
          onToggleEdit={() => undefined}
          onAddGadget={onAddGadget}
          onOpenManagement={() => undefined}
          {...over}
        />
      </NextIntlClientProvider>
    );
    const { rerender } = render(header({}));
    screen.getByRole('button', { name: 'Add gadget' }).click();
    expect(onAddGadget).toHaveBeenCalledTimes(1);
    rerender(header({ isEditMode: true }));
    expect(screen.queryByRole('button', { name: 'Add gadget' })).toBeNull();
    rerender(header({ canEditLayout: false }));
    expect(screen.queryByRole('button', { name: 'Add gadget' })).toBeNull();
  });

  it('falls back to an inline paragraph when the statusline slot is missing', () => {
    renderHeader();
    expect(screen.getByText(summary).tagName).toBe('P');
  });

  it('portals the summary into the statusline slot when it exists', async () => {
    const slot = document.createElement('span');
    slot.id = 'statusline-info';
    document.body.append(slot);
    renderHeader();
    await waitFor(() => expect(slot).toHaveTextContent(summary));
    expect(screen.queryByText(summary, { selector: 'p' })).toBeNull();
  });
});
