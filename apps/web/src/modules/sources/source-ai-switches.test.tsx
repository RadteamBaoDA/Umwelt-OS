import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { NextIntlClientProvider } from 'next-intl';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { getCatalog } from '@locales';
import { SourceAiSwitches } from './source-ai-switches';

/** Renders the switches inside the sources message catalog so labels and hint are the real copy. */
function wrap(ui: React.ReactElement) {
  return render(
    <NextIntlClientProvider locale="en-US" messages={{ sources: getCatalog('en-us', 'sources') }}>
      {ui}
    </NextIntlClientProvider>,
  );
}

afterEach(() => cleanup());

describe('SourceAiSwitches', () => {
  it('shows both switches as mixed and the hint when no defaults are given and nothing is set', async () => {
    const onChange = vi.fn();
    wrap(<SourceAiSwitches value={{}} onChange={onChange} />);
    const graph = screen.getByRole('checkbox', { name: 'Knowledge graph' });
    const rag = screen.getByRole('checkbox', { name: 'Search index (RAG)' });
    expect(graph.getAttribute('aria-checked')).toBe('mixed');
    expect(rag.getAttribute('aria-checked')).toBe('mixed');
    expect(screen.getByText('Untouched switches use the default for each source type.')).toBeTruthy();
    await userEvent.click(graph);
    expect(onChange).toHaveBeenCalledWith({ graph_enabled: true });
  });

  it('resolves untouched flags to the given defaults and hides the hint', async () => {
    const onChange = vi.fn();
    wrap(<SourceAiSwitches value={{}} defaults={{ graph_enabled: true, rag_index_enabled: false }} onChange={onChange} />);
    expect(screen.getByRole('checkbox', { name: 'Knowledge graph' }).getAttribute('aria-checked')).toBe('true');
    expect(screen.getByRole('checkbox', { name: 'Search index (RAG)' }).getAttribute('aria-checked')).toBe('false');
    expect(screen.queryByText('Untouched switches use the default for each source type.')).toBeNull();
    await userEvent.click(screen.getByRole('checkbox', { name: 'Search index (RAG)' }));
    expect(onChange).toHaveBeenCalledWith({ rag_index_enabled: true });
  });

  it('lets an explicit value override the default', () => {
    wrap(
      <SourceAiSwitches value={{ graph_enabled: false }} defaults={{ graph_enabled: true, rag_index_enabled: true }} onChange={vi.fn()} />,
    );
    expect(screen.getByRole('checkbox', { name: 'Knowledge graph' }).getAttribute('aria-checked')).toBe('false');
  });
});
