'use client';

import { useId } from 'react';
import { useTranslations } from 'next-intl';
import { Checkbox } from '@/components/ui/checkbox';
import { Label } from '@/components/ui/label';
import type { SourceAiOptions } from './api';

export type SourceAiSwitchesProps = {
  /** Flags the owner has explicitly set; an absent key means untouched. */
  value: Partial<SourceAiOptions>;
  /** What an untouched flag resolves to. Omit when it varies per source (bulk add). */
  defaults?: SourceAiOptions;
  /** Called with only the flag that changed. */
  onChange: (patch: Partial<SourceAiOptions>) => void;
  disabled?: boolean;
};

/**
 * The knowledge-graph and RAG-index switches for a source. Each checkbox shows the owner's explicit value, else the
 * `defaults` value, else a mixed state. A mixed checkbox means "untouched, default varies per source": the hint explains
 * that, and only shown when `defaults` is omitted and at least one flag is untouched. Clicking a mixed checkbox sets it
 * to checked; otherwise it toggles. Only the changed flag is reported, so callers never overwrite the other flag.
 *
 * @param props.value Flags the owner has set; absent keys are untouched.
 * @param props.defaults Resolved defaults for untouched flags, or undefined for the mixed bulk-add view.
 * @param props.onChange Receives a patch holding only the flag that changed.
 * @param props.disabled Disables both checkboxes while the form is locked.
 * @returns Two labelled checkboxes (graph, then RAG) and the optional hint paragraph.
 */
export function SourceAiSwitches({ value, defaults, onChange, disabled }: SourceAiSwitchesProps) {
  const t = useTranslations('sources');
  const ids = { graph: useId(), rag: useId() };
  const graph = value.graph_enabled ?? defaults?.graph_enabled ?? 'indeterminate';
  const rag = value.rag_index_enabled ?? defaults?.rag_index_enabled ?? 'indeterminate';
  const showHint = defaults === undefined && (value.graph_enabled === undefined || value.rag_index_enabled === undefined);
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap gap-4">
        <div className="flex items-center gap-2">
          <Checkbox
            id={ids.graph}
            disabled={disabled}
            checked={graph}
            onCheckedChange={(next) => onChange({ graph_enabled: next === true })}
          />
          <Label htmlFor={ids.graph}>{t('starter.sharedGraph')}</Label>
        </div>
        <div className="flex items-center gap-2">
          <Checkbox
            id={ids.rag}
            disabled={disabled}
            checked={rag}
            onCheckedChange={(next) => onChange({ rag_index_enabled: next === true })}
          />
          <Label htmlFor={ids.rag}>{t('starter.sharedRag')}</Label>
        </div>
      </div>
      {showHint && <p className="m-0 text-sm text-muted-foreground">{t('sharedSettings.aiDefaultHint')}</p>}
    </div>
  );
}
