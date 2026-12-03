'use client';

import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslations } from 'next-intl';
import { useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Label } from '@/components/ui/label';
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group';
import { ApiError } from '@/core/api';
import { useWorkspaceSession } from '@/core/app-shell/workspace-shell';
import { templateName } from '@/core/renderer-labels';
import {
  applyDashboardPreset,
  dashboardKeys,
  previewDashboardPreset,
  type PresetPreview,
  type PresetPreviewRequest,
} from '@/modules/dashboard/public-api';

/** The dashboard the gadgets can be appended to: its id and the revision the apply must still match. */
type BulkGadgetTarget = { id: string; revision: number };
/** Where the preview lands: the active dashboard (append) or a brand-new one (create). */
type GadgetTarget = 'current' | 'new';
/** Why a preview or apply failed, each with its own message on the step. */
type GadgetFailure = 'changed' | 'limit' | 'dashboardLimit' | 'tooManyGroups' | 'failed';
/** 409 codes meaning the dashboard, group or definition is at a cap (create, append or both). */
const LIMIT_CODES = new Set(['instance_limit', 'group_limit', 'definition_limit']);
/** 409 codes meaning the plan is stale (preview, revision or source set changed since preview). */
const CHANGED_CODES = new Set(['preview_changed', 'revision_conflict', 'source_changed']);
/** Message key per failure class; literal keys so the catalog usage stays visible to the key checks. */
const FAILURE_KEY = {
  changed: 'starter.gadgetsChanged',
  limit: 'starter.gadgetsLimit',
  dashboardLimit: 'starter.gadgetsDashboardLimit',
  tooManyGroups: 'starter.gadgetsTooManyGroups',
  failed: 'starter.gadgetsFailed',
} as const;
/**
 * A preview the owner can apply. The request is kept verbatim so Apply sends the same ids and target the fingerprint covers;
 * `revision` is the target's revision at preview time (null for a new dashboard).
 */
type GadgetPlan = { preview: PresetPreview; request: PresetPreviewRequest; mode: 'create' | 'append'; revision: number | null };

/** Catalog key per preview warning code (`slot.warnings[].code`); codes not listed fall back to `generic`. */
const WARNING_KEY = {
  source_unavailable: 'starter.gadgetsWarning.sourceUnavailable',
  source_incompatible: 'starter.gadgetsWarning.sourceIncompatible',
  missing_source: 'starter.gadgetsWarning.missingSource',
  scope_required: 'starter.gadgetsWarning.scopeRequired',
  generic: 'starter.gadgetsWarning.generic',
} as const;

/** Data shapes the auto preset labels, each with a literal catalog key; `video` shares the media label. */
const SHAPE_LABEL_KEY = {
  news: 'starter.shapeLabel.news',
  event: 'starter.shapeLabel.event',
  job: 'starter.shapeLabel.job',
  messages: 'starter.shapeLabel.messages',
  media: 'starter.shapeLabel.media',
  video: 'starter.shapeLabel.media',
  project_activity: 'starter.shapeLabel.project_activity',
  weather: 'starter.shapeLabel.weather',
  series: 'starter.shapeLabel.series',
  measurement: 'starter.shapeLabel.measurement',
} as const;

/**
 * Builds the owner-locale gadget label per data shape that the server uses for the auto preset's titles. The same map
 * must go on preview and apply because the labels are part of the preview fingerprint.
 *
 * @param t Sources-namespace translator.
 * @returns Label per shape, at most 10 short entries.
 */
function shapeLabels(t: ReturnType<typeof useTranslations<'sources'>>): Record<string, string> {
  return Object.fromEntries(Object.entries(SHAPE_LABEL_KEY).map(([shape, key]) => [shape, t(key)]));
}

/**
 * Picks the catalog key for a preview warning code. Uses an own-property check so codes such as `toString` cannot
 * resolve to an Object prototype member.
 *
 * @param code The `code` of one warning on a preview slot.
 * @returns The literal catalog key for the warning's message.
 */
function warningMessageKey(code: string): (typeof WARNING_KEY)[keyof typeof WARNING_KEY] {
  return Object.prototype.hasOwnProperty.call(WARNING_KEY, code) ? WARNING_KEY[code as keyof typeof WARNING_KEY] : WARNING_KEY.generic;
}

