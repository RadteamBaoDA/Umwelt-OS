'use client';

import { useTranslations } from 'next-intl';
import { useState } from 'react';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import type { SharedSettings } from './starter-packs';

/** Interval choices the server accepts for a source schedule, in minutes. */
const INTERVALS = [15, 30, 60, 360, 1440] as const;
/** Upper bound on a keyword list; extra terms are dropped rather than rejected. */
const MAX_TERMS = 20;

/**
 * True when at least one shared field carries a value, so the wizard has something to apply to a row. Empty keyword lists
 * and unset fields do not count.
 *
 * @param shared Shared settings from a template or the owner's edits.
 * @returns Whether any field would be sent.
 */
export function hasSharedSettings(shared: SharedSettings): boolean {
  return Object.values(shared).some((value) => value !== undefined && !(Array.isArray(value) && value.length === 0));
}

/**
 * Parses a comma-separated keyword field into trimmed, non-empty terms, capped at `MAX_TERMS`.
 *
 * @param raw The text as typed.
 * @returns The terms, or undefined when none remain so the field is left unset.
 */
function parseTerms(raw: string): string[] | undefined {
  const terms = raw
    .split(',')
    .map((term) => term.trim())
    .filter(Boolean)
    .slice(0, MAX_TERMS);
  return terms.length > 0 ? terms : undefined;
}

/**
 * True when a numeric field holds text that is not an accepted value, so the input is flagged invalid. Blank text is not
 * flagged: it means "use the server default".
 *
 * @param raw The text as typed.
 * @param min Smallest accepted value (inclusive).
 * @param max Largest accepted value (inclusive).
 * @returns Whether the text is non-empty and outside the accepted values.
 */
function isOutOfRange(raw: string, min: number, max: number): boolean {
  return raw.trim() !== '' && boundedInt(raw, min, max) === undefined;
}

/**
 * Parses an integer field. Blank, non-integer or out-of-range input yields undefined so the server default applies
 * instead of sending a value the server would reject.
 *
 * @param raw The text as typed.
 * @param min Smallest accepted value (inclusive).
 * @param max Largest accepted value (inclusive).
 * @returns The integer, or undefined when the input is not a valid value in range.
 */
function boundedInt(raw: string, min: number, max: number): number | undefined {
  const parsed = Number(raw);
  return raw.trim() !== '' && Number.isInteger(parsed) && parsed >= min && parsed <= max ? parsed : undefined;
}

/**
 * Integer input for a shared field. It keeps the typed text locally so a partly typed value (a leading zero, an out-of-range
 * number) stays visible, publishes the parsed value on each edit (undefined while invalid) and flags out-of-range text with
 * `aria-invalid`. The text is seeded from `value` on mount only; the parent keys the block by template to reset it.
 *
 * @param props.id DOM id of the input, matched by its label.
 * @param props.value Published value, used to seed the text.
 * @param props.min Smallest accepted value (inclusive).
 * @param props.max Largest accepted value (inclusive).
 * @param props.onValue Receives the parsed value, undefined while the text is blank or out of range.
 */
function BoundedNumberInput({
  id,
  value,
  min,
  max,
  onValue,
}: {
  id: string;
  value: number | undefined;
  min: number;
  max: number;
  onValue: (parsed: number | undefined) => void;
}) {
  const [text, setText] = useState(value?.toString() ?? '');
  return (
    <Input
      id={id}
      type="number"
      min={min}
      max={max}
      value={text}
      aria-invalid={isOutOfRange(text, min, max)}
      onChange={(event) => {
        setText(event.target.value);
        onValue(boundedInt(event.target.value, min, max));
      }}
    />
  );
}

/**
 * Shared-settings block of the bulk-add wizard: schedule interval, max items, include and exclude keywords, max age in
 * days, and the graph and RAG flags. Every field is optional and an unset field is left out of the create request.
 * Keyword and numeric fields keep their raw text locally, so a partly typed value (a trailing comma, a leading zero, an
 * out-of-range number) stays visible. The parsed value is published on each edit, undefined while the text is invalid. The parent should key this component by template so a template switch also resets the typed keyword text.
 *
 * @param value Current shared settings.
 * @param onChange Receives the complete next settings object on every field edit (never on mount).
 */
export function SharedSettingsFields({ value, onChange }: { value: SharedSettings; onChange: (next: SharedSettings) => void }) {
  const t = useTranslations('sources');
  const [include, setInclude] = useState((value.include_keywords ?? []).join(', '));
  const [exclude, setExclude] = useState((value.exclude_keywords ?? []).join(', '));
  const patch = (next: Partial<SharedSettings>) => onChange({ ...value, ...next });
  return (
    <fieldset className="flex flex-col gap-3 rounded-md border border-border p-3">
      <legend className="px-1 text-sm font-semibold">{t('starter.sharedTitle')}</legend>
      <p className="m-0 text-sm text-muted-foreground">{t('starter.sharedHint')}</p>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="field">
          <Label htmlFor="starter-shared-interval">{t('starter.sharedInterval')}</Label>
          <Select
            value={value.schedule_interval_minutes ? String(value.schedule_interval_minutes) : 'default'}
            onValueChange={(next) => patch({ schedule_interval_minutes: INTERVALS.find((minutes) => String(minutes) === next) })}
          >
            <SelectTrigger id="starter-shared-interval" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="default">{t('starter.sharedDefault')}</SelectItem>
              {INTERVALS.map((minutes) => (
                <SelectItem key={minutes} value={String(minutes)}>
                  {t('starter.everyMinutes', { minutes })}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="field">
          <Label htmlFor="starter-shared-max-items">{t('starter.sharedMaxItems')}</Label>
          <BoundedNumberInput
            id="starter-shared-max-items"
            value={value.max_items}
            min={1}
            max={100}
            onValue={(max_items) => patch({ max_items })}
          />
        </div>
        <div className="field">
          <Label htmlFor="starter-shared-include">{t('starter.sharedInclude')}</Label>
          <Input
            id="starter-shared-include"
            value={include}
            onChange={(event) => {
              setInclude(event.target.value);
              patch({ include_keywords: parseTerms(event.target.value) });
            }}
          />
        </div>
        <div className="field">
          <Label htmlFor="starter-shared-exclude">{t('starter.sharedExclude')}</Label>
          <Input
            id="starter-shared-exclude"
            value={exclude}
            onChange={(event) => {
              setExclude(event.target.value);
              patch({ exclude_keywords: parseTerms(event.target.value) });
            }}
          />
        </div>
        <div className="field">
          <Label htmlFor="starter-shared-max-age">{t('starter.sharedMaxAge')}</Label>
          <BoundedNumberInput
            id="starter-shared-max-age"
            value={value.max_age_days}
            min={1}
            max={365}
            onValue={(max_age_days) => patch({ max_age_days })}
          />
        </div>
      </div>
      <div className="flex flex-wrap gap-4">
        <div className="flex items-center gap-2">
          <Checkbox
            id="starter-shared-graph"
            checked={value.graph_enabled ?? false}
            onCheckedChange={(next) => patch({ graph_enabled: next === true })}
          />
          <Label htmlFor="starter-shared-graph">{t('starter.sharedGraph')}</Label>
        </div>
        <div className="flex items-center gap-2">
          <Checkbox
            id="starter-shared-rag"
            checked={value.rag_index_enabled ?? true}
            onCheckedChange={(next) => patch({ rag_index_enabled: next === true })}
          />
          <Label htmlFor="starter-shared-rag">{t('starter.sharedRag')}</Label>
        </div>
      </div>
    </fieldset>
  );
}
