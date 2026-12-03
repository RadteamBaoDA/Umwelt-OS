import { describe, expect, it } from 'vitest';
import en from '../../../locales/en-us/sources.json';
import vi from '../../../locales/vi-vi/sources.json';
import type { BuiltinSource, ConnectorCatalogEntry } from './api';
import { freePickItems, sharedBuiltinOptions, sharedScopedConfig, STARTER_PACKS } from './starter-packs';

const builtin = (over: Partial<BuiltinSource>): BuiltinSource =>
  ({
    id: 'x',
    label: 'X',
    category: 'news',
    eligibility: 'open',
    terms_url: 'https://e.org',
    terms_checked_on: '2026-11-04',
    attribution: 'x',
    execution: 'supported',
    source_id: null,
    enabled: false,
    data_shapes: ['news'],
    ...over,
  }) as BuiltinSource;

describe('sharedBuiltinOptions', () => {
  it('filters shared options by applicable_options', () => {
    const row = builtin({ applicable_options: ['max_items'] });
    expect(sharedBuiltinOptions({ max_items: 50, include_keywords: ['ai'], graph_enabled: true }, row)).toEqual({
      max_items: 50,
      graph_enabled: true,
    });
  });

  it('clamps shared interval to provider floor', () => {
    const row = builtin({ min_interval_minutes: 60 });
    expect(sharedBuiltinOptions({ schedule_interval_minutes: 15 }, row)).toEqual({ schedule_interval_minutes: 60 });
  });

  it('omits the interval when the shared settings carry none', () => {
    expect(sharedBuiltinOptions({ max_items: 5 }, builtin({ applicable_options: ['max_items'] }))).toEqual({ max_items: 5 });
  });

  it('treats undefined applicable_options as no shared options beyond graph and RAG', () => {
    const row = builtin({});
    expect(sharedBuiltinOptions({ max_items: 50, graph_enabled: false, rag_index_enabled: true }, row)).toEqual({
      graph_enabled: false,
      rag_index_enabled: true,
    });
  });
});

describe('sharedScopedConfig', () => {
  it('scoped config never carries graph or rag', () => {
    const entry = { min_interval_minutes: 30 } as ConnectorCatalogEntry;
    const config = sharedScopedConfig(
      { schedule_interval_minutes: 15, max_items: 20, graph_enabled: true, rag_index_enabled: true },
      entry,
    );
    expect(config).toEqual({ schedule_interval_minutes: 30, max_items: 20 });
    expect(config).not.toHaveProperty('graph_enabled');
    expect(config).not.toHaveProperty('rag_index_enabled');
  });
});

describe('freePickItems', () => {
  it('freePickItems maps every built-in', () => {
    expect(freePickItems([builtin({ id: 'hn_top' }), builtin({ id: 'nvd' })])).toEqual([
      { id: 'hn_top', kind: 'builtin', provider: 'hn_top' },
      { id: 'nvd', kind: 'builtin', provider: 'nvd' },
    ]);
  });
});

describe('starter pack labels', () => {
  it('every template id has en and vi labels', () => {
    for (const pack of STARTER_PACKS) {
      expect(en[pack.labelKey as keyof typeof en], pack.id).toBeTruthy();
      expect(vi[pack.labelKey as keyof typeof vi], pack.id).toBeTruthy();
    }
  });
});