/**
 * Maps a preview or apply failure to the step's message. Only the 409 capacity codes in `LIMIT_CODES` disable Apply,
 * because the same plan cannot succeed until the owner frees space. Only the 409 staleness codes in `CHANGED_CODES`
 * drop the plan so the owner previews again. Every other status or code, including 422 and `revision_exhausted`, is
 * a generic failure that leaves Apply enabled. `dashboard_limit` (too many dashboards) has its own `dashboardLimit` class
 * and also disables Apply; the 422 `too_many_auto_slots` code maps to `tooManyGroups` (select fewer sources).
 *
 * @param error The thrown value from the API call.
 * @returns The failure class shown to the owner.
 */
function gadgetFailure(error: unknown): GadgetFailure {
  if (!(error instanceof ApiError)) return 'failed';
  const code = error.code ?? '';
  if (error.status === 422 && code === 'too_many_auto_slots') return 'tooManyGroups';
  if (error.status !== 409) return 'failed';
  if (code === 'dashboard_limit') return 'dashboardLimit';
  if (LIMIT_CODES.has(code)) return 'limit';
  if (CHANGED_CODES.has(code)) return 'changed';
  return 'failed';
}

/**
 * Preview/apply state of the gadget step: the current plan, the last failure, and the two mutations. The preview targets
 * the active dashboard only in append mode; a new dashboard is requested with a null target. Apply sends the plan's own
 * request, fingerprint and revision. A stale fingerprint or revision (`changed`) drops the plan so Apply cannot resend it,
 * and refetches the target dashboard so the re-preview picks up its current revision. Apply always sends the owner-locale
 * `name`, which the server uses for the new dashboard (create) or the new group (append). On success the dashboard queries
 * are refreshed and the dashboard id is reported.
 *
 * @param sourceIds Collected source ids the gadgets are built from.
 * @param target Which dashboard the owner chose.
 * @param targetDashboard The active dashboard, when the wizard was opened from one.
 * @param onApplied Called with the id of the dashboard the gadgets were applied to.
 * @returns The plan, failure, applied flag, the preview/apply mutations and a `discardPlan` reset.
 */
function useGadgetMutations(
  sourceIds: string[],
  target: GadgetTarget,
  targetDashboard: BulkGadgetTarget | undefined,
  onApplied: (dashboardId: string) => void,
) {
  const t = useTranslations('sources');
  const { csrfToken } = useWorkspaceSession();
  const queryClient = useQueryClient();
  const [plan, setPlan] = useState<GadgetPlan | null>(null);
  const [failure, setFailure] = useState<GadgetFailure | null>(null);
  const [applied, setApplied] = useState(false);
  const mode: GadgetPlan['mode'] = target === 'current' && targetDashboard ? 'append' : 'create';

  const previewMutation = useMutation({
    mutationFn: async () => {
      const request: PresetPreviewRequest = {
        auto_source_ids: sourceIds,
        auto_slot_labels: shapeLabels(t),
        target_dashboard_id: mode === 'append' ? (targetDashboard?.id ?? null) : null,
      };
      const preview = await previewDashboardPreset('auto', request, csrfToken);
      return { preview, request, mode, revision: mode === 'append' ? (targetDashboard?.revision ?? null) : null };
    },
    onSuccess: (next) => {
      setPlan(next);
      setFailure(null);
    },
    onError: (error) => {
      setPlan(null);
      setFailure(gadgetFailure(error));
    },
  });

  const applyMutation = useMutation({
    mutationFn: (current: GadgetPlan) =>
      applyDashboardPreset(
        'auto',
        {
          ...current.request,
          preview_fingerprint: current.preview.preview_fingerprint,
          mode: current.mode,
          // Owner-locale name: the new dashboard in create mode, the new group in append mode.
          name: t('starter.gadgetsDashboardName'),
          // The revision the server fingerprinted; the cached prop is only a fallback for older previews.
          expected_revision: current.mode === 'append' ? (current.preview.target_revision ?? current.revision) : current.revision,
        },
        csrfToken,
      ),
    onSuccess: (dashboard) => {
      void queryClient.invalidateQueries({ queryKey: dashboardKeys.all });
      void queryClient.invalidateQueries({ queryKey: dashboardKeys.detail(dashboard.id) });
      setApplied(true);
      setPlan(null);
      onApplied(dashboard.id);
    },
    onError: (error) => {
      const kind = gadgetFailure(error);
      if (kind === 'changed') {
        // A stale fingerprint or revision can never succeed again, so the plan goes and the owner must preview again.
        setPlan(null);
        // The re-preview reads the target revision from the `targetDashboard` prop, which comes from the dashboard
        // detail query. Refetch it so the next preview carries the revision the server now holds.
        if (targetDashboard) void queryClient.invalidateQueries({ queryKey: dashboardKeys.detail(targetDashboard.id) });
      }
      setFailure(kind);
    },
  });

  /** Drops the plan and any failure, e.g. when the owner switches target so the old fingerprint is not applied. */
  const discardPlan = () => {
    setPlan(null);
    setFailure(null);
  };
  return { plan, failure, applied, previewMutation, applyMutation, discardPlan };
}

