import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { Gauge } from 'lucide-react';
import { api } from '@/api/client';
import { KIND_STYLES } from '@/components/AnnotationChip';
import { EvidenceRefList } from '@/components/AnnotationCards';
import { FindingChips } from '@/components/FindingChips';
import { ScoreBar } from '@/components/Verdict';
import { C } from '@/presentation/colors';
import { qualityExperimentHref, useQualityIndex, type QualityTarget } from '@/quality/links';
import { fmtPercent, fmtScore } from '@/presentation/format';
import { categoryLabel, humanize, runLabel, scoreTier, scorerName } from '@/presentation/verdict';
import type { ExperimentRecord, RunRecord } from '@/api/types';

function runPillTitle(id: string, run: RunRecord | undefined, tierLabel: string): string {
  const parts = [`${id}\n${tierLabel}`];
  if (run?.composite_score != null) parts.push(`composite ${fmtScore(run.composite_score)}`);
  if (run?.status === 'ERROR') parts.push('trial errored');
  return `${parts.join(' · ')} — open trial review`;
}

function RunPill({ run, id }: { run: RunRecord | undefined; id: string }) {
  const score = run && !run.unscored ? run.composite_score : null;
  const tier = scoreTier(score);
  const failed = run?.status === 'ERROR';
  const border = failed ? 'rgba(235,20,20,0.35)' : C.border;
  return (
    <Link
      to={`/runs/${encodeURIComponent(id)}`}
      title={runPillTitle(id, run, tier.label)}
      className="inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[10px] transition hover:bg-white/10"
      style={{ color: failed ? C.red : C.fg3, border: `1px solid ${border}` }}
    >
      <span className="inline-block size-1.5 rounded-full" style={{ background: tier.color }} />
      {runLabel(id)}
      {run?.composite_score != null && (
        <span className="num" style={{ color: tier.color }}>{run.composite_score.toFixed(2)}</span>
      )}
      {run && <FindingChips counts={run.finding_counts} />}
    </Link>
  );
}

function MetricOutcomeRow({
  metric,
  outcome,
}: {
  metric: string;
  outcome: { pass_rate: number; mean_score: number; sample_size: number; pass_count: number; fail_count: number };
}) {
  const failing = outcome.pass_rate < 1;
  return (
    <div
      className="flex items-center gap-2 rounded px-1.5 py-1"
      title={`${metric} · pass rate ${fmtPercent(outcome.pass_rate)} · mean score ${fmtScore(outcome.mean_score)} · ${outcome.sample_size} samples`}
    >
      <span className="w-3 shrink-0 text-center text-[10px] font-bold" style={{ color: failing ? C.red : C.green }}>
        {failing ? '✗' : '✓'}
      </span>
      <span className="min-w-0 flex-1 truncate text-[11px]" style={{ color: C.fg3 }}>
        {humanize(metric)}
      </span>
      <ScoreBar score={outcome.mean_score} width={56} color={failing ? C.red : C.green} />
      <span className="num w-20 shrink-0 text-right text-[10px]" style={{ color: failing ? C.orange : C.fg1 }}>
        {failing
          ? `${outcome.pass_count}/${outcome.sample_size} runs pass`
          : `${outcome.sample_size}/${outcome.sample_size} pass`}
      </span>
    </div>
  );
}

/** Links from a comparison to the Quality experiment view(s) covering its runs. */
export function QualityLinks({ targets, testId }: { targets: QualityTarget[]; testId: string }) {
  if (targets.length === 0) return null;
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5" data-testid={testId}>
      {targets.map((target) => (
        <Link
          key={`${target.experiment}@${target.lock}:${target.problem}`}
          to={qualityExperimentHref(target)}
          onClick={(event) => event.stopPropagation()}
          title={`Code quality of ${target.problem} in ${target.experiment}${target.lock ? ` (lock ${target.lock.slice(0, 12)})` : ''}: component curves, paired Δ and distributions per arm`}
          className="inline-flex items-center gap-1 rounded px-1.5 py-px text-[10px] transition hover:bg-white/10"
          style={{ color: C.accent, border: `1px solid ${C.selectedBorder}` }}
        >
          <Gauge className="size-3" aria-hidden />
          {targets.length === 1 ? 'Quality' : `Quality · ${target.experiment}`}
        </Link>
      ))}
    </span>
  );
}

