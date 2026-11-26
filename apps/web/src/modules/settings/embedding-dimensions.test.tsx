import { describe, expect, it } from 'vitest';
import { embeddingSpaceChanged } from './embedding-dimensions';
import type { Mapping } from './models-section';

const saved: Mapping = {
  model: 'nomic',
  version: null,
  destination: 'remote',
  provider_id: 'ol',
  dimensions: 768,
  requested_dimensions: null,
};

describe('embeddingSpaceChanged', () => {
  it('is false when the embedding mapping is unchanged', () => {
    expect(embeddingSpaceChanged(saved, { ...saved })).toBe(false);
  });

  it('is true when the embedding model changes', () => {
    expect(embeddingSpaceChanged(saved, { ...saved, model: 'bge' })).toBe(true);
  });

  it('is true when the provider or version changes', () => {
    expect(embeddingSpaceChanged(saved, { ...saved, provider_id: 'other' })).toBe(true);
    expect(embeddingSpaceChanged(saved, { ...saved, version: 'v2' })).toBe(true);
  });

  it('is true when the vector size or the requested size changes', () => {
    expect(embeddingSpaceChanged(saved, { ...saved, dimensions: 256, requested_dimensions: 256 })).toBe(true);
    expect(embeddingSpaceChanged(saved, { ...saved, requested_dimensions: 512 })).toBe(true);
  });

  it('is false on a first-time choice when nothing was saved yet', () => {
    expect(embeddingSpaceChanged(undefined, saved)).toBe(false);
    expect(embeddingSpaceChanged({ ...saved, model: '' }, saved)).toBe(false);
  });
});
