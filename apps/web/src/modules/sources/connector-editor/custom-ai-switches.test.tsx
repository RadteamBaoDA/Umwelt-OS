import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { NextIntlClientProvider } from 'next-intl';
import { useState } from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { getCatalog } from '@locales';
import type { SourceAiOptions } from '../api';
import type { ConnectorEditorModel } from '../connector-editor-types';
import { CustomAiSwitches } from './schedule-step';

/** Stateful stand-in for the editor model: holds `aiOptions` like the draft hook and records the latest value. */
function Harness({ provider, initial }: { provider: string; initial: Partial<SourceAiOptions> }) {
  const [aiOptions, setAiOptions] = useState(initial);
  const m = { provider, aiOptions, setAiOptions, locked: false } as unknown as ConnectorEditorModel;
  return (
    <NextIntlClientProvider locale="en-US" messages={{ sources: getCatalog('en-us', 'sources') }}>
      <CustomAiSwitches m={m} />
      <output data-testid="flags">{JSON.stringify(aiOptions)}</output>
    </NextIntlClientProvider>
  );
}

const flags = () => screen.getByTestId('flags').textContent;
const graph = () => screen.getByRole('checkbox', { name: 'Knowledge graph' });
const rag = () => screen.getByRole('checkbox', { name: 'Search index (RAG)' });
const HINT = 'Untouched switches use the default for each source type.';

afterEach(() => cleanup());

describe('CustomAiSwitches', () => {
  it('shows a new generic draft with both switches on and nothing set', () => {
    render(<Harness provider="rss" initial={{}} />);
    expect(graph().getAttribute('aria-checked')).toBe('true');
    expect(rag().getAttribute('aria-checked')).toBe('true');
    expect(flags()).toBe('{}');
  });

  it('shows a new non-generic draft as mixed with the hint', () => {
    render(<Harness provider="open_meteo" initial={{}} />);
    expect(graph().getAttribute('aria-checked')).toBe('mixed');
    expect(rag().getAttribute('aria-checked')).toBe('mixed');
    expect(screen.getByText(HINT)).toBeTruthy();
  });

  it('records only the touched switch when RAG is unticked on a generic draft', async () => {
    render(<Harness provider="web" initial={{}} />);
    await userEvent.click(rag());
    expect(flags()).toBe('{"rag_index_enabled":false}');
  });

  it('shows an existing source stored flags without the hint', () => {
    render(<Harness provider="open_meteo" initial={{ graph_enabled: false, rag_index_enabled: true }} />);
    expect(graph().getAttribute('aria-checked')).toBe('false');
    expect(rag().getAttribute('aria-checked')).toBe('true');
    expect(screen.queryByText(HINT)).toBeNull();
  });
});
