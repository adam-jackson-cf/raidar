import { C } from '@/presentation/colors';

type UnscoredReasonView = {
  id: string;
  label: string;
  stage: string;
  detail: string;
  action?: string;
};

const UNSCORED_REASON_COPY: Record<string, { label: string; stage: string; detail: string; action: string }> = {
  harbor_timeout: {
    label: 'Harness timeout',
    stage: 'execution',
    detail: 'The agent exceeded its allowed execution window before scoring could complete.',
    action: 'Re-run this trial, or increase the timeout if this is expected for the agent spec.',
  },
  compose_version_unsupported: {
    label: 'Compose unsupported',
    stage: 'environment',
    detail: 'The local Docker Compose version is not supported by Harbor.',
    action: 'Update the local Docker environment, then re-run this trial.',
  },
  provider_rate_limit: {
    label: 'Provider rate limit',
    stage: 'provider',
    detail: 'The model provider rate-limited the trial before scoring could complete.',
    action: 'Re-run after the provider limit clears.',
  },
  provider_stream_disconnect: {
    label: 'Provider disconnect',
    stage: 'provider',
    detail: 'The model provider stream disconnected before the trial completed.',
    action: 'Re-run this trial to obtain a complete scored run.',
  },
  harness_unavailable: {
    label: 'Harness unavailable',
    stage: 'environment',
    detail: 'The configured agent was unavailable when the trial executed.',
    action: 'Restore the agent environment, then re-run this trial.',
  },
  harbor_cli_failure: {
    label: 'Harness CLI failure',
    stage: 'execution',
    detail: 'The Harbor CLI returned a failure before scoring could complete.',
    action: 'Inspect the trace for the failed command, fix the agent issue, then re-run.',
  },
  harbor_trial_exception: {
    label: 'Harness trial exception',
    stage: 'execution',
    detail: 'The trial raised an exception before scoring could complete.',
    action: 'Inspect the trace output, resolve the exception, then re-run.',
  },
  provider_or_harness_turn_failure: {
    label: 'Turn failure',
    stage: 'execution',
    detail: 'The provider or harness failed during an agent turn before scoring could complete.',
    action: 'Inspect the trace for the failing turn, then re-run this trial.',
  },
};

function fallbackUnscoredReason(reason: string) {
  const normalized = reason.toLowerCase();
  if (normalized.includes('verification')) {
    return {
      label: 'Scoring incomplete',
      stage: 'verification',
      detail: reason,
      action: 'Re-run this trial to obtain a score.',
    };
  }
  if (normalized.includes('rate limit')) return UNSCORED_REASON_COPY.provider_rate_limit;
  if (normalized.includes('timeout')) return UNSCORED_REASON_COPY.harbor_timeout;
  if (normalized.includes('harness')) {
    return {
      label: 'Harness interruption',
      stage: 'execution',
      detail: reason,
      action: 'Inspect the trace, resolve the harness interruption, then re-run.',
    };
  }
  return {
    label: 'Run could not be scored',
    stage: 'scoring',
    detail: reason,
    action: 'Inspect the trace and re-run this trial after the underlying issue is resolved.',
  };
}

function unscoredReasonViews(reasons: string[]): UnscoredReasonView[] {
  const views: UnscoredReasonView[] = [];
  for (const reason of reasons) {
    if (/^re-?run\b/i.test(reason) && views.length > 0) {
      views[views.length - 1].action = reason;
      continue;
    }
    const copy = UNSCORED_REASON_COPY[reason] ?? fallbackUnscoredReason(reason);
    views.push({
      id: `${reason}-${views.length}`,
      label: copy.label,
      stage: copy.stage,
      detail: copy.detail,
      action: copy.action,
    });
  }
  return views;
}

export function WireframeUnscoredReasons({ reasons }: { reasons: string[] }) {
  const views = unscoredReasonViews(reasons);
  if (views.length === 0) return null;
  return (
    <div className="flex flex-col gap-2 rounded-md p-2" style={{ background: `${C.orange}0d`, border: `1px solid ${C.orange}30` }}>
      <span className="text-[9px] font-bold uppercase tracking-wider" style={{ color: C.orange }}>
        Why this run is unscored
      </span>
      {views.map((reason) => (
        <div key={reason.id} className="flex flex-col gap-1 rounded border px-2 py-1.5" style={{ borderColor: `${C.orange}24`, background: C.subtle }}>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[11px] font-medium" style={{ color: C.fg5 }}>
              {reason.label}
            </span>
            <span className="num rounded px-1.5 py-px text-[9px]" style={{ color: C.orange, background: `${C.orange}14` }}>
              {reason.stage}
            </span>
          </div>
          <span className="text-[11px]" style={{ color: C.fg3 }}>
            {reason.detail}
          </span>
          {reason.action ? (
            <span className="text-[10px]" style={{ color: C.fg1 }}>
              {reason.action}
            </span>
          ) : null}
        </div>
      ))}
    </div>
  );
}