/**
 * Radio pair choosing the gadget target. Only rendered when the wizard knows the active dashboard; switching target
 * calls `onChange` so the caller can drop a plan made for the other target.
 *
 * @param props.target Currently selected target.
 * @param props.onChange Called with the newly selected target.
 */
function GadgetTargetChoice({ target, onChange }: { target: GadgetTarget; onChange: (next: GadgetTarget) => void }) {
  const t = useTranslations('sources');
  return (
    <div className="flex flex-col gap-2">
      <span className="text-sm font-semibold text-muted-foreground">{t('starter.gadgetsTarget')}</span>
      <RadioGroup value={target} onValueChange={(next) => onChange(next as GadgetTarget)}>
        <div className="flex items-center gap-2">
          <RadioGroupItem id="bulk-gadgets-current" value="current" />
          <Label htmlFor="bulk-gadgets-current">{t('starter.gadgetsCurrent')}</Label>
        </div>
        <div className="flex items-center gap-2">
          <RadioGroupItem id="bulk-gadgets-new" value="new" />
          <Label htmlFor="bulk-gadgets-new">{t('starter.gadgetsNew')}</Label>
        </div>
      </RadioGroup>
    </div>
  );
}

/**
 * Rows of a previewed plan: one per slot with its gadget label (and the template name under it), source count and warnings, then notes for an empty plan
 * and for source ids the server could not place in any slot.
 *
 * @param props.plan The previewed plan to list.
 */
