import { Fragment, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { ChevronRight, Trophy } from 'lucide-react';
import { api } from '@/api/client';
import { Badge } from '@/components/Badge';
import { FailurePatterns } from '@/components/FailurePatterns';
import { PolicyMismatchNotice, familyMismatch } from '@/components/PolicyMismatchNotice';
import { ArmMovement } from '@/components/ArmMovement';
import { TradeoffScatter } from '@/components/TradeoffScatter';
import { ScoreVerdict, TierPill } from '@/components/Verdict';
import { ExperimentExpansion, QualityLinks } from '@/pages/ExperimentExpansion';
import { C } from '@/presentation/colors';
import { useQualityIndex } from '@/quality/links';
import { fmtTokens } from '@/presentation/format';
import { runLabel, sampleTrust, scoreTier, spreadTier } from '@/presentation/verdict';
import type { AnnotationKind, ExperimentRecord, RunRecord, StatBlock } from '@/api/types';

function statDetail(stat: StatBlock | undefined): string {
  if (stat?.mean == null) return 'No scored trials';
  const parts = [`mean ${stat.mean.toFixed(3)}`];
  if (stat.stddev != null) parts.push(`±${stat.stddev.toFixed(3)}`);
  if (stat.median != null) parts.push(`median ${stat.median.toFixed(3)}`);
  if (stat.min != null && stat.max != null) parts.push(`range ${stat.min.toFixed(3)}–${stat.max.toFixed(3)}`);
  return parts.join(' · ');
}

/** Findings across the experiment AND its runs — the table answers "is anything wrong here?", so run-level issues must count. */
function findingCounts(exp: ExperimentRecord, runsById: Map<string, RunRecord>): Partial<Record<AnnotationKind, number>> {
  const counts: Partial<Record<AnnotationKind, number>> = {};
  for (const f of exp.findings) counts[f.kind] = (counts[f.kind] ?? 0) + 1;
  for (const id of exp.run_ids) {
    const run = runsById.get(id);
    if (!run) continue;
    for (const kind of ['issue', 'good', 'note'] as const) {
      counts[kind] = (counts[kind] ?? 0) + run.finding_counts[kind];
    }
  }
  return counts;
}

function issueCount(exp: ExperimentRecord, runsById: Map<string, RunRecord>): number {
  return findingCounts(exp, runsById).issue ?? 0;
}

const TH = 'px-2.5 py-1.5 text-left text-[9px] font-medium uppercase tracking-wider';
const TD = 'px-2.5 py-2 text-[11px] align-middle';

function worstRunForGroup(sorted: ExperimentRecord[], runsById: Map<string, RunRecord>): RunRecord | undefined {
  return sorted
    .flatMap((exp) => exp.run_ids.map((id) => runsById.get(id)))
    .filter((run): run is RunRecord => run != null)
    .sort((a, b) => (b.finding_counts.issue - a.finding_counts.issue) || ((a.composite_score ?? 1) - (b.composite_score ?? 1)))[0];
}

function RunnerUpGap({
  bestMean,
  runnerUp,
  runsById,
}: {
  bestMean: number;
  runnerUp: ExperimentRecord | null;
  runsById: Map<string, RunRecord>;
}) {
  const runnerMean = runnerUp?.aggregate.composite_score?.mean ?? null;
  if (!runnerUp || runnerMean == null) return null;
  const runnerIssues = issueCount(runnerUp, runsById);
  return (
    <>
      {'. '}
      <span style={{ color: C.fg4 }}>{runnerUp.agent_spec}</span>
      {` trails by ${(bestMean - runnerMean).toFixed(2)}`}
      {runnerIssues > 0 && ` with ${runnerIssues} issue${runnerIssues === 1 ? '' : 's'}`}
    </>
  );
}

/** One plain-language sentence answering "who wins this problem, and what should I look at first?" */
function GroupHeadline({ sorted, runsById }: { sorted: ExperimentRecord[]; runsById: Map<string, RunRecord> }) {
  const best = sorted[0];
  const bestMean = best?.aggregate.composite_score?.mean ?? null;
  if (best == null || bestMean == null) {
    return (
      <span className="text-[11px]" style={{ color: C.fg1 }}>
        No scored runs yet — rerun the benchmark to get a verdict.
      </span>
    );
  }
  const bestTier = scoreTier(bestMean);
  const worstRun = worstRunForGroup(sorted, runsById);
  const hasTrouble = worstRun != null && worstRun.finding_counts.issue > 0;
  return (
    <span className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs leading-relaxed" style={{ color: C.fg3 }}>
      <TierPill tier={bestTier} />
      <span>
        {sorted.length > 1 ? 'Best delivery: ' : ''}
        <span style={{ color: C.fg4 }}>{best.agent_spec}</span>
        {' — '}
        {bestTier.blurb.toLowerCase()} ({bestMean.toFixed(2)})
        <RunnerUpGap bestMean={bestMean} runnerUp={sorted[1] ?? null} runsById={runsById} />
        {'.'}
      </span>
      {hasTrouble && (
        <span>
          Start with{' '}
          <Link
            to={`/runs/${encodeURIComponent(worstRun.id)}`}
            className="underline decoration-dotted underline-offset-2 transition hover:opacity-80"
            style={{ color: C.accent }}
            title={`${worstRun.id} — ${worstRun.finding_counts.issue} issues`}
          >
            {runLabel(worstRun.id)}
          </Link>
          {worstRun.status === 'ERROR' ? ' (the failing trial)' : ' (most issues)'}.
        </span>
      )}
    </span>
  );
}

function IssuesCell({ exp, runsById }: { exp: ExperimentRecord; runsById: Map<string, RunRecord> }) {
  const counts = findingCounts(exp, runsById);
  const issues = counts.issue ?? 0;
  const positives = (counts.good ?? 0) + (counts.note ?? 0);
  const title = `${issues} issue${issues === 1 ? '' : 's'}, ${counts.good ?? 0} good, ${counts.note ?? 0} note across this spec's trials and experiment checks`;
  return (
    <span className="flex items-center gap-1.5" title={title}>
      {issues > 0 ? (
        <span
          className="num inline-flex h-[18px] items-center gap-1 rounded-full px-1.5 text-[10px] font-medium leading-[18px]"
          style={{ color: '#f87171', background: 'rgba(220,38,38,0.12)', border: '1px solid rgba(220,38,38,0.35)' }}
        >
          <span className="font-bold">!</span>
          {issues}
        </span>
      ) : (
        <span style={{ color: C.green }}>none</span>
      )}
      {positives > 0 && (
        <span className="text-[10px]" style={{ color: C.fg0 }}>
          · {positives} positive
        </span>
      )}
    </span>
  );
}

function SpecNameCell({
  exp,
  isOpen,
  showTrophy,
}: {
  exp: ExperimentRecord;
  isOpen: boolean;
  showTrophy: boolean;
}) {
  return (
    <span className="flex items-center gap-1.5" title={exp.experiment_id}>
      <ChevronRight
        className="size-3 shrink-0 transition-transform"
        style={{ color: C.fg1, transform: isOpen ? 'rotate(90deg)' : '' }}
      />
      <span className="num" style={{ color: C.cyan }}>{exp.agent_spec}</span>
      {showTrophy && <Trophy className="size-3" style={{ color: C.accent }} aria-label="Best composite mean" />}
      {exp.synthetic && <Badge label="synthetic" />}
    </span>
  );
}

function DeliveryCell({
  exp,
  compositeMean,
  delta,
}: {
  exp: ExperimentRecord;
  compositeMean: number | null;
  delta: number | null;
}) {
  return (
    <span className="flex items-center gap-2">
      <ScoreVerdict score={compositeMean} detail={statDetail(exp.aggregate.composite_score)} />
      {delta != null && delta < 0 && (
        <span className="num text-[10px]" style={{ color: C.orange }} title="Gap to the best agent spec in this group">
          {delta.toFixed(2)} vs best
        </span>
      )}
    </span>
  );
}

function ConfidenceCell({ exp }: { exp: ExperimentRecord }) {
  const unscored = exp.aggregate.unscored_count ?? 0;
  const trust = sampleTrust(exp.sample, exp.aggregate.run_count_scored ?? 0, exp.aggregate.run_count_total ?? 0);
  return (
    <span className="flex items-center gap-1.5">
      <TierPill tier={trust} />
      {unscored > 0 && (
        <span className="num text-[10px]" style={{ color: C.orange }} title={`${unscored} unscored run(s) need rerun`}>
          {unscored} unscored
        </span>
      )}
    </span>
  );
}

function formatPaceAvg(mean?: number | null): string {
  return mean != null ? `${(mean / 60).toFixed(1)}m avg` : '—';
}

function formatTokensAvg(mean?: number | null): string {
  return mean != null ? `${fmtTokens(Math.round(mean))} avg` : '—';
}

type ExperimentRowProps = {
  exp: ExperimentRecord;
  isOpen: boolean;
  bestComposite: number | null;
  armCount: number;
  runsById: Map<string, RunRecord>;
  onToggle: () => void;
};

function RepeatabilityCell({ exp }: { exp: ExperimentRecord }) {
  const spread = spreadTier(exp.aggregate.composite_score);
  if (!spread) return <span style={{ color: C.fg0 }}>—</span>;
  const stddev = exp.aggregate.composite_score?.stddev?.toFixed(3);
  return (
    <span title={`${spread.blurb} (±${stddev})`} style={{ color: spread.color }}>
      {spread.label}
    </span>
  );
}

function experimentRowStyle(isBest: boolean): React.CSSProperties {
  return {
    borderBottom: '1px solid rgba(255,255,255,0.03)',
    borderLeft: isBest ? `2px solid ${C.accent}` : '2px solid transparent',
    background: isBest ? 'rgba(91,141,239,0.04)' : 'transparent',
  };
}

function compositeDelta(bestComposite: number | null, compositeMean: number | null): number | null {
  return bestComposite != null && compositeMean != null ? compositeMean - bestComposite : null;
}

function ExperimentRow({ exp, isOpen, bestComposite, armCount, runsById, onToggle }: ExperimentRowProps) {
  const compositeMean = exp.aggregate.composite_score?.mean ?? null;
  const isBest = bestComposite != null && compositeMean === bestComposite;
  const delta = compositeDelta(bestComposite, compositeMean);

  return (
    <Fragment>
      <tr className="cursor-pointer transition hover:bg-white/[0.03]" style={experimentRowStyle(isBest)} onClick={onToggle}>
        <td className={TD}><SpecNameCell exp={exp} isOpen={isOpen} showTrophy={isBest && armCount > 1} /></td>
        <td className={TD}><DeliveryCell exp={exp} compositeMean={compositeMean} delta={delta} /></td>
        <td className={TD}><RepeatabilityCell exp={exp} /></td>
        <td className={TD}><IssuesCell exp={exp} runsById={runsById} /></td>
        <td className={TD}><ConfidenceCell exp={exp} /></td>
        <td className={`num ${TD}`} style={{ color: C.fg2 }} title={statDetail(exp.aggregate.duration_sec)}>
          {formatPaceAvg(exp.aggregate.duration_sec?.mean)}
        </td>
        <td className={`num ${TD}`} style={{ color: C.fg2 }} title={statDetail(exp.aggregate.uncached_input_tokens)}>
          {formatTokensAvg(exp.aggregate.uncached_input_tokens?.mean)}
        </td>
      </tr>
      {isOpen && (
        <tr style={{ borderBottom: '1px solid rgba(255,255,255,0.03)' }}>
          <td colSpan={7} className="p-0"><ExperimentExpansion exp={exp} /></td>
        </tr>
      )}
    </Fragment>
  );
}

type ExperimentGroupHeaderProps = {
  groupKey: string;
  meta: ExperimentRecord['problem_meta'] | null;
  armCount: number;
  qualityTargets: ReturnType<ReturnType<typeof useQualityIndex>['targetsFor']>;
  sorted: ExperimentRecord[];
  runsById: Map<string, RunRecord>;
};

function ProblemMetaBadges({ meta }: { meta: ExperimentRecord['problem_meta'] | null }) {
  if (!meta) return null;
  const badgeStyle = { color: C.fg1, background: 'rgba(255,255,255,0.05)' };
  return (
    <Fragment>
      <span className="rounded px-1.5 py-px text-[9px] font-medium uppercase tracking-wide" style={badgeStyle}>
        {meta.checkpoints} checkpoint{meta.checkpoints === 1 ? '' : 's'}
      </span>
      {meta.difficulty && (
        <span className="rounded px-1.5 py-px text-[9px] font-medium uppercase tracking-wide" style={badgeStyle}>
          {meta.difficulty}
        </span>
      )}
    </Fragment>
  );
}

function ExperimentGroupHeader({
  groupKey,
  meta,
  armCount,
  qualityTargets,
  sorted,
  runsById,
}: ExperimentGroupHeaderProps) {
  return (
    <div className="flex flex-col gap-1.5 px-3 py-2.5" style={{ borderBottom: `1px solid ${C.border}` }}>
      <div className="flex items-center gap-2">
        <span className="text-sm font-medium" style={{ color: C.fg5 }}>{groupKey}</span>
        <ProblemMetaBadges meta={meta} />
        <span className="text-[10px]" style={{ color: C.fg0 }}>
          {armCount} agent spec{armCount === 1 ? '' : 's'}
        </span>
        <span className="ml-auto">
          <QualityLinks targets={qualityTargets} testId="group-quality-link" />
        </span>
      </div>
      {meta?.description && <span className="text-[11px]" style={{ color: C.fg1 }}>{meta.description}</span>}
      <GroupHeadline sorted={sorted} runsById={runsById} />
    </div>
  );
}

function ExperimentTableHeader() {
  return (
    <thead>
      <tr style={{ borderBottom: `1px solid ${C.border}` }}>
        <th className={TH} style={{ color: C.fg0 }}>Agent spec</th>
        <th className={TH} style={{ color: C.fg0 }}>Delivery</th>
        <th className={TH} style={{ color: C.fg0 }}>Repeatability</th>
        <th className={TH} style={{ color: C.fg0 }}>Issues</th>
        <th
          className={TH}
          style={{ color: C.fg0 }}
          title="Can you trust this sample? Based on scored-trial counts vs the experiment's minimum and preferred sample sizes."
        >
          Confidence
        </th>
        <th className={TH} style={{ color: C.fg0 }}>Pace</th>
        <th className={TH} style={{ color: C.fg0 }}>Tokens</th>
      </tr>
    </thead>
  );
}

function toggleExpandedId(prev: Set<string>, id: string): Set<string> {
  const next = new Set(prev);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  return next;
}

function ExperimentGroup({ groupKey, experiments }: { groupKey: string; experiments: ExperimentRecord[] }) {
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const runs = useQuery({ queryKey: ['runs'], queryFn: api.runs });
  const runsById = useMemo(() => new Map((runs.data ?? []).map((run) => [run.id, run])), [runs.data]);
  const sorted = useMemo(
    () => [...experiments].sort((a, b) => (b.aggregate.composite_score?.mean ?? -1) - (a.aggregate.composite_score?.mean ?? -1)),
    [experiments],
  );
  const bestComposite = sorted[0]?.aggregate.composite_score?.mean ?? null;
  const meta = experiments.find((e) => e.problem_meta)?.problem_meta ?? null;
  const quality = useQualityIndex();
  const qualityTargets = quality.targetsFor(
    experiments.flatMap((exp) => exp.run_ids.map((id) => runsById.get(id)?.artifact_paths.run_json)),
  );

  return (
    <section className="overflow-hidden rounded-lg" style={{ background: C.surface, border: `1px solid ${C.border}` }}>
      <ExperimentGroupHeader
        groupKey={groupKey}
        meta={meta}
        armCount={experiments.length}
        qualityTargets={qualityTargets}
        sorted={sorted}
        runsById={runsById}
      />
      <div className="sb overflow-x-auto">
        <table className="w-full border-collapse">
          <ExperimentTableHeader />
          <tbody>
            {sorted.map((exp) => (
              <ExperimentRow
                key={exp.experiment_id}
                exp={exp}
                isOpen={expanded.has(exp.experiment_id)}
                bestComposite={bestComposite}
                armCount={sorted.length}
                runsById={runsById}
                onToggle={() => setExpanded((prev) => toggleExpandedId(prev, exp.experiment_id))}
              />
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function EmptyExperimentsState() {
  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-2 p-6 text-center">
      <span className="text-sm" style={{ color: C.fg2 }}>
        No experiments to compare yet
      </span>
      <span className="max-w-md text-xs leading-relaxed" style={{ color: C.fg0 }}>
        Generate benchmark data first, then rebuild the review dataset:
      </span>
      <code
        className="num rounded px-2.5 py-1.5 text-[11px]"
        style={{ color: C.fg3, background: 'rgba(255,255,255,0.04)', border: `1px solid ${C.border}` }}
      >
        make review-surface-data REVIEW_JOBS_ROOT=&lt;jobs-root&gt; REVIEW_STORE=&lt;store&gt;
      </code>
    </div>
  );
}

export function ExperimentsPage() {
  const experiments = useQuery({ queryKey: ['experiments'], queryFn: api.experiments });

  // A family is one problem; its comparison group holds every arm projected for it.
  const families = useMemo(() => {
    const map = new Map<string, ExperimentRecord[]>();
    for (const exp of experiments.data?.experiments ?? []) {
      const family = exp.problem ?? 'unknown';
      map.set(family, [...(map.get(family) ?? []), exp]);
    }
    return [...map.entries()].map(([family, arms]) => ({ family, arms }));
  }, [experiments.data]);

  if (experiments.isLoading) {
    return (
      <div className="flex flex-1 items-center justify-center text-xs" style={{ color: C.fg1 }}>
        Loading experiments…
      </div>
    );
  }
  if (experiments.isError) {
    return (
      <div className="flex flex-1 items-center justify-center text-xs" style={{ color: C.red }}>
        Failed to load experiments: {(experiments.error as Error).message}
      </div>
    );
  }
  if (families.length === 0) return <EmptyExperimentsState />;

  return (
    <div className="sb flex flex-1 flex-col gap-5 overflow-auto p-4">
      {families.length > 1 && (
        <nav className="flex flex-wrap items-center gap-1.5" aria-label="Problem families">
          <span className="text-[10px] uppercase tracking-wider" style={{ color: C.fg0 }}>
            problems
          </span>
          {families.map(({ family }) => (
            <a
              key={family}
              href={`#family-${family}`}
              className="num rounded px-1.5 py-0.5 text-[10px] transition hover:bg-white/10"
              style={{ color: C.accent, border: `1px solid ${C.selectedBorder}` }}
            >
              {family}
            </a>
          ))}
        </nav>
      )}
      {families.map(({ family, arms }) => (
        <FamilySection key={family} family={family} arms={arms} />
      ))}
    </div>
  );
}

function FamilySection({ family, arms }: { family: string; arms: ExperimentRecord[] }) {
  const runs = useQuery({ queryKey: ['runs'], queryFn: api.runs });
  const familyRunIds = new Set(arms.flatMap((exp) => exp.run_ids));
  const familyRuns = (runs.data ?? []).filter((run) => familyRunIds.has(run.id));
  return (
    <div id={`family-${family}`} className="flex scroll-mt-4 flex-col gap-3">
      <PolicyMismatchNotice mismatch={familyMismatch(arms)} />
      <ExperimentGroup groupKey={family} experiments={arms} />
      <div className="grid items-start gap-3 xl:grid-cols-2">
        <TradeoffScatter runs={familyRuns} />
        <FailurePatterns runs={familyRuns} />
      </div>
      <ArmMovement experiments={arms} />
    </div>
  );
}
