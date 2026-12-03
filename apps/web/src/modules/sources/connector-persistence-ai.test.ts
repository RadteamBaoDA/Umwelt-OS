import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({
  createConnectorSource: vi.fn(),
  updateSourceAiOptions: vi.fn(),
}));
vi.mock('./api', async (original) => ({ ...(await original<typeof import('./api')>()), ...api }));

import { ensureSource } from './connector-persistence';
import type { EditorContext } from './connector-editor-context';

type Flags = Partial<{ graph_enabled: boolean; rag_index_enabled: boolean }>;

/** Builds the minimal editor context `ensureSource` reads; `sourceId` empty means a new draft. */
function ctxFor(sourceId: string, aiOptions: Flags, stored: Flags) {
  const draft = {
    sourceId,
    name: 'x',
    provider: 'rss',
    aiOptions,
    setAiOptions: vi.fn(),
    storedAiOptionsRef: { current: stored },
    sourceGenerationRef: { current: 0 },
    setSourceGeneration: vi.fn(),
    setSourceId: vi.fn(),
    setNotice: vi.fn(),
  };
  const ctx = {
    draft,
    currentEntry: { source_type: 'rss' },
    csrfToken: 'c',
    t: (k: string) => k,
    onChanged: vi.fn(),
    requests: { requestIsCurrent: () => true },
  } as unknown as EditorContext;
  return { ctx, draft };
}
const token = { controller: new AbortController() } as never;

beforeEach(() => {
  api.createConnectorSource.mockReset().mockResolvedValue({ id: 's1', generation: 1 });
  api.updateSourceAiOptions.mockReset().mockResolvedValue({});
});

describe('ensureSource AI switches', () => {
  it('sends neither flag on create when the owner touched no switch', async () => {
    const { ctx } = ctxFor('', {}, {});
    await ensureSource(ctx, token);
    expect(api.createConnectorSource.mock.calls[0][5]).toEqual({});
  });

  it('sends only the unticked RAG switch on create', async () => {
    const { ctx } = ctxFor('', { rag_index_enabled: false }, {});
    await ensureSource(ctx, token);
    expect(api.createConnectorSource.mock.calls[0][5]).toEqual({ rag_index_enabled: false });
  });

  it('updates an existing source only with the flags that changed', async () => {
    const both = { graph_enabled: true, rag_index_enabled: true };
    const { ctx, draft } = ctxFor('s1', { ...both, rag_index_enabled: false }, both);
    await ensureSource(ctx, token);
    expect(api.updateSourceAiOptions).toHaveBeenCalledWith('s1', { rag_index_enabled: false }, 'c', expect.anything());
    expect(draft.storedAiOptionsRef.current.rag_index_enabled).toBe(false);
  });

  it('does not update an existing source whose flags are unchanged', async () => {
    const both = { graph_enabled: true, rag_index_enabled: true };
    const { ctx } = ctxFor('s1', both, both);
    await ensureSource(ctx, token);
    expect(api.updateSourceAiOptions).not.toHaveBeenCalled();
  });

  it('adopts the stored flags from the create response so later edits patch only real changes', async () => {
    const stored = { graph_enabled: false, rag_index_enabled: false };
    api.createConnectorSource.mockResolvedValue({ id: 's1', generation: 1, ...stored });
    const { ctx, draft } = ctxFor('', {}, {});
    await ensureSource(ctx, token);
    expect(draft.setAiOptions).toHaveBeenCalledWith(stored);
    expect(draft.storedAiOptionsRef.current).toEqual(stored);

    const baseline = draft.storedAiOptionsRef.current;
    const same = ctxFor('s1', { rag_index_enabled: false }, baseline);
    await ensureSource(same.ctx, token);
    expect(api.updateSourceAiOptions).not.toHaveBeenCalled();

    const graphOn = ctxFor('s1', { ...stored, graph_enabled: true }, baseline);
    await ensureSource(graphOn.ctx, token);
    expect(api.updateSourceAiOptions).toHaveBeenCalledWith('s1', { graph_enabled: true }, 'c', expect.anything());
  });
});
