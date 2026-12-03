'use client';

import { useTranslations } from 'next-intl';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import { Button } from '@/components/ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { ApiError, apiRequest, csrfHeaders } from '@/core/api';
import type { Mapping } from './models-section';

/** Sizes the provider reported for one embedding model and provider, from the last size check in this session. */
export type EmbeddingSizes = {
  model: string;
  provider_id: string | null;
  /** The model's native (default) vector size. */
  native: number;
  /** Sizes the provider honoured in verification, ascending; a single entry means the size is fixed. */
  options: number[];
};

/** Mapping fields that define the embedding vector space; any change to them invalidates stored vectors. */
const SPACE_KEYS = ['model', 'provider_id', 'version', 'dimensions', 'requested_dimensions'] as const;

/**
 * Reports whether saving would change the embedding vector space, which makes every stored vector incompatible and
 * requires a re-index. A first-time choice (nothing saved yet) is not a change. Missing fields compare as null so
 * a server null and a draft undefined are equal.
 * @param saved The embedding default as persisted, if any.
 * @param draft The embedding default in the form being saved.
 * @returns true when model, provider, version, vector size or requested size differs from the saved default.
 */
export function embeddingSpaceChanged(saved: Mapping | null | undefined, draft: Mapping | null | undefined): boolean {
  if (!saved?.model) return false;
  return SPACE_KEYS.some((key) => (saved[key] ?? null) !== (draft?.[key] ?? null));
}

/**
 * Asks the search module to rebuild the index for the saved embedding default. A 409 means a generation with the
 * same identity already exists or another one is in flight, so it is not an error for the owner; the scheduled
 * reconciler creates the generation later if this request fails.
 * @param csrfToken Session CSRF token for the mutating request.
 * @throws ApiError for any failure other than 409.
 */
export async function requestSearchReindex(csrfToken: string): Promise<void> {
  try {
    await apiRequest<unknown>('/api/v1/search/reindex', { method: 'POST', headers: csrfHeaders(csrfToken) });
  } catch (error) {
    if (!(error instanceof ApiError && error.status === 409)) throw error;
  }
}

type PickerProps = {
  /** Embedding default in the draft; the picker renders nothing without a model. */
  mapping: Mapping | null | undefined;
  /** Size report for this model and provider, or null when it has not been checked in this session. */
  sizes: EmbeddingSizes | null;
  disabled: boolean;
  /** True while a size check runs; Save is blocked meanwhile. */
  checking: boolean;
  /** True when the last verification of a requested size failed. */
  rejected: boolean;
  /** Verifies and selects one size; the native size is selected with the same call. */
  onPick: (size: number) => void;
  /** Re-runs the native size check so the picker can list sizes after a reload. */
  onRecheck: () => void;
};

/**
 * Vector size control under the embedding default. Offers the sizes the provider honoured when there is more than
 * one, states a fixed size when there is exactly one, and otherwise offers a check. Each pick is verified by the
 * draft probe before Save is enabled.
 * @param props See `PickerProps`.
 */
export function EmbeddingDimensionPicker({ mapping, sizes, disabled, checking, rejected, onPick, onRecheck }: PickerProps) {
  const t = useTranslations('aiSettings');
  if (!mapping?.model) return null;
  const current = mapping.requested_dimensions ?? mapping.dimensions ?? null;
  const options = sizes?.options ?? [];
  return (
    <div className="flex flex-col gap-2">
      {options.length > 1 && (
        <>
          <Select
            disabled={disabled || checking}
            value={current == null ? '' : String(current)}
            onValueChange={(next) => onPick(Number(next))}
          >
            <SelectTrigger aria-label={t('embedding.dimensions')}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {options.map((size) => (
                <SelectItem key={size} value={String(size)}>
                  {size === sizes?.native ? t('embedding.dimensionsNative', { dimensions: size }) : String(size)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <p className="text-muted-foreground m-0 text-sm">{t('embedding.dimensionsHelp')}</p>
        </>
      )}
      {sizes && options.length === 1 && (
        <p className="text-muted-foreground m-0 text-sm">{t('embedding.dimensionsFixed', { dimensions: options[0] })}</p>
      )}
      {!sizes && (
        <Button type="button" variant="outline" className="self-start" disabled={disabled || checking} onClick={onRecheck}>
          {t('embedding.dimensionsRecheck')}
        </Button>
      )}
      {rejected && (
        <p className="error m-0 text-sm" role="alert">
          {t('embedding.dimensionsRejected')}
        </p>
      )}
    </div>
  );
}

type ReindexDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Embedding model that will be used to embed every document. */
  model: string;
  /** Vector size the new index is built at. */
  dimensions: number | null;
  /** Called when the owner confirms; saving and the re-index request happen in the caller. */
  onConfirm: () => void;
};

/**
 * Confirmation shown before saving a change to the embedding vector space. It states that content is re-embedded
 * and sent to the provider again, and that the current index keeps serving search until the new one is ready.
 * @param props See `ReindexDialogProps`.
 */
export function ReindexConfirmDialog({ open, onOpenChange, model, dimensions, onConfirm }: ReindexDialogProps) {
  const t = useTranslations('aiSettings');
  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{t('reindex.title')}</AlertDialogTitle>
          <AlertDialogDescription>
            {t('reindex.body', { model, dimensions: dimensions ?? 0 })} {t('reindex.serving')}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>{t('reindex.cancel')}</AlertDialogCancel>
          <AlertDialogAction onClick={onConfirm}>{t('reindex.confirm')}</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