export function ExperimentFindingsList({
  findings,
  rawCategory = false,
}: {
  findings: ExperimentRecord['findings'];
  rawCategory?: boolean;
}) {
  if (findings.length === 0) return null;
  return (
    <div>
      <div className="mb-1 text-[10px] font-medium uppercase tracking-wide" style={{ color: C.fg1 }}>
        Findings
      </div>
      <div className="flex flex-col gap-1.5">
        {findings.map((f) => {
          const style = KIND_STYLES[f.kind];
          return (
            <div
              key={f.id}
              className="rounded-lg px-2.5 py-2"
              style={{
                border: `1px solid ${style.border}`,
                background: `linear-gradient(180deg, rgba(255,255,255,0.035), rgba(255,255,255,0.015)), ${style.bg}`,
              }}
            >
              <div className="mb-0.5 flex flex-wrap items-center gap-2">
                <span
                  className="inline-flex h-[18px] items-center gap-1 rounded-full px-1.5 text-[10px] font-medium leading-[18px]"
                  style={{ color: style.fg, background: style.bg, border: `1px solid ${style.border}` }}
                >
                  <span className="font-bold">{style.icon}</span>
                  {style.label}
                </span>
                {f.category && (
                  <span className="text-[10px] font-medium" style={{ color: C.fg1 }} title={f.category}>
                    {rawCategory ? f.category : categoryLabel(f.category)}
                  </span>
                )}
                <span className="text-xs font-medium" style={{ color: C.fg4 }}>
                  {f.title}
                </span>
              </div>
              {f.detail && (
                <div className="text-xs leading-relaxed" style={{ color: C.fg3 }}>
                  {f.detail}
                </div>
              )}
              <EvidenceRefList evidence={f.evidence} />
            </div>
          );
        })}
      </div>
    </div>
  );
}

function MetricOutcomesGrid({
  metricOutcomes,
}: {
  metricOutcomes: [string, NonNullable<ExperimentRecord['aggregate']['metric_outcomes']>[string]][];
}) {
  if (metricOutcomes.length === 0) return null;
  const failing = metricOutcomes
    .filter(([, o]) => o.pass_rate < 1)
    .sort(([, a], [, b]) => a.pass_rate - b.pass_rate);
  const passing = metricOutcomes.filter(([, o]) => o.pass_rate >= 1);
  return (
    <div className="grid gap-3 lg:grid-cols-2">
      <div>
        <div
          className="mb-1 text-[10px] font-medium uppercase tracking-wide"
          style={{ color: failing.length > 0 ? C.orange : C.fg1 }}
        >
          {failing.length > 0 ? `Where points were lost (${failing.length})` : 'Where points were lost'}
        </div>
        {failing.length === 0 ? (
          <span className="text-[11px]" style={{ color: C.fg1 }}>
            Nothing — every check passed in every scored run.
          </span>
        ) : (
          <div className="flex max-w-md flex-col">
            {failing.map(([metric, o]) => (
              <MetricOutcomeRow key={metric} metric={metric} outcome={o} />
            ))}
          </div>
        )}
      </div>
      <div>
        <div className="mb-1 text-[10px] font-medium uppercase tracking-wide" style={{ color: C.fg1 }}>
          What held up ({passing.length})
        </div>
        <div className="flex max-w-md flex-col">
          {passing.map(([metric, o]) => (
            <MetricOutcomeRow key={metric} metric={metric} outcome={o} />
          ))}
        </div>
      </div>
    </div>
  );
}

export function ExperimentExpansion({ exp }: { exp: ExperimentRecord }) {
  const metricOutcomes = Object.entries(exp.aggregate.metric_outcomes ?? {});
  const scorerOutcomes = Object.entries(exp.aggregate.scorer_outcomes ?? {});
  const runs = useQuery({ queryKey: ['runs'], queryFn: api.runs });
  const runsById = new Map((runs.data ?? []).map((run) => [run.id, run]));
  const quality = useQualityIndex();
  const qualityTargets = quality.targetsFor(exp.run_ids.map((id) => runsById.get(id)?.artifact_paths.run_json));
  return (
    <div className="flex flex-col gap-3 px-3 py-2.5" style={{ background: 'rgba(255,255,255,0.015)' }}>
      {exp.run_ids.length > 0 && (
        <div>
          <div className="mb-1 flex items-center gap-2">
            <span className="text-[10px] font-medium uppercase tracking-wide" style={{ color: C.fg1 }}>
              Trials — open one to see its full story
            </span>
            <QualityLinks targets={qualityTargets} testId="arm-quality-link" />
          </div>
          <div className="flex flex-wrap gap-1.5">
            {exp.run_ids.map((id) => (
              <RunPill key={id} run={runsById.get(id)} id={id} />
            ))}
          </div>
        </div>
      )}
      <MetricOutcomesGrid metricOutcomes={metricOutcomes} />
      {scorerOutcomes.length > 0 && (
        <div>
          <div className="mb-1 text-[10px] font-medium uppercase tracking-wide" style={{ color: C.fg1 }}>
            Score areas
          </div>
          <div className="flex flex-wrap gap-1.5">
            {scorerOutcomes.map(([scorer, o]) => (
              <span
                key={scorer}
                title={`${scorer} · mean score ${fmtScore(o.mean_score)} across ${o.sample_size} runs`}
                className="inline-flex items-center gap-1.5 rounded px-1.5 py-0.5 text-[10px]"
                style={{ color: C.fg2, background: 'rgba(255,255,255,0.04)', border: `1px solid ${C.border}` }}
              >
                {scorerName(scorer)}
                <ScoreBar score={o.mean_score} width={40} />
                <span className="num" style={{ color: scoreTier(o.mean_score).color }}>
                  {fmtScore(o.mean_score)}
                </span>
              </span>
            ))}
          </div>
        </div>
      )}
      <ExperimentFindingsList findings={exp.findings} />
    </div>
  );
}
