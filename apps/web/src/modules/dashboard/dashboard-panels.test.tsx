import { render, screen } from '@testing-library/react';
import { NextIntlClientProvider } from 'next-intl';
import { describe, expect, it, vi } from 'vitest';
import { Tabs } from '@/components/ui/tabs';
import { getCatalog } from '@locales';
import type { DashboardGroup } from './api';
import { DashboardEmptyState, GroupTabs } from './dashboard-panels';

const group = (id: string, name: string, position: number): DashboardGroup =>
  ({ id, name, position, is_overview: false }) as DashboardGroup;

describe('GroupTabs', () => {
  it('marks only updated groups with an accessible "Updated" label', () => {
    render(
      <NextIntlClientProvider locale="en-US" messages={{ dashboard: getCatalog('en-us', 'dashboard') }}>
        <Tabs value="a">
          <GroupTabs
            groups={[group('a', 'News', 0), group('b', 'Work', 1)]}
            onAdd={() => undefined}
            canAdd={false}
            updatedGroupIds={new Set(['b'])}
          />
        </Tabs>
      </NextIntlClientProvider>,
    );
    expect(screen.getAllByText('Updated')).toHaveLength(1);
    expect(screen.getByRole('tab', { name: /Work/ })).toHaveTextContent('Updated');
    expect(screen.getByRole('tab', { name: /News/ })).not.toHaveTextContent('Updated');
  });
});

describe('DashboardEmptyState', () => {
  const dirtyTitle = getCatalog('en-us', 'dashboard').dirtyWarning.title;
  const renderEmpty = (presetsLocked: boolean, variant: 'none' | 'empty') =>
    render(
      <NextIntlClientProvider locale="en-US" messages={{ dashboard: getCatalog('en-us', 'dashboard') }}>
        <DashboardEmptyState
          variant={variant}
          isAdminViewer={false}
          canEditLayout
          presetsLocked={presetsLocked}
          onOpenPresets={vi.fn()}
          onCreateDashboard={vi.fn()}
          onStartEmpty={vi.fn()}
        />
      </NextIntlClientProvider>,
    );

  it('disables the preset buttons with the unsaved-changes tooltip while the layout is dirty', () => {
    renderEmpty(true, 'none');
    const presets = screen.getByRole('button', { name: /Presets/ });
    expect(presets).toBeDisabled();
    expect(presets).toHaveAttribute('title', dirtyTitle);
    expect(screen.getByRole('button', { name: /Create/ })).toBeEnabled();
  });

  it('disables choose-preset on a non-empty dashboard while the layout is dirty and enables it when clean', () => {
    const { unmount } = renderEmpty(true, 'empty');
    expect(screen.getByRole('button', { name: /Choose preset/ })).toBeDisabled();
    unmount();
    renderEmpty(false, 'empty');
    expect(screen.getByRole('button', { name: /Choose preset/ })).toBeEnabled();
    expect(screen.getByRole('button', { name: /Choose preset/ })).not.toHaveAttribute('title');
  });
});