function GadgetSlotList({ plan }: { plan: GadgetPlan }) {
  const t = useTranslations('sources');
  const tg = useTranslations('gadgetSettings');
  const slots = plan.preview.slots;
  const unplaced = plan.preview.unplaced_source_ids.length;
  return (
    <>
      <ul className="m-0 flex list-none flex-col gap-2 p-0" data-testid="bulk-gadget-slots">
        {slots.map((slot) => (
          <li key={slot.slot_id} className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border p-3">
            <span className="flex flex-col">
              <span className="font-medium">{slot.label ?? templateName(slot.renderer, tg)}</span>
              {slot.label && <span className="text-xs text-muted-foreground">{templateName(slot.renderer, tg)}</span>}
            </span>
            <span className="flex items-center gap-2 text-sm">
              <Badge variant="secondary">{t('starter.gadgetsSlotSources', { count: slot.source_ids.length })}</Badge>
            </span>
            {slot.warnings.length > 0 && (
              <ul className="m-0 flex basis-full list-none flex-col gap-1 p-0 text-sm text-muted-foreground">
                {slot.warnings.map((warning, index) => (
                  <li key={`${warning.code}-${index}`}>{t(warningMessageKey(warning.code))}</li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
      {slots.length === 0 && <p className="m-0 text-sm text-muted-foreground">{t('starter.gadgetsNone')}</p>}
      {unplaced > 0 && (
        <p className="m-0 text-sm text-muted-foreground" role="status">
          {t('starter.gadgetsUnplaced', { count: unplaced })}
        </p>
      )}
    </>
  );
}

/**
 * Preview and apply controls with the previewed plan under them: one row per slot with its source count and warnings,
 * the unplaced count, and the Apply button. Apply stays disabled for an empty plan, after an instance-limit failure, or
 * while the apply request is in flight.
 *
 * @param props.plan Previewed plan, or null before a successful preview.
 * @param props.failure Last failure class, shown above the actions.
 * @param props.previewPending Whether a preview request is in flight.
 * @param props.applyPending Whether an apply request is in flight.
 * @param props.onPreview Requests (or re-requests) the preview.
 * @param props.onApply Applies the given plan.
 */
function GadgetPlanPanel({
  plan,
  failure,
  previewPending,
  applyPending,
  onPreview,
  onApply,
}: {
  plan: GadgetPlan | null;
  failure: GadgetFailure | null;
  previewPending: boolean;
  applyPending: boolean;
  onPreview: () => void;
  onApply: (plan: GadgetPlan) => void;
}) {
  const t = useTranslations('sources');
  const applyDisabled = !plan || plan.preview.slots.length === 0 || failure === 'limit' || failure === 'dashboardLimit' || applyPending;
  return (
    <>
      <div>
        <Button type="button" variant="outline" disabled={previewPending} onClick={onPreview}>
          {failure === 'changed' ? t('starter.gadgetsRepreview') : t('starter.gadgetsPreview')}
        </Button>
      </div>
      {failure && (
        <p className="m-0 text-sm text-destructive" role="alert">
          {t(FAILURE_KEY[failure])}
        </p>
      )}
      {plan && <GadgetSlotList plan={plan} />}
      {plan && (
        <div>
          <Button type="button" disabled={applyDisabled} onClick={() => onApply(plan)}>
            {t('starter.gadgetsApply')}
          </Button>
        </div>
      )}
    </>
  );
}

/** Props of {@link BulkGadgetStep}. */
export interface BulkGadgetStepProps {
  /** Source ids collected by the run (created rows plus active sources the owner already had). */
  sourceIds: string[];
  /** Active dashboard; when given the owner can append to it, otherwise only a new dashboard is offered. */
  targetDashboard?: BulkGadgetTarget;
  /** Called after the gadgets are applied, with the dashboard they were applied to. */
  onApplied: (dashboardId: string) => void;
}

/**
 * Last step of the bulk-add wizard: optionally turns the collected source ids into gadgets. The owner picks a target
 * (append to the active dashboard or create a new one), previews the auto-grouped plan, and applies it against that
 * fingerprint. The step is presentation over `useGadgetMutations`; the wizard only mounts it when the run left at least
 * one source.
 *
 * @param props See {@link BulkGadgetStepProps}.
 */
export function BulkGadgetStep({ sourceIds, targetDashboard, onApplied }: BulkGadgetStepProps) {
  const t = useTranslations('sources');
  const [create, setCreate] = useState(true);
  const [target, setTarget] = useState<GadgetTarget>(targetDashboard ? 'current' : 'new');
  const { plan, failure, applied, previewMutation, applyMutation, discardPlan } = useGadgetMutations(
    sourceIds,
    target,
    targetDashboard,
    onApplied,
  );

  return (
    <section className="flex flex-col gap-4" aria-label={t('step.starterGadgets')}>
      <div className="flex items-center gap-2">
        <Checkbox id="bulk-gadgets-create" checked={create} onCheckedChange={(next) => setCreate(next === true)} />
        <Label htmlFor="bulk-gadgets-create">{t('starter.gadgetsCreate')}</Label>
      </div>
      {create && !applied && (
        <>
          {targetDashboard && (
            <GadgetTargetChoice
              target={target}
              onChange={(next) => {
                setTarget(next);
                discardPlan();
              }}
            />
          )}
          <GadgetPlanPanel
            plan={plan}
            failure={failure}
            previewPending={previewMutation.isPending}
            applyPending={applyMutation.isPending}
            onPreview={() => previewMutation.mutate()}
            onApply={(next) => applyMutation.mutate(next)}
          />
        </>
      )}
      {applied && <p role="status">{t('starter.gadgetsApplied')}</p>}
    </section>
  );
}
