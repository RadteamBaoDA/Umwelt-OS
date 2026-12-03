import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { NextIntlClientProvider } from 'next-intl';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { getCatalog } from '@locales';
import { SharedSettingsFields } from './shared-settings-fields';
import type { SharedSettings } from './starter-packs';

/** Renders the shared-settings block with a fixed value; the field owns its raw text, so the parent value is not re-applied. */
function renderFields(onChange: (next: SharedSettings) => void) {
  return render(
    <NextIntlClientProvider locale="en-US" messages={{ sources: getCatalog('en-us', 'sources') }}>
      <SharedSettingsFields value={{}} onChange={onChange} />
    </NextIntlClientProvider>,
  );
}

describe('SharedSettingsFields AI switches', () => {
  afterEach(() => cleanup());

  it('renders both AI switches as mixed with the hint while untouched', () => {
    renderFields(vi.fn());
    expect(screen.getByRole('checkbox', { name: 'Knowledge graph' }).getAttribute('aria-checked')).toBe('mixed');
    expect(screen.getByRole('checkbox', { name: 'Search index (RAG)' }).getAttribute('aria-checked')).toBe('mixed');
    expect(screen.getByText('Untouched switches use the default for each source type.')).toBeTruthy();
  });
});

describe('SharedSettingsFields numeric inputs', () => {
  afterEach(() => cleanup());

  it('keeps an out-of-range number as typed, publishes no value and marks the field invalid', () => {
    const onChange = vi.fn();
    renderFields(onChange);
    const input = screen.getByLabelText('Max items') as HTMLInputElement;
    fireEvent.change(input, { target: { value: '150' } });
    expect(input.value).toBe('150');
    expect(input.getAttribute('aria-invalid')).toBe('true');
    expect(onChange.mock.lastCall?.[0].max_items).toBeUndefined();
  });

  it('keeps a leading zero while typing and publishes the number once it is valid', () => {
    const onChange = vi.fn();
    renderFields(onChange);
    const input = screen.getByLabelText('Max items') as HTMLInputElement;
    fireEvent.change(input, { target: { value: '0' } });
    expect(input.value).toBe('0');
    expect(input.getAttribute('aria-invalid')).toBe('true');
    fireEvent.change(input, { target: { value: '15' } });
    expect(input.value).toBe('15');
    expect(input.getAttribute('aria-invalid')).toBe('false');
    expect(onChange.mock.lastCall?.[0].max_items).toBe(15);
  });
});
