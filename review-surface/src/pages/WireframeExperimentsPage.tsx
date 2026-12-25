import { Fragment, memo, useCallback, useEffect, useMemo, useRef, useState, type FocusEvent, type MouseEvent, type ReactNode, type WheelEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ChevronRight, Eye, EyeOff, Info, Pin, PinOff, Trophy } from 'lucide-react';
import { Link } from 'react-router-dom';
import { WireframePatternsMap } from './wireframe-components/WireframePatternsMap';
import { KIND_STYLES } from '@/components/AnnotationChip';
import { EvidenceRefList } from '@/components/AnnotationCards';
import { WireframeTradeoffScatter } from './wireframe-components/WireframeTradeoffScatter';
import { compactSpec } from './wireframe-components/wireframeLabels';
import { api } from '@/api/client';
import { C } from '@/presentation/colors';
import { fmtPercent, fmtScore } from '@/presentation/format';
import { humanize, runLabel, scoreTier } from '@/presentation/verdict';
import type { ExperimentRecord, RunRecord, StatBlock } from '@/api/types';

type CompositeStat = StatBlock | undefined;

type HoverPayload = {
  id?: string;
  x: number;
  y: number;
  title: string;
  lines: string[];
};

type FindingEvent = { clientX?: number; clientY?: number; currentTarget: EventTarget & Element };

type MetricOutcome = {
  pass_rate: number;
  mean_score: number;
  sample_size: number;
  pass_count: number;
  fail_count: number;
};

function WireframeRunPill({ run, id }: { run: RunRecord | undefined; id: string }) {
  const failed = run?.status === 'ERROR';
  const tier = scoreTier(run?.unscored ? null : (run?.composite_score ?? null));
  return (
    <Link
      to={`/runs/${encodeURIComponent(id)}`}
      className="inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[10px] transition "
      style={{
        color: failed ? C.red : C.fg3,
        border: `1px solid ${failed ? 'rgba(235,20,20,0.35)' : C.border}`,
      }}
    >
      <span className="inline-block size-1.5 rounded-full" style={{ background: failed ? C.red : tier.color }} />
      {runLabel(id)}
      {run?.composite_score != null ? (
        <span className="num" style={{ color: tier.color }}>
          {run.composite_score.toFixed(2)}
        </span>
      ) : (
        <span className="text-[9px]" style={{ color: C.fg0 }}>
          unscored
        </span>
      )}
    </Link>
  );
}

function WireframeMetricOutcomeRow({
  metric,
  outcome,
}: {
  metric: string;
  outcome: MetricOutcome;
}) {
  const failing = outcome.pass_rate < 1;
  const color = failing ? C.red : C.green;
  return (
    <div
      className="flex items-center gap-2 rounded px-1.5 py-1 text-[10px]"
      title={`${metric} · pass rate ${fmtPercent(outcome.pass_rate)} · mean score ${fmtScore(outcome.mean_score)} · ${outcome.sample_size} samples`}
    >
      <span className="w-3 shrink-0 text-center text-[10px] font-bold" style={{ color }}>
        {failing ? '✗' : '✓'}
      </span>
      <span className="min-w-0 flex-1 truncate" style={{ color: C.fg3 }}>
        {humanize(metric)}
      </span>
      <span className="num w-20 shrink-0 text-right" style={{ color }}>
        {failing ? `${outcome.pass_count}/${outcome.sample_size} pass` : `${outcome.sample_size}/${outcome.sample_size} pass`}
      </span>
      <span className="w-20 shrink-0 text-right" style={{ color: C.fg1 }}>
        {fmtScore(outcome.mean_score)}
      </span>
    </div>
  );
}

function metricCellColor(passed: boolean | null) {
  if (passed === true) return C.green;
  if (passed === false) return C.red;
  return C.fg1;
}

function metricCellSymbol(passed: boolean | null) {
  if (passed === true) return '✓';
  if (passed === false) return '×';
  return '·';
}

function shortCriterion(metric: string) {
  const known: Record<string, string> = {
    'requirements-adherence': 'Req adhere',
    'requirements-coverage': 'Req cover',
    'verification-stability': 'Verify',
    'code-quality': 'Code',
    'resource-efficiency': 'Resource',
    'artifact-checks': 'Artifacts',
    functional: 'Functional',
    'test-coverage': 'Tests',
    'change-containment': 'Contain',
    'defect-evidence-completeness': 'Evidence',
    'defect-resolution': 'Resolve',
    'regression-protection': 'Regress',
  };
  return known[metric] ?? humanize(metric).split(/\s+/).map((part) => part.slice(0, 4)).join(' ');
}

function criterionOverlay(metric: string, outcome: MetricOutcome): Pick<HoverPayload, 'title' | 'lines'> {
  return {
    title: humanize(metric),
    lines: [
      'Scorer: metric outcomes',
      `Scorer field: aggregate.metric_outcomes["${metric}"]`,
      `Criterion label: ${humanize(metric)}`,
      `${outcome.pass_count} pass / ${outcome.fail_count} fail from ${outcome.sample_size} scored checks in this agent arm.`,
      `Mean score: ${fmtScore(outcome.mean_score)}`,
    ],
  };
}

function WireframeRunStrip({
  runIds,
  runsById,
}: {
  runIds: string[];
  runsById: Map<string, RunRecord>;
}) {
  if (runIds.length === 0) return null;

  return (
    <div className="flex flex-wrap items-center gap-2">
      {runIds.map((id) => (
        <WireframeRunPill key={id} run={runsById.get(id)} id={id} />
      ))}
    </div>
  );
}

function useRafTooltip<T>(initial: T): [T, (next: T) => void] {
  const [value, setValue] = useState<T>(initial);
  const frameRef = useRef<number | null>(null);
  const pendingRef = useRef<T>(initial);

  useEffect(() => () => {
    if (frameRef.current != null) cancelAnimationFrame(frameRef.current);
  }, []);

  const schedule = useCallback((next: T) => {
    pendingRef.current = next;
    if (next == null) {
      if (frameRef.current != null) {
        cancelAnimationFrame(frameRef.current);
        frameRef.current = null;
      }
      setValue(next);
      return;
    }
    if (frameRef.current != null) return;
    frameRef.current = requestAnimationFrame(() => {
      frameRef.current = null;
      setValue(pendingRef.current);
    });
  }, []);

  return [value, schedule];
}

function WireframeMetricOutcomesGrid({
  failing,
  passing,
}: {
  failing: Array<[string, MetricOutcome]>;
  passing: Array<[string, MetricOutcome]>;
}) {
  return (
    <div className="grid gap-3 lg:grid-cols-2">
      <div>
        <div
          className="mb-1 text-[10px] font-medium uppercase tracking-wide"
          style={{ color: failing.length > 0 ? C.orange : C.fg1 }}
        >
          {failing.length > 0 ? `Costing you (${failing.length})` : 'Costing you'}
        </div>
        {failing.length === 0 ? (
          <span className="text-[11px]" style={{ color: C.fg1 }}>
            Nothing — every check passed in every scored run.
          </span>
        ) : (
          <div className="flex max-w-md flex-col">
            {failing.map(([metric, o]) => (
              <WireframeMetricOutcomeRow key={metric} metric={metric} outcome={o} />
            ))}
          </div>
        )}
      </div>
      <div>
        <div className="mb-1 text-[10px] font-medium uppercase tracking-wide" style={{ color: C.fg1 }}>
          Strengths ({passing.length})
        </div>
        <div className="flex max-w-md flex-col">
          {passing.map(([metric, o]) => (
            <WireframeMetricOutcomeRow key={metric} metric={metric} outcome={o} />
          ))}
        </div>
      </div>
    </div>
  );
}

function WireframeExperimentFindings({ findings }: { findings: ExperimentRecord['findings'] }) {
  if (findings.length === 0) return null;
  return (
    <div>
      <div className="mb-1 text-[10px] font-medium uppercase tracking-wide" style={{ color: C.fg1 }}>
        Findings
      </div>
      <div className="flex flex-col gap-1.5">
        {findings.map((finding) => {
          const style = KIND_STYLES[finding.kind];
          return (
            <div
              key={finding.id}
              className="rounded-lg px-2.5 py-2"
              style={{
                border: `1px solid ${style.border}`,
                background: `linear-gradient(180deg, ${C.subtleStrong}, ${C.subtle}), ${style.bg}`,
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
                {finding.category && (
                  <span className="text-[10px] font-medium" style={{ color: C.fg1 }} title={finding.category}>
                    {finding.category}
                  </span>
                )}
                <span className="text-xs font-medium" style={{ color: C.fg4 }}>
                  {finding.title}
                </span>
              </div>
              {finding.detail && (
                <div className="text-xs leading-relaxed" style={{ color: C.fg3 }}>
                  {finding.detail}
                </div>
              )}
              <EvidenceRefList evidence={finding.evidence} />
            </div>
          );
        })}
      </div>
    </div>
  );
}

function WireframeExperimentExpansion({
  exp,
}: {
  exp: ExperimentRecord;
  onHover?: (payload: HoverPayload | null) => void;
  onClose?: () => void;
  onPin?: (payload: HoverPayload) => void;
}) {
  const runs = useQuery({ queryKey: ['runs'], queryFn: api.runs });
  const runsById = useMemo(() => new Map((runs.data ?? []).map((run) => [run.id, run])), [runs.data]);
  const metricOutcomes = Object.entries(exp.aggregate.metric_outcomes ?? {}) as Array<[string, MetricOutcome]>;
  const failing = metricOutcomes.filter(([, o]) => o.pass_rate < 1).sort(([, a], [, b]) => a.pass_rate - b.pass_rate);
  const passing = metricOutcomes.filter(([, o]) => o.pass_rate >= 1);

  return (
    <div
      className="flex flex-col gap-3 border-y px-3 py-2.5"
      style={{
        borderColor: 'rgba(114, 176, 222, 0.14)',
        background: 'linear-gradient(180deg, rgba(31, 72, 96, 0.22), rgba(18, 43, 59, 0.18))',
      }}
    >
      <WireframeRunStrip runIds={exp.run_ids} runsById={runsById} />
      {metricOutcomes.length > 0 && <WireframeMetricOutcomesGrid failing={failing} passing={passing} />}
      <WireframeExperimentFindings findings={exp.findings} />
    </div>
  );
}

function findabilityScore(statMean: number | null | undefined, score?: number | null) {
  return score ?? statMean ?? null;
}

function asNormalizedScore(value: number | null | undefined) {
  if (value == null) return null;
  return Math.max(0, Math.min(1, value));
}

function deliveryRingColor(score: number | null | undefined): string {
  return scoreTier(score).color;
}

function repeatabilityValue(stddev: number | null | undefined): number | null {
  if (stddev == null) return null;
  return asNormalizedScore(1 - stddev);
}

function repeatabilityRingColor(stddev: number | null | undefined): string {
  if (stddev == null) return C.fg2;
  if (stddev <= 0.08) return C.green;
  if (stddev <= 0.16) return C.orange;
  return C.red;
}

function confidenceScore(scored: number, total: number): number {
  if (total <= 0) return 0;
  return asNormalizedScore(scored / total) ?? 0;
}

function confidenceRingColor(sample: ExperimentRecord['sample']): string {
  if (!sample.minimum_met) return C.red;
  if (sample.preferred_met) return C.green;
  return C.orange;
}

function runCoverageColor(validRuns: number, totalRuns: number): string {
  if (totalRuns <= 0) return C.fg2;
  const ratio = validRuns / totalRuns;
  if (ratio >= 0.9) return C.green;
  if (ratio >= 0.7) return C.orange;
  return C.red;
}

const COLUMN_HELPERS: Record<string, string[]> = {
  'Agent spec': [
    'Identifies the harness and model used by this experiment run in compact form.',
    'Use this for quick model/agent comparison within a problem family.',
  ],
  Outcome: [
    'Primary objective score for the run, represented as mean outcome quality.',
    'Higher scores mean stronger overall performance against the problem target.',
  ],
  Stability: [
    'Outcome consistency across runs after repeatability processing.',
    'Higher stability means outcomes are less volatile and more repeatable.',
  ],
  Trust: [
    'How confidently the score can be trusted from available evidence.',
    'Derived from scored runs vs total runs and whether sample thresholds are met.',
  ],
  Runtime: [
    'Runtime movement for this arm row compared with the previous arm of the same agent.',
    'Lower runtime is better, so downward movement is green and upward movement is red.',
  ],
  Input: [
    'Input token movement for this arm row compared with the previous arm of the same agent.',
    'Lower input token use is better, so downward movement is green and upward movement is red.',
  ],
  Output: [
    'Output token movement for this arm row compared with the previous arm of the same agent.',
    'Lower output token use is better, so downward movement is green and upward movement is red.',
  ],
  Run: [
    'How much of the recorded run set completed successfully.',
    'Higher fill means stronger signal strength for this experiment.',
  ],
  Findings: [
    'Grouped runtime findings collected from the problem checks.',
    'Use it to open issue context and review supporting evidence quickly.',
  ],
};

function HeaderInfoCell({
  label,
  className,
  children,
  onOpen,
  onClose,
}: {
  label: string;
  className: string;
  children: ReactNode;
  onOpen: (payload: HoverPayload | null) => void;
  onClose: () => void;
}) {
  return (
    <th
      className={className}
      style={{ color: C.fg0 }}
      onMouseEnter={(event) => {
        const rect = event.currentTarget.getBoundingClientRect();
        onOpen({
          x: rect.left,
          y: rect.bottom + 4,
          title: label,
          lines: COLUMN_HELPERS[label] ?? ['Column details'],
        });
      }}
      onMouseLeave={onClose}
    >
      <span className="inline-flex cursor-help items-center gap-1">{children}</span>
    </th>
  );
}

type ScoreRingProps = {
  id: string;
  score: number | null;
  title: string;
  ringColor: string;
  tooltip: string[];
  hover: (payload: HoverPayload | null) => void;
  onMove: (payload: HoverPayload) => void;
  onPin: (payload: HoverPayload) => void;
};

function ScoreRingSvg({ value, ringColor }: { value: number; ringColor: string }) {
  const size = 28;
  const stroke = 3.5;
  const radius = (size - stroke) / 2;
  const circumference = Math.PI * 2 * radius;
  const dash = value * circumference;
  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`}>
      <circle cx={size / 2} cy={size / 2} r={radius} strokeWidth={stroke} fill="none" stroke={C.ringTrack} />
      <circle
        cx={size / 2}
        cy={size / 2}
        r={radius}
        fill="none"
        stroke={ringColor}
        strokeWidth={stroke}
        strokeDasharray={`${dash} ${Math.max(0, circumference - dash)}`}
        strokeDashoffset={circumference * 0.25}
        strokeLinecap="round"
        transform={`rotate(-90 ${size / 2} ${size / 2})`}
      />
    </svg>
  );
}

function ScoreRing({ id, score, title, ringColor, tooltip, hover, onMove, onPin }: ScoreRingProps) {
  const value = score == null ? 0 : Math.max(0, Math.min(1, score));
  const payloadAt = (x: number, y: number): HoverPayload => ({ id, x, y, title, lines: tooltip });

  return (
    <button
      type="button"
      className="inline-flex size-7 items-center justify-center rounded-full transition focus-visible:outline-none focus-visible:ring-2 "
      style={{ color: ringColor }}
      onMouseEnter={(event) => onMove(payloadAt(event.clientX, event.clientY))}
      onMouseMove={(event) => onMove(payloadAt(event.clientX, event.clientY))}
      onClick={(event) => {
        event.preventDefault();
        event.stopPropagation();
        onPin(payloadAt(event.clientX, event.clientY));
      }}
      onFocus={(event) => {
        const rect = (event.target as HTMLElement).getBoundingClientRect();
        onMove(payloadAt(rect.left + rect.width / 2, rect.top));
      }}
      onBlur={() => hover(null)}
      onMouseLeave={() => hover(null)}
    >
      <ScoreRingSvg value={value} ringColor={ringColor} />
      <span className="sr-only">{title}</span>
    </button>
  );
}

function statString(stat: CompositeStat, fallback = '—') {
  if (!stat?.mean) return fallback;
  const parts = [`mean ${stat.mean.toFixed(3)}`];
  if (stat.stddev != null) parts.push(`±${stat.stddev.toFixed(3)}`);
  if (stat.median != null) parts.push(`median ${stat.median.toFixed(3)}`);
  return parts.join(' · ');
}

type OverlayFrameProps = {
  x: number;
  y: number;
  title?: string;
  pinned: boolean;
  children: ReactNode;
  onPin: () => void;
  onClose: () => void;
  nav?: ReactNode;
};

function OverlayFrame({ x, y, title, pinned, children, onPin, onClose, nav }: OverlayFrameProps) {
  return (
    <div
      className="fixed z-30 min-w-60 max-w-72 rounded-md border p-2.5 text-[11px]"
      style={{
        left: Math.min(x + 14, window.innerWidth - 300),
        top: Math.min(y + 14, window.innerHeight - 180),
        borderColor: C.selectedBorder,
        background: C.surface,
        color: C.fg3,
      }}
    >
      <div className="mb-2 flex items-start justify-between gap-2">
        {title && <div className="min-w-0 truncate text-[11px]" style={{ color: C.fg4 }}>{title}</div>}
        <div className="ml-auto flex items-center gap-1.5">
          {nav}
          <button
            type="button"
            aria-label={pinned ? 'Unpin overlay' : 'Pin overlay'}
            className="inline-flex size-5 items-center justify-center rounded border text-[10px] leading-none"
            onClick={(event) => {
              event.preventDefault();
              event.stopPropagation();
              onPin();
            }}
            title="[P]"
          >
            {pinned ? <Pin size={11} /> : <PinOff size={11} />}
          </button>
          <button
            type="button"
            aria-label="Close overlay"
            className="inline-flex size-5 items-center justify-center rounded border text-[11px] font-medium leading-none"
            onClick={(event) => {
              event.stopPropagation();
              onClose();
            }}
          >
            ×
          </button>
        </div>
      </div>
      {children}
    </div>
  );
}

const FINDING_KIND = {
  issue: {
    label: 'Issue',
    symbol: '!',
    color: C.red,
    border: C.red,
    bg: 'rgba(248, 113, 113, 0.18)',
  },
  good: {
    label: 'Good',
    symbol: '✓',
    color: C.green,
    border: C.green,
    bg: 'rgba(34, 197, 94, 0.18)',
  },
  note: {
    label: 'Note',
    symbol: 'i',
    color: C.cyan,
    border: C.cyan,
    bg: 'rgba(56, 189, 248, 0.16)',
  },
} as const;

type FindingKind = keyof typeof FINDING_KIND;
type FindingPanelState = {
  rowKey: string;
  kind: FindingKind;
  findings: ExperimentRecord['findings'];
  activeIndex: number;
  x: number;
  y: number;
  pinned: boolean;
};

const FINDING_SEVERITY: Record<string, number> = {
  'failed-gate': 100,
  'missing-required-command': 96,
  'requirements-gap': 92,
  'sample-adequacy': 86,
  'rerun-target': 82,
  'unscored-run': 80,
  'performance-gate': 75,
  'workflow-anomaly': 72,
  'repeat-variance': 70,
  'resource-outlier': 58,
  'judge-review': 54,
  'requirements-satisfied': 40,
};

function findingSeverity(category = '') {
  return FINDING_SEVERITY[category] ?? 10;
}

function sortFindingsByInterest(a: ExperimentRecord['findings'][number], b: ExperimentRecord['findings'][number]) {
  const kindOrder: Record<string, number> = { issue: 3, good: 2, note: 1 };
  const order = (kindOrder[b.kind] ?? 0) - (kindOrder[a.kind] ?? 0);
  if (order !== 0) return order;
  const sev = findingSeverity(b.category) - findingSeverity(a.category);
  if (sev !== 0) return sev;
  return a.category.localeCompare(b.category);
}

function findingTooltipLines(item: ExperimentRecord['findings'][number]) {
  const lines = [`kind: ${FINDING_KIND[item.kind].label}`, `category: ${item.category}`, item.title, item.detail];
  for (const evidence of item.evidence) {
    const detail = evidence.detail ? ` — ${evidence.detail}` : '';
    lines.push(`${evidence.source}:${evidence.reference}${detail}`);
  }
  return lines;
}

function findingEvidenceLines(item: ExperimentRecord['findings'][number]) {
  const lines = [`kind: ${FINDING_KIND[item.kind].label}`, `category: ${item.category}`];
  for (const evidence of item.evidence) {
    const detail = evidence.detail ? ` — ${evidence.detail}` : '';
    lines.push(`${evidence.source}:${evidence.reference}${detail}`);
  }
  return lines;
}

function eventCoords(event: FindingEvent) {
  if (typeof event.clientX === 'number' && typeof event.clientY === 'number') {
    return { x: event.clientX, y: event.clientY };
  }
  const rect = event.currentTarget.getBoundingClientRect();
  return { x: rect.left + rect.width / 2, y: rect.top + rect.height };
}

function findingPanelKey(experimentKey: string, kind: FindingKind) {
  return `${experimentKey}:${kind}`;
}

type ArmFilterMap = Record<string, string[]>;

function formatFamilyMenuLabel(allSelected: boolean, families: string[]) {
  if (allSelected) return 'all problems';
  if (families.length === 1) return families[0];
  if (families.length > 0) return `${families.length} problems`;
  return 'all problems';
}

function formatArmMenuLabel(allSelected: boolean, arms: string[], hasHidden: boolean) {
  if (allSelected) return 'all arms';
  if (arms.length === 0) return 'no arms';
  if (!hasHidden) return `arm ${arms[0]}`;
  if (arms.length === 1) return `arm ${arms[0]}`;
  return `${arms.length} arms`;
}

function findMissingArmLabel(arms: string[], selected: string[]) {
  return arms.some((arm) => !selected.includes(arm));
}

function experimentRowKey(exp: ExperimentRecord) {
  return `${exp.experiment_id}|${compactSpec(exp.agent_spec)}|${exp.arm ?? ''}`;
}

function armSortValue(arm?: string | null) {
  if (!arm) return 0;
  const match = arm.match(/\d+/g);
  if (!match?.length) return 0;
  return Number(match.join('')) || 0;
}

function topDeliveryScore(experiments: ExperimentRecord[]) {
  let best = -1;

  for (const exp of experiments) {
    const score = findabilityScore(exp.aggregate.composite_score?.mean, exp.aggregate.quality_score?.mean);
    if (score == null) continue;
    if (score > best) {
      best = score;
    }
  }

  return best;
}


function patternDemoOutcome(pass: number, fail: number): MetricOutcome {
  const sample = pass + fail;
  return {
    pass_rate: sample > 0 ? pass / sample : 0,
    mean_score: sample > 0 ? pass / sample : 0,
    sample_size: sample,
    pass_count: pass,
    fail_count: fail,
  };
}

function withPatternDemoData(experiments: ExperimentRecord[]) {
  const targetFamily = 'skill-benchmark-coding-test';
  const hasTarget = experiments.some((exp) => exp.synthetic && exp.problem === targetFamily);
  if (!hasTarget) return experiments;

  const patternByArm: Record<string, Record<string, MetricOutcome>> = {
    v001: {
      'code-quality': patternDemoOutcome(1, 2),
      functional: patternDemoOutcome(3, 0),
      'resource-efficiency': patternDemoOutcome(3, 0),
    },
    v002: {
      'code-quality': patternDemoOutcome(1, 2),
      functional: patternDemoOutcome(3, 0),
      'resource-efficiency': patternDemoOutcome(2, 1),
    },
    v003: {
      'code-quality': patternDemoOutcome(3, 0),
      functional: patternDemoOutcome(3, 0),
      'resource-efficiency': patternDemoOutcome(1, 2),
    },
  };

  return experiments.map((exp) => {
    const overrides = exp.synthetic && exp.problem === targetFamily && exp.arm ? patternByArm[exp.arm] : undefined;
    if (!overrides) return exp;
    return {
      ...exp,
      aggregate: {
        ...exp.aggregate,
        metric_outcomes: {
          ...(exp.aggregate.metric_outcomes ?? {}),
          ...overrides,
        },
      },
    };
  });
}

function compareExperimentRank(left: number[], right: number[]) {
  for (let i = 0; i < Math.max(left.length, right.length); i += 1) {
    const lhs = left[i] ?? 0;
    const rhs = right[i] ?? 0;
    if (lhs === rhs) continue;
    return lhs > rhs ? -1 : 1;
  }
  return 0;
}

function experimentRankKey(exp: ExperimentRecord) {
  const composite = findabilityScore(exp.aggregate.composite_score?.mean, exp.aggregate.quality_score?.mean);
  const repeatScore = repeatabilityValue(exp.aggregate.composite_score?.stddev ?? null);
  const scoredRuns = exp.aggregate.run_count_scored ?? 0;
  const totalRuns = exp.aggregate.run_count_total ?? 0;
  const sampleScore = confidenceScore(scoredRuns, totalRuns);

  return [
    composite == null ? -1 : Math.max(0, Math.min(1, composite)),
    repeatScore == null ? -1 : repeatScore,
    sampleScore == null ? -1 : sampleScore,
    scoredRuns,
    totalRuns,
    armSortValue(exp.arm),
  ];
}

function isKnownFindingKind(value: string): value is FindingKind {
  return value === 'issue' || value === 'good' || value === 'note';
}

function clusterFindings(findings: ExperimentRecord['findings']) {
  const orderedKinds: FindingKind[] = ['issue', 'good', 'note'];
  const sorted = [...findings].sort(sortFindingsByInterest);
  const buckets = new Map<FindingKind, ExperimentRecord['findings']>();

  for (const finding of sorted) {
    if (!isKnownFindingKind(finding.kind)) continue;
    const list = buckets.get(finding.kind) ?? [];
    list.push(finding);
    buckets.set(finding.kind, list);
  }

  return orderedKinds
    .map((kind) => {
      const bucket = buckets.get(kind);
      if (!bucket?.length) return null;
      return { kind, findings: bucket };
    })
    .filter(Boolean) as Array<{ kind: FindingKind; findings: ExperimentRecord['findings'] }>;
}

function FindingClusterBadge({
  kind,
  findings,
  onOpen,
  onClose,
  onPin,
}: {
  kind: FindingKind;
  findings: ExperimentRecord['findings'];
  onOpen: (event: FindingEvent, findings: ExperimentRecord['findings'], kind: FindingKind) => void;
  onClose: () => void;
  onPin: (event: FindingEvent, findings: ExperimentRecord['findings'], kind: FindingKind) => void;
}) {
  const config = FINDING_KIND[kind];
  const title = config.label;

  return (
    <button
      type="button"
      aria-label={`${config.label} findings (${findings.length})`}
      className="relative inline-flex size-4 rotate-45 items-center justify-center rounded-none border text-[9px] font-bold transition focus-visible:outline-none focus-visible:ring-2 "
      style={{ color: config.color, border: `1px solid ${config.border}`, background: config.bg, opacity: 0.7 }}
      onMouseEnter={(event) => onOpen(event, findings, kind)}
      onMouseMove={(event) => onOpen(event, findings, kind)}
      onMouseLeave={onClose}
      onMouseDown={(event) => {
        event.preventDefault();
        event.stopPropagation();
        onPin(event, findings, kind);
      }}
      onKeyDown={(event) => {
        if (event.key === 'p' || event.key === 'P') {
          event.preventDefault();
          onPin(event, findings, kind);
        }
      }}
    >
      <span className="-rotate-45 transform">{config.symbol}</span>
      <span className="sr-only">{`${title} findings ${findings.length}`}</span>
    </button>
  );
}

type FamilyArmGroup = { arm: string; exps: ExperimentRecord[] };
type FamilyEntry = { family: string; arms: FamilyArmGroup[] };

function getLatestArm(arms: Array<{ arm: string }>): string {
  if (arms.length === 0) return 'unknown';
  return [...arms].sort((a, b) => a.arm.localeCompare(b.arm)).at(-1)?.arm ?? 'unknown';
}

function groupExperimentsByFamily(experiments: ExperimentRecord[]): FamilyEntry[] {
  const groups = new Map<string, Map<string, ExperimentRecord[]>>();
  for (const exp of experiments) {
    const family = exp.problem ?? 'unknown';
    const arm = exp.arm ?? 'unknown';
    const arms = groups.get(family) ?? new Map<string, ExperimentRecord[]>();
    const list = arms.get(arm) ?? [];
    list.push(exp);
    arms.set(arm, list);
    groups.set(family, arms);
  }
  return [...groups.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([family, armMap]) => ({
      family,
      arms: [...armMap.entries()]
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([arm, exps]) => ({ arm, exps: exps.sort((a, b) => (b.arm ?? '').localeCompare(a.arm ?? '')) })),
    }));
}

function familyImprovementDelta(entry: FamilyEntry): { improvement: number; delivery: number } {
  const sortedArms = [...entry.arms].sort((a, b) => armSortValue(a.arm) - armSortValue(b.arm));
  const current = sortedArms.at(-1);
  const previous = sortedArms.length > 1 ? sortedArms.at(-2) : undefined;
  const delivery = topDeliveryScore(current?.exps ?? []);
  const previousBest = previous ? topDeliveryScore(previous.exps) : -1;
  return { improvement: delivery - previousBest, delivery };
}

function compareFamilies(left: FamilyEntry, right: FamilyEntry, mode: 'most_recent' | 'arm_improvement'): number {
  if (mode === 'most_recent') {
    const delta = armSortValue(right.arms.at(-1)?.arm) - armSortValue(left.arms.at(-1)?.arm);
    return delta !== 0 ? delta : left.family.localeCompare(right.family);
  }
  const leftStats = familyImprovementDelta(left);
  const rightStats = familyImprovementDelta(right);
  if (leftStats.improvement !== rightStats.improvement) return rightStats.improvement - leftStats.improvement;
  if (leftStats.delivery !== rightStats.delivery) return rightStats.delivery - leftStats.delivery;
  return left.family.localeCompare(right.family);
}

function outputMeanForExp(exp: ExperimentRecord, runsById: Map<string, RunRecord>): number | null {
  const values = exp.run_ids
    .map((id) => runsById.get(id)?.total_output_tokens)
    .filter((value): value is number => typeof value === 'number');
  if (values.length === 0) return null;
  return values.reduce((total, value) => total + value, 0) / values.length;
}

function spendForExp(exp: ExperimentRecord, runsById: Map<string, RunRecord>): number {
  const input = exp.aggregate.uncached_input_tokens?.mean;
  return input == null ? Number.POSITIVE_INFINITY : input + (outputMeanForExp(exp, runsById) ?? 0);
}

function armTrustScore(aggregate: ExperimentRecord['aggregate']): number {
  return confidenceScore(aggregate.run_count_scored ?? 0, aggregate.run_count_total ?? 0);
}

function armRowRankKeys(row: { arm: string; exp: ExperimentRecord }, runsById: Map<string, RunRecord>): number[] {
  const { aggregate } = row.exp;
  const score = findabilityScore(aggregate.composite_score?.mean, aggregate.quality_score?.mean) ?? -1;
  const runtime = aggregate.duration_sec?.mean ?? Infinity;
  const stability = repeatabilityValue(aggregate.composite_score?.stddev ?? null) ?? -1;
  return [-score, runtime, spendForExp(row.exp, runsById), -stability, -armTrustScore(aggregate), armSortValue(row.arm)];
}

function compareArmRowOutcome(
  left: { arm: string; exp: ExperimentRecord },
  right: { arm: string; exp: ExperimentRecord },
  runsById: Map<string, RunRecord>,
): number {
  const leftKeys = armRowRankKeys(left, runsById);
  const rightKeys = armRowRankKeys(right, runsById);
  for (let i = 0; i < leftKeys.length; i += 1) {
    const diff = leftKeys[i] - rightKeys[i];
    if (diff !== 0) return diff;
  }
  return 0;
}

function movementDelta(before: number | null | undefined, after: number | null | undefined): number | null {
  return before == null || after == null ? null : after - before;
}

function formatMovement(value: number, kind: 'outcome' | 'runtime' | 'spend'): string {
  const sign = value > 0 ? '+' : '';
  if (kind === 'outcome') return `${sign}${value.toFixed(3)}`;
  if (kind === 'runtime') return `${sign}${value.toFixed(1)}s`;
  return `${sign}${Math.round(value).toLocaleString()}`;
}

function MovementValue({
  value,
  kind,
  higherIsBetter,
}: {
  value: number | null;
  kind: 'outcome' | 'runtime' | 'spend';
  higherIsBetter: boolean;
}) {
  if (value == null || value === 0) {
    return <span className="num inline-flex items-center text-[11px] font-semibold" style={{ color: C.fg1 }}>-</span>;
  }
  const improved = higherIsBetter ? value > 0 : value < 0;
  return (
    <span className="num inline-flex items-center gap-1 text-[11px] font-semibold" style={{ color: improved ? C.green : C.red }}>
      <span className="text-[15px] leading-none" aria-hidden>{value > 0 ? '↑' : '↓'}</span>
      <span>{formatMovement(value, kind)}</span>
    </span>
  );
}

function formatRuntimeMean(seconds?: number | null): string {
  return seconds == null ? '—' : `${(seconds / 60).toFixed(1)}m`;
}

function formatTokenMean(tokens?: number | null): string {
  return tokens == null ? '—' : Math.round(tokens).toLocaleString();
}

function syncSelectedArms(current: ArmFilterMap, families: FamilyEntry[]): ArmFilterMap {
  const next: ArmFilterMap = { ...current };
  const familySet = new Set(families.map((entry) => entry.family));
  let changed = false;
  for (const { family, arms } of families) {
    const armIdSet = new Set(arms.map((arm) => arm.arm));
    const validCurrent = next[family]?.filter((arm) => armIdSet.has(arm));
    if (validCurrent && validCurrent.length > 0) {
      next[family] = validCurrent;
    } else {
      next[family] = [getLatestArm(arms)];
      changed = true;
    }
  }
  for (const currentFamily of Object.keys(next)) {
    if (!familySet.has(currentFamily)) {
      delete next[currentFamily];
      changed = true;
    }
  }
  return !changed && families.every((entry) => next[entry.family] != null) ? current : next;
}

function syncSelectedFamilies(current: string[], families: FamilyEntry[]): string[] {
  const allToken = '__all_problems__';
  const currentSet = new Set(current);
  if (currentSet.has(allToken)) return [allToken];
  const availableSet = new Set(families.map((entry) => entry.family));
  const next = current.filter((family) => availableSet.has(family));
  if (next.length === 0) return [];
  return next.length === current.length && next.every((family) => currentSet.has(family)) ? current : next;
}

function useFindingPanels(clearHoverTooltip: () => void) {
  const [findingPanel, setFindingPanel] = useState<FindingPanelState | null>(null);
  const [pinnedFindingPanels, setPinnedFindingPanels] = useState<FindingPanelState[]>([]);

  useEffect(() => {
    if (!findingPanel?.pinned) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setFindingPanel(null);
      else if (event.key === 'p' || event.key === 'P') {
        setFindingPanel((cur) => (cur?.pinned ? { ...cur, pinned: false } : cur));
      } else if ((event.key === 'ArrowLeft' || event.key === 'ArrowRight') && findingPanel.findings.length > 1) {
        event.preventDefault();
        const delta = event.key === 'ArrowRight' ? 1 : -1;
        setFindingPanel((cur) =>
          cur?.pinned ? { ...cur, activeIndex: (cur.activeIndex + delta + cur.findings.length) % cur.findings.length } : cur,
        );
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [findingPanel]);

  const openFindingPanel = useCallback((
    event: FindingEvent,
    experimentKey: string,
    findings: ExperimentRecord['findings'],
    kind: FindingKind,
  ) => {
    const coords = eventCoords(event);
    setFindingPanel((cur) => {
      const same = cur?.pinned && cur.rowKey === experimentKey && cur.kind === kind;
      return {
        rowKey: experimentKey,
        kind,
        findings,
        activeIndex: Math.max(0, Math.min(same ? cur.activeIndex : 0, findings.length - 1)),
        x: coords.x,
        y: coords.y,
        pinned: false,
      };
    });
  }, []);

  const closeFindingPanel = useCallback((experimentKey: string, kind?: FindingKind) => {
    setFindingPanel((cur) => (cur?.rowKey === experimentKey && (kind == null || cur.kind === kind) ? null : cur));
  }, []);

  const openPinnedFindingPanel = useCallback((
    event: FindingEvent,
    experimentKey: string,
    findings: ExperimentRecord['findings'],
    kind: FindingKind,
  ) => {
    const coords = eventCoords(event);
    clearHoverTooltip();
    setFindingPanel(null);
    setPinnedFindingPanels((cur) => {
      const key = findingPanelKey(experimentKey, kind);
      const exists = cur.some((panel) => findingPanelKey(panel.rowKey, panel.kind) === key);
      if (exists) return cur.filter((panel) => findingPanelKey(panel.rowKey, panel.kind) !== key);
      return [...cur, { rowKey: experimentKey, kind, findings, activeIndex: 0, ...coords, pinned: true }];
    });
  }, [clearHoverTooltip]);

  const moveFindingPanel = useCallback((delta: number) => {
    setFindingPanel((cur) =>
      cur && cur.findings.length > 1 ? { ...cur, activeIndex: (cur.activeIndex + delta + cur.findings.length) % cur.findings.length } : cur,
    );
  }, []);

  const movePinnedFindingPanel = useCallback((experimentKey: string, kind: FindingKind, delta: number) => {
    setPinnedFindingPanels((cur) =>
      cur.map((panel) =>
        panel.rowKey === experimentKey && panel.kind === kind && panel.findings.length > 1
          ? { ...panel, activeIndex: (panel.activeIndex + delta + panel.findings.length) % panel.findings.length }
          : panel,
      ),
    );
  }, []);

  const closePinnedFindingPanel = useCallback((experimentKey: string, kind: FindingKind) => {
    setPinnedFindingPanels((cur) => cur.filter((panel) => panel.rowKey !== experimentKey || panel.kind !== kind));
  }, []);

  return {
    findingPanel,
    pinnedFindingPanels,
    setFindingPanel,
    setPinnedFindingPanels,
    openFindingPanel,
    closeFindingPanel,
    openPinnedFindingPanel,
    moveFindingPanel,
    movePinnedFindingPanel,
    closePinnedFindingPanel,
  };
}

type WireframeArmRowProps = {
  arm: string;
  exp: ExperimentRecord;
  previousExp: ExperimentRecord | undefined;
  runsById: Map<string, RunRecord>;
  isWinner: boolean;
  isRunnerUp: boolean;
  isExpanded: boolean;
  onToggleExpanded: (key: string) => void;
  onTooltip: (payload: HoverPayload | null) => void;
  onPinTooltip: (payload: HoverPayload) => void;
  onOpenFinding: (event: FindingEvent, key: string, findings: ExperimentRecord['findings'], kind: FindingKind) => void;
  onCloseFinding: (key: string, kind?: FindingKind) => void;
  onPinFinding: (event: FindingEvent, key: string, findings: ExperimentRecord['findings'], kind: FindingKind) => void;
};

function rowLeftBorder(isWinner: boolean, isRunnerUp: boolean): string {
  if (isWinner) return `3px solid ${C.orange}`;
  if (isRunnerUp) return `3px solid ${C.fg1}`;
  return '3px solid transparent';
}

function ArmSpecCell({ arm, agentSpec, isExpanded, isWinner, isRunnerUp }: { arm: string; agentSpec: string; isExpanded: boolean; isWinner: boolean; isRunnerUp: boolean }) {
  return (
    <td className="max-w-52 px-2.5 py-2">
      <div className="flex items-start gap-2 truncate text-xs" style={{ color: C.fg4 }} title={agentSpec}>
        <ChevronRight className="mt-0.5 size-3 shrink-0 transition-transform" style={{ color: C.fg1, transform: isExpanded ? 'rotate(90deg)' : 'rotate(0deg)' }} />
        <div className="min-w-0">
          <div className="flex items-center gap-2 truncate">
            <span className="truncate">{compactSpec(agentSpec)}</span>
            {isWinner && <Trophy className="shrink-0" size={15} style={{ color: C.orange }} aria-label="Top scoring experiment in visible problem rows" />}
            {isRunnerUp && <Trophy className="shrink-0" size={15} style={{ color: '#C0C0C0' }} aria-label="Runner-up experiment in visible problem rows" />}
          </div>
          <div className="num mt-0.5 text-[10px]" style={{ color: C.fg1 }}>arm {arm}</div>
        </div>
      </div>
    </td>
  );
}

function outcomeRingTooltip(composite: number | null, scored: number, total: number, stat: CompositeStat): string[] {
  return [`mean: ${composite == null ? '—' : composite.toFixed(3)}`, `runs scored: ${scored}/${total}`, statString(stat)];
}

function stabilityRingTooltip(stddev: number | null, repeatScore: number | null, scored: number): string[] {
  return [
    `stddev: ${stddev?.toFixed(3) ?? '—'}`,
    `repeat score: ${repeatScore == null ? '—' : repeatScore.toFixed(2)}`,
    `scored runs: ${scored}`,
  ];
}

function trustRingTooltip(exp: ExperimentRecord, confidence: number, total: number): string[] {
  const ratio = total > 0 ? `${(confidence * 100).toFixed(0)}%` : '—';
  return [
    `preferred met: ${exp.sample.preferred_met ? 'true' : 'false'}`,
    `minimum met: ${exp.sample.minimum_met ? 'true' : 'false'}`,
    `scored ratio: ${ratio}`,
    `unscored: ${exp.aggregate.unscored_count ?? 0}`,
  ];
}

function ArmMetricRingCells({
  experimentKey,
  exp,
  outcomeMove,
  onTooltip,
  onPinTooltip,
}: {
  experimentKey: string;
  exp: ExperimentRecord;
  outcomeMove: number | null;
  onTooltip: (payload: HoverPayload | null) => void;
  onPinTooltip: (payload: HoverPayload) => void;
}) {
  const { aggregate } = exp;
  const composite = findabilityScore(aggregate.composite_score?.mean, aggregate.quality_score?.mean);
  const stddev = aggregate.composite_score?.stddev ?? null;
  const repeatScore = repeatabilityValue(stddev);
  const scoredRuns = aggregate.run_count_scored ?? 0;
  const totalRuns = aggregate.run_count_total ?? 0;
  const confidence = confidenceScore(scoredRuns, totalRuns);
  return (
    <Fragment>
      <td className="w-24 px-2.5 py-2">
        <div className="flex items-center justify-start gap-2">
          <ScoreRing id={`${experimentKey}-outcome`} score={composite} title="Outcome score" ringColor={deliveryRingColor(composite)} tooltip={outcomeRingTooltip(composite, scoredRuns, totalRuns, aggregate.composite_score)} hover={onTooltip} onMove={onTooltip} onPin={onPinTooltip} />
          <MovementValue value={outcomeMove} kind="outcome" higherIsBetter />
        </div>
      </td>
      <td className="w-20 px-2.5 py-2">
        <div className="flex items-center justify-center">
          <ScoreRing id={`${experimentKey}-stability`} score={repeatScore} title="Stability" ringColor={repeatabilityRingColor(stddev)} tooltip={stabilityRingTooltip(stddev, repeatScore, scoredRuns)} hover={onTooltip} onMove={onTooltip} onPin={onPinTooltip} />
        </div>
      </td>
      <td className="w-20 px-2.5 py-2">
        <div className="flex items-center justify-center">
          <ScoreRing id={`${experimentKey}-sample-quality`} score={confidence} title="Trust" ringColor={confidenceRingColor(exp.sample)} tooltip={trustRingTooltip(exp, confidence, totalRuns)} hover={onTooltip} onMove={onTooltip} onPin={onPinTooltip} />
        </div>
      </td>
    </Fragment>
  );
}

function ArmPaceAndSpendCells({ exp, previousExp, runsById }: { exp: ExperimentRecord; previousExp: ExperimentRecord | undefined; runsById: Map<string, RunRecord> }) {
  const outputMean = outputMeanForExp(exp, runsById);
  const inputMean = exp.aggregate.uncached_input_tokens?.mean ?? null;
  const runtimeMove = movementDelta(previousExp?.aggregate.duration_sec?.mean, exp.aggregate.duration_sec?.mean);
  const inputMove = movementDelta(previousExp?.aggregate.uncached_input_tokens?.mean, inputMean);
  const outputMove = movementDelta(previousExp ? outputMeanForExp(previousExp, runsById) : null, outputMean);
  return (
    <Fragment>
      <td className="w-24 px-2.5 py-2">
        <div className="num inline-flex items-center justify-start gap-2 text-[11px]">
          <span style={{ color: C.fg3 }}>{formatRuntimeMean(exp.aggregate.duration_sec?.mean)}</span>
          <MovementValue value={runtimeMove} kind="runtime" higherIsBetter={false} />
        </div>
      </td>
      <td className="w-24 px-2.5 py-2">
        <div className="num inline-flex items-center justify-start gap-2 text-[11px]">
          <span style={{ color: C.fg3 }}>{formatTokenMean(inputMean)}</span>
          <MovementValue value={inputMove} kind="spend" higherIsBetter={false} />
        </div>
      </td>
      <td className="w-24 px-2.5 py-2">
        <div className="num inline-flex items-center justify-start gap-2 text-[11px]">
          <span style={{ color: C.fg3 }}>{formatTokenMean(outputMean)}</span>
          <MovementValue value={outputMove} kind="spend" higherIsBetter={false} />
        </div>
      </td>
    </Fragment>
  );
}

function ArmFindingsCell({
  experimentKey,
  findings,
  onOpenFinding,
  onCloseFinding,
  onPinFinding,
}: {
  experimentKey: string;
  findings: ExperimentRecord['findings'];
  onOpenFinding: (event: FindingEvent, key: string, findings: ExperimentRecord['findings'], kind: FindingKind) => void;
  onCloseFinding: (key: string, kind?: FindingKind) => void;
  onPinFinding: (event: FindingEvent, key: string, findings: ExperimentRecord['findings'], kind: FindingKind) => void;
}) {
  const clusters = clusterFindings(findings);
  return (
    <td className="px-2.5 py-2" onMouseLeave={() => onCloseFinding(experimentKey)} style={{ color: C.fg1 }}>
      <div className="flex items-center justify-start gap-3">
        {clusters.length === 0 && <span className="text-[10px]" style={{ color: C.fg0 }}>No findings</span>}
        {clusters.map(({ kind, findings: group }) => (
          <FindingClusterBadge
            key={`${experimentKey}-${kind}`}
            kind={kind}
            findings={group}
            onOpen={(event, groupFindings, groupKind) => onOpenFinding(event, experimentKey, groupFindings, groupKind)}
            onClose={() => onCloseFinding(experimentKey, kind)}
            onPin={(event, groupFindings, groupKind) => onPinFinding(event, experimentKey, groupFindings, groupKind)}
          />
        ))}
      </div>
    </td>
  );
}

function WireframeArmRow(props: WireframeArmRowProps) {
  const experimentKey = experimentRowKey(props.exp);
  const outcomeMove = movementDelta(props.previousExp?.aggregate.composite_score?.mean, props.exp.aggregate.composite_score?.mean);
  return (
    <Fragment>
      <tr
        className="cursor-pointer border-b transition "
        style={{ borderColor: C.rowBorder, background: props.isExpanded ? C.subtle : 'transparent', borderLeft: rowLeftBorder(props.isWinner, props.isRunnerUp) }}
        onClick={() => props.onToggleExpanded(experimentKey)}
      >
        <ArmSpecCell arm={props.arm} agentSpec={props.exp.agent_spec} isExpanded={props.isExpanded} isWinner={props.isWinner} isRunnerUp={props.isRunnerUp} />
        <ArmMetricRingCells experimentKey={experimentKey} exp={props.exp} outcomeMove={outcomeMove} onTooltip={props.onTooltip} onPinTooltip={props.onPinTooltip} />
        <ArmPaceAndSpendCells exp={props.exp} previousExp={props.previousExp} runsById={props.runsById} />
        <ArmFindingsCell experimentKey={experimentKey} findings={props.exp.findings} onOpenFinding={props.onOpenFinding} onCloseFinding={props.onCloseFinding} onPinFinding={props.onPinFinding} />
      </tr>
      {props.isExpanded && (
        <tr className="border-b" style={{ borderColor: C.rowBorder }}>
          <td colSpan={8} className="p-0"><WireframeExperimentExpansion exp={props.exp} /></td>
        </tr>
      )}
    </Fragment>
  );
}

type ArmFilterMenuProps = {
  family: string;
  armIds: string[];
  selected: string[];
  selectedSet: Set<string>;
  hasHiddenArms: boolean;
  isOpen: boolean;
  onToggleMenu: () => void;
  onShowAll: () => void;
  onSetArms: (updater: (current: string[]) => string[]) => void;
};

function ArmFilterDropdown({ family, armIds, selectedSet, onSetArms }: Pick<ArmFilterMenuProps, 'family' | 'armIds' | 'selectedSet' | 'onSetArms'>) {
  return (
    <div className="absolute left-0 top-full z-20 mt-1 min-w-60 rounded-md border p-2 text-xs" data-wireframe-menu>
      <label className="mb-1 flex cursor-pointer items-center gap-1.5 px-1 py-1">
        <input type="checkbox" checked={selectedSet.size === armIds.length} onChange={(event) => onSetArms(() => (event.target.checked ? armIds : []))} />
        all arms
      </label>
      {armIds.map((arm) => (
        <label key={`${family}-arm-${arm}`} className="mb-1 flex cursor-pointer items-center gap-1.5 px-1 py-1">
          <input
            type="checkbox"
            onMouseDown={(event) => event.stopPropagation()}
            checked={selectedSet.has(arm)}
            onClick={(event) => {
              const single = event.ctrlKey || event.metaKey;
              const checked = event.currentTarget.checked;
              onSetArms((cur) => (checked ? (single ? [arm] : [...new Set([...cur, arm])]) : cur.filter((v) => v !== arm)));
            }}
          />
          arm {arm}
        </label>
      ))}
    </div>
  );
}

function ArmFilterMenu({ family, armIds, selected, selectedSet, hasHiddenArms, isOpen, onToggleMenu, onShowAll, onSetArms }: ArmFilterMenuProps) {
  return (
    <div className="mt-2 flex items-center gap-2">
      <button
        type="button"
        className="inline-flex size-7 items-center justify-center rounded border"
        onClick={() => { if (hasHiddenArms) onShowAll(); }}
        aria-label={hasHiddenArms ? 'Show all arm rows' : 'All arm rows visible'}
        title={hasHiddenArms ? 'Show all arm rows' : 'All arm rows visible'}
      >
        {hasHiddenArms ? <EyeOff size={12} color={C.red} /> : <Eye size={12} color={C.fg3} />}
      </button>
      <div className="relative" data-wireframe-menu>
        <button
          type="button"
          className="h-7 min-w-60 rounded-md px-2 py-1 text-left text-xs"
          style={{ border: `1px solid ${C.border}`, background: C.input, color: C.fg4 }}
          onClick={onToggleMenu}
        >
          {formatArmMenuLabel(selectedSet.size === armIds.length, selected, hasHiddenArms)}
        </button>
        {isOpen && <ArmFilterDropdown family={family} armIds={armIds} selectedSet={selectedSet} onSetArms={onSetArms} />}
      </div>
    </div>
  );
}

type WireframeFamilySectionProps = {
  family: string;
  arms: FamilyArmGroup[];
  runs: RunRecord[];
  runsById: Map<string, RunRecord>;
  selected: string[];
  armSortMode: 'outcome' | 'agent' | 'arm';
  isArmMenuOpen: boolean;
  expandedRows: Set<string>;
  onToggleArmMenu: () => void;
  onShowAllArms: () => void;
  onSetArms: (updater: (current: string[]) => string[]) => void;
  onChangeArmSortMode: (mode: 'outcome' | 'agent' | 'arm') => void;
  onToggleExpanded: (key: string) => void;
  onTooltip: (payload: HoverPayload | null) => void;
  onColumnTooltip: (payload: HoverPayload | null) => void;
  onPinTooltip: (payload: HoverPayload) => void;
  onOpenFinding: (event: FindingEvent, key: string, findings: ExperimentRecord['findings'], kind: FindingKind) => void;
  onCloseFinding: (key: string, kind?: FindingKind) => void;
  onPinFinding: (event: FindingEvent, key: string, findings: ExperimentRecord['findings'], kind: FindingKind) => void;
};

type ArmRowEntry = { arm: string; exp: ExperimentRecord };

function sortArmRows(rows: ArmRowEntry[], armSortMode: 'outcome' | 'agent' | 'arm', runsById: Map<string, RunRecord>): ArmRowEntry[] {
  return [...rows].sort((left, right) => {
    if (armSortMode === 'agent') {
      const agentSort = compactSpec(left.exp.agent_spec).localeCompare(compactSpec(right.exp.agent_spec));
      if (agentSort !== 0) return agentSort;
    } else if (armSortMode === 'arm') {
      const armSort = armSortValue(right.arm) - armSortValue(left.arm);
      if (armSort !== 0) return armSort;
    }
    return compareArmRowOutcome(left, right, runsById);
  });
}

function FamilySectionHeader({ family, hasSynthetic, description }: { family: string; hasSynthetic: boolean; description: string }) {
  return (
    <div className="border-b px-2 py-2" style={{ borderColor: C.border }}>
      <div className="flex items-center gap-2">
        <span className="inline-block size-1.5 rounded-full" style={{ background: '#8FF5D2', boxShadow: '0 0 8px #8FF5D2' }} />
        <div className="text-[15px] font-semibold" style={{ color: C.fg4 }}>{family}</div>
        {hasSynthetic && (
          <span className="rounded border px-1 py-0.5 text-[8px] font-semibold uppercase tracking-wide" style={{ color: '#f59e0b', borderColor: '#f59e0b66', background: 'rgba(245, 158, 11, 0.16)' }}>
            synth
          </span>
        )}
      </div>
      <div className="text-[11px]" style={{ color: C.fg1 }}>{description}</div>
    </div>
  );
}

const ARM_MOVEMENT_INFO_LINES = [
  'Default order ranks the visible arm rows in this problem together.',
  'Sort priority: highest outcome, lower runtime, lower spend, higher stability, higher trust.',
  'Agent and Arm sort modes group first, then apply the same outcome ranking inside each group.',
];

const TRENDS_INFO_LINES = [
  'Problem view across all arms and agent specs.',
  'Charts use the highest outcome run for each agent spec, then cheapest, quickest, earliest run.',
];

function SectionInfoButton({ ariaLabel, title, lines, onOpen, onClose }: { ariaLabel: string; title: string; lines: string[]; onOpen: (payload: HoverPayload) => void; onClose: () => void }) {
  return (
    <button
      type="button"
      className="inline-flex size-4 items-center justify-center rounded-full border"
      style={{ color: C.fg1, borderColor: C.border }}
      aria-label={ariaLabel}
      onMouseEnter={(event) => {
        const rect = event.currentTarget.getBoundingClientRect();
        onOpen({ x: rect.left, y: rect.bottom + 4, title, lines });
      }}
      onMouseLeave={onClose}
    >
      <Info className="size-3" />
    </button>
  );
}

function ArmMovementTableHead({ onOpen, onClose }: { onOpen: (payload: HoverPayload | null) => void; onClose: () => void }) {
  const left = 'px-2.5 py-1.5 text-left text-[10px] font-medium uppercase tracking-wide';
  const center = 'px-2.5 py-1.5 text-center text-[10px] font-medium uppercase tracking-wide';
  return (
    <thead>
      <tr>
        <HeaderInfoCell label="Agent spec" className={`w-52 ${left}`} onOpen={onOpen} onClose={onClose}>Agent spec</HeaderInfoCell>
        <HeaderInfoCell label="Outcome" className={`w-24 ${left}`} onOpen={onOpen} onClose={onClose}>Outcome</HeaderInfoCell>
        <HeaderInfoCell label="Stability" className={`w-20 ${center}`} onOpen={onOpen} onClose={onClose}>Stability</HeaderInfoCell>
        <HeaderInfoCell label="Trust" className={`w-20 ${center}`} onOpen={onOpen} onClose={onClose}>Trust</HeaderInfoCell>
        <HeaderInfoCell label="Runtime" className={`w-24 ${left}`} onOpen={onOpen} onClose={onClose}>Runtime</HeaderInfoCell>
        <HeaderInfoCell label="Input" className={`w-24 ${left}`} onOpen={onOpen} onClose={onClose}>Input</HeaderInfoCell>
        <HeaderInfoCell label="Output" className={`w-24 ${left}`} onOpen={onOpen} onClose={onClose}>Output</HeaderInfoCell>
        <HeaderInfoCell label="Findings" className={left} onOpen={onOpen} onClose={onClose}>Findings</HeaderInfoCell>
      </tr>
    </thead>
  );
}

type ArmMovementCardProps = {
  props: WireframeFamilySectionProps;
  armIds: string[];
  selectedSet: Set<string>;
  hasHiddenArms: boolean;
  visibleArmRows: ArmRowEntry[];
  problemWinnerId: string | null;
  problemRunnerUpId: string | null;
  clearColumnTooltip: () => void;
};

function ArmMovementCardHeader({
  props,
  armIds,
  selectedSet,
  hasHiddenArms,
  clearColumnTooltip,
}: Pick<ArmMovementCardProps, 'props' | 'armIds' | 'selectedSet' | 'hasHiddenArms' | 'clearColumnTooltip'>) {
  return (
    <div className="border-b px-2.5 py-2.5" style={{ borderColor: C.border }}>
      <div className="flex items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 text-[15px] font-semibold" style={{ color: C.fg4 }}>
            <span className="inline-block size-1.5 rounded-full" style={{ background: C.accent, boxShadow: `0 0 8px ${C.accent}` }} />
            Arm movement
            <SectionInfoButton ariaLabel="Arm movement sort explanation" title="Outcome sorting" lines={ARM_MOVEMENT_INFO_LINES} onOpen={props.onColumnTooltip} onClose={clearColumnTooltip} />
            <span className="text-[11px] font-normal leading-4" style={{ color: C.fg0 }}>Did the outcome improve between arms</span>
          </div>
          <ArmFilterMenu family={props.family} armIds={armIds} selected={props.selected} selectedSet={selectedSet} hasHiddenArms={hasHiddenArms} isOpen={props.isArmMenuOpen} onToggleMenu={props.onToggleArmMenu} onShowAll={props.onShowAllArms} onSetArms={props.onSetArms} />
        </div>
        <div className="flex items-center gap-2">
          <label className="text-xs" style={{ color: C.fg2 }} htmlFor={`arm-sort-mode-${props.family}`}>Sort:</label>
          <select id={`arm-sort-mode-${props.family}`} value={props.armSortMode} onChange={(event) => props.onChangeArmSortMode(event.target.value as 'outcome' | 'agent' | 'arm')} className="h-7 rounded-md px-2 py-1 text-xs" style={{ border: `1px solid ${C.border}`, background: C.input, color: C.fg4 }}>
            <option value="outcome">Outcome</option>
            <option value="agent">Agent</option>
            <option value="arm">Arm</option>
          </select>
        </div>
      </div>
    </div>
  );
}

function ArmMovementCard({ props, armIds, selectedSet, hasHiddenArms, visibleArmRows, problemWinnerId, problemRunnerUpId, clearColumnTooltip }: ArmMovementCardProps) {
  return (
    <div className="overflow-hidden rounded-lg border" style={{ borderColor: C.border, background: C.surface }}>
      <ArmMovementCardHeader props={props} armIds={armIds} selectedSet={selectedSet} hasHiddenArms={hasHiddenArms} clearColumnTooltip={clearColumnTooltip} />
      <div className="overflow-x-auto">
        <table className="w-full table-auto border-collapse">
          <ArmMovementTableHead onOpen={props.onColumnTooltip} onClose={clearColumnTooltip} />
          <tbody>
            {visibleArmRows.map(({ arm, exp }) => {
              const previousArm = armIds[armIds.indexOf(arm) - 1];
              const previousExp = previousArm ? props.arms.find((entry) => entry.arm === previousArm)?.exps.find((c) => c.agent_spec === exp.agent_spec) : undefined;
              const rowKey = experimentRowKey(exp);
              return (
                <WireframeArmRow key={rowKey} arm={arm} exp={exp} previousExp={previousExp} runsById={props.runsById} isWinner={problemWinnerId === rowKey} isRunnerUp={problemRunnerUpId === rowKey} isExpanded={props.expandedRows.has(rowKey)} onToggleExpanded={props.onToggleExpanded} onTooltip={props.onTooltip} onPinTooltip={props.onPinTooltip} onOpenFinding={props.onOpenFinding} onCloseFinding={props.onCloseFinding} onPinFinding={props.onPinFinding} />
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function FamilyTrendsCard({ familyRuns, onColumnTooltip, onClearColumnTooltip }: { familyRuns: RunRecord[]; onColumnTooltip: (payload: HoverPayload) => void; onClearColumnTooltip: () => void }) {
  return (
    <div className="rounded-lg border px-0.5 py-2.5" style={{ background: C.surface, borderColor: C.border }}>
      <div className="mb-2 ml-2.5 flex items-center gap-2 text-[15px] font-semibold" style={{ color: C.fg4 }}>
        <span className="inline-block size-1.5 rounded-full" style={{ background: C.accent, boxShadow: `0 0 8px ${C.accent}` }} />
        Trends
        <SectionInfoButton ariaLabel="Trends explanation" title="Trends" lines={TRENDS_INFO_LINES} onOpen={onColumnTooltip} onClose={onClearColumnTooltip} />
        <span className="text-[11px] font-normal leading-4" style={{ color: C.fg0 }}>
          Problem view: highest outcome run for each agent spec, then cheapest, quickest, earliest run.
        </span>
      </div>
      <WireframeTradeoffScatter runs={familyRuns} borderless showSubtitle={false} />
    </div>
  );
}

const WireframeFamilySection = memo(function WireframeFamilySection(props: WireframeFamilySectionProps) {
  const hasSynthetic = props.arms.some(({ exps }) => exps.some((exp) => exp.synthetic));
  const armIds = props.arms.map((arm) => arm.arm);
  const selectedSet = new Set(props.selected);
  const hasHiddenArms = armIds.some((arm) => !selectedSet.has(arm));
  const allFamilyExps = props.arms.flatMap(({ exps }) => exps);
  const allFamilyRunIds = new Set(allFamilyExps.flatMap((exp) => exp.run_ids));
  const familyRuns = props.runs.filter((run) => allFamilyRunIds.has(run.id));
  const baseArmRows = props.arms.filter(({ arm }) => selectedSet.has(arm)).flatMap(({ arm, exps }) => exps.map((exp) => ({ arm, exp })));
  const problemRankedRows = [...baseArmRows].sort((l, r) => compareArmRowOutcome(l, r, props.runsById));
  const problemWinnerId = problemRankedRows[0] ? experimentRowKey(problemRankedRows[0].exp) : null;
  const problemRunnerUpId = problemRankedRows[1] ? experimentRowKey(problemRankedRows[1].exp) : null;
  const visibleArmRows = sortArmRows(baseArmRows, props.armSortMode, props.runsById);
  const clearColumnTooltip = () => props.onColumnTooltip(null);
  const description = (props.arms[0]?.exps[0]?.problem_meta?.description || 'Problem family').slice(0, 180);

  return (
    <section id={`family-${props.family}`} className="rounded-lg border" style={{ borderColor: C.border, background: `linear-gradient(180deg, ${C.subtleStrong}, ${C.subtle})` }}>
      <FamilySectionHeader family={props.family} hasSynthetic={hasSynthetic} description={description} />
      <div className="space-y-3 px-2 py-2" style={{ background: `repeating-linear-gradient(45deg, ${C.hatchLine} 0, ${C.hatchLine} 1px, transparent 1px, transparent 6px)` }}>
        <ArmMovementCard props={props} armIds={armIds} selectedSet={selectedSet} hasHiddenArms={hasHiddenArms} visibleArmRows={visibleArmRows} problemWinnerId={problemWinnerId} problemRunnerUpId={problemRunnerUpId} clearColumnTooltip={clearColumnTooltip} />
        <WireframePatternsMap experiments={allFamilyExps} runs={familyRuns} />
        <FamilyTrendsCard familyRuns={familyRuns} onColumnTooltip={props.onColumnTooltip} onClearColumnTooltip={clearColumnTooltip} />
      </div>
    </section>
  );
});

type WireframeToolbarProps = {
  families: FamilyEntry[];
  selectedFamilies: string[];
  hasHiddenProblems: boolean;
  openFamilyMenu: boolean;
  problemFilter: string;
  problemFilterSuggestion: string | null;
  problemSortMode: 'most_recent' | 'arm_improvement';
  onToggleFamilyMenu: () => void;
  onSetSelectedFamilies: React.Dispatch<React.SetStateAction<string[]>>;
  onChangeProblemFilter: (value: string) => void;
  onChangeSortMode: (mode: 'most_recent' | 'arm_improvement') => void;
};

function updateSelectedFamilies(cur: string[], family: string, checked: boolean, single: boolean): string[] {
  if (checked) return single ? [family] : [...new Set([...cur.filter((v) => v !== '__all_problems__'), family])];
  const next = cur.filter((v) => v !== family);
  return next.length === 0 || next.includes('__all_problems__') ? ['__all_problems__'] : next;
}

function FamilyFilterDropdown({
  families,
  allSelected,
  selectedSet,
  onSetSelectedFamilies,
}: {
  families: FamilyEntry[];
  allSelected: boolean;
  selectedSet: Set<string>;
  onSetSelectedFamilies: React.Dispatch<React.SetStateAction<string[]>>;
}) {
  return (
    <div className="absolute left-0 top-full z-20 mt-1 min-w-56 rounded-md border p-2 text-xs" data-wireframe-menu>
      <label className="mb-1 flex cursor-pointer items-center gap-1.5 px-1 py-1">
        <input type="checkbox" checked={allSelected} onChange={(event) => onSetSelectedFamilies(event.target.checked ? ['__all_problems__'] : [])} />
        all problems
      </label>
      {families.map(({ family }) => (
        <label key={family} className="mb-1 flex cursor-pointer items-center gap-1.5 px-1 py-1">
          <input
            type="checkbox"
            onMouseDown={(event) => event.stopPropagation()}
            checked={!allSelected && selectedSet.has(family)}
            onClick={(event) => onSetSelectedFamilies((cur) => updateSelectedFamilies(cur, family, event.currentTarget.checked, event.ctrlKey || event.metaKey))}
          />
          {family}
        </label>
      ))}
    </div>
  );
}

function ProblemSearchInput({
  problemFilter,
  problemFilterSuggestion,
  onChangeProblemFilter,
}: {
  problemFilter: string;
  problemFilterSuggestion: string | null;
  onChangeProblemFilter: (value: string) => void;
}) {
  return (
    <div className="relative min-w-56">
      {problemFilterSuggestion && (
        <div className="pointer-events-none absolute inset-0 h-7 rounded-md px-2 py-1 text-xs" style={{ border: '1px solid transparent', color: C.fg0 }} aria-hidden="true">
          <span style={{ visibility: 'hidden' }}>{problemFilter}</span>
          <span>{problemFilterSuggestion.slice(problemFilter.length)}</span>
        </div>
      )}
      <input
        className="relative h-7 w-full rounded-md px-2 py-1 text-xs"
        style={{ border: `1px solid ${C.border}`, background: C.input, color: C.fg4 }}
        value={problemFilter}
        placeholder="Search problem family…"
        onChange={(event) => onChangeProblemFilter(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Tab' && problemFilterSuggestion) {
            event.preventDefault();
            onChangeProblemFilter(problemFilterSuggestion);
          }
        }}
        aria-label="Problem family filter"
      />
    </div>
  );
}

function WireframeToolbar(props: WireframeToolbarProps) {
  const allSelected = props.selectedFamilies.includes('__all_problems__');
  const selectedSet = new Set(props.selectedFamilies);
  return (
    <div className="rounded-lg border p-2" style={{ borderColor: C.border, background: C.surface }}>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          className="inline-flex size-7 items-center justify-center rounded border"
          onClick={() => { if (props.hasHiddenProblems) props.onSetSelectedFamilies(['__all_problems__']); }}
          aria-label={props.hasHiddenProblems ? 'Show all problem families' : 'All problem families visible'}
          title={props.hasHiddenProblems ? 'Show all problem families' : 'All problem families visible'}
        >
          {props.hasHiddenProblems ? <EyeOff size={12} color={C.red} /> : <Eye size={12} color={C.fg3} />}
        </button>
        <div className="relative" data-wireframe-menu>
          <button type="button" className="h-7 min-w-56 rounded-md px-2 py-1 text-left text-xs" style={{ border: `1px solid ${C.border}`, background: C.input, color: C.fg4 }} onClick={props.onToggleFamilyMenu}>
            {formatFamilyMenuLabel(allSelected, props.selectedFamilies.filter((item) => item !== '__all_problems__'))}
          </button>
          {props.openFamilyMenu && <FamilyFilterDropdown families={props.families} allSelected={allSelected} selectedSet={selectedSet} onSetSelectedFamilies={props.onSetSelectedFamilies} />}
        </div>
        <ProblemSearchInput problemFilter={props.problemFilter} problemFilterSuggestion={props.problemFilterSuggestion} onChangeProblemFilter={props.onChangeProblemFilter} />
        <div className="ml-auto flex items-center gap-2">
          <label className="text-xs" style={{ color: C.fg2 }} htmlFor="problem-sort-mode">Sort:</label>
          <select id="problem-sort-mode" value={props.problemSortMode} onChange={(event) => props.onChangeSortMode(event.target.value as 'most_recent' | 'arm_improvement')} className="h-7 min-w-[250px] rounded-md px-2 py-1 text-xs" style={{ border: `1px solid ${C.border}`, background: C.input, color: C.fg4 }}>
            <option value="most_recent">latest data</option>
            <option value="arm_improvement">delivery score</option>
          </select>
        </div>
      </div>
    </div>
  );
}

function FindingPanelOverlay({
  panel,
  onMove,
  onPin,
  onClose,
}: {
  panel: FindingPanelState;
  onMove: (delta: number) => void;
  onPin: () => void;
  onClose: () => void;
}) {
  const finding = panel.findings[panel.activeIndex];
  if (!finding) return null;
  const nav = panel.findings.length > 1 ? (
    <>
      <button type="button" className="inline-flex size-5 items-center justify-center rounded border text-[10px] leading-none" onClick={(e) => { e.preventDefault(); onMove(-1); }} style={{ color: C.fg3 }} aria-label="Previous issue" title="[←]">‹</button>
      <button type="button" className="inline-flex size-5 items-center justify-center rounded border text-[10px] leading-none" onClick={(e) => { e.preventDefault(); onMove(1); }} style={{ color: C.fg3 }} aria-label="Next issue" title="[→]">›</button>
    </>
  ) : null;
  return (
    <OverlayFrame x={panel.x} y={panel.y} title={`${panel.activeIndex + 1} of ${panel.findings.length}`} pinned={panel.pinned} nav={nav} onPin={onPin} onClose={onClose}>
      <div className="text-[10px] font-medium leading-tight text-white" style={{ color: C.fg4 }}>{finding.title}</div>
      <div className="text-[10px] leading-relaxed" style={{ color: C.fg2 }}>{finding.detail}</div>
      <div className="mt-1.5 max-h-16 space-y-0.5 overflow-hidden text-[10px] opacity-90">
        {findingEvidenceLines(finding).map((line, index) => <div key={`${line}-${index}`}>{line}</div>)}
      </div>
    </OverlayFrame>
  );
}

type WireframeOverlaysProps = {
  columnTooltip: HoverPayload | null;
  tooltip: HoverPayload | null;
  pinnedTooltips: HoverPayload[];
  findingPanel: FindingPanelState | null;
  pinnedFindingPanels: FindingPanelState[];
  onClearTooltip: () => void;
  onPinTooltip: (payload: HoverPayload) => void;
  onClosePinnedTooltip: (id: string | undefined) => void;
  onPinFindingPanel: (panel: FindingPanelState) => void;
  onCloseFindingPanel: () => void;
  onMoveFindingPanel: (delta: number) => void;
  onMovePinnedFindingPanel: (rowKey: string, kind: FindingKind, delta: number) => void;
  onClosePinnedFindingPanel: (rowKey: string, kind: FindingKind) => void;
};

function WireframeOverlays(props: WireframeOverlaysProps) {
  const hoverUnpinned = props.findingPanel && !props.pinnedFindingPanels.some((p) => p.rowKey === props.findingPanel!.rowKey && p.kind === props.findingPanel!.kind);
  const activePanels = hoverUnpinned ? [...props.pinnedFindingPanels, props.findingPanel!] : props.pinnedFindingPanels;
  return (
    <>
      {props.columnTooltip && (
        <div className="pointer-events-none fixed z-30 max-w-56 rounded-md border p-2 text-[10px]" style={{ left: props.columnTooltip.x, top: props.columnTooltip.y, color: C.fg3 }}>
          <div className="mb-1 text-[11px] font-medium" style={{ color: C.fg5 }}>{props.columnTooltip.title}</div>
          {props.columnTooltip.lines.map((line) => <div key={line} className="text-[10px] leading-4" style={{ color: C.fg3 }}>{line}</div>)}
        </div>
      )}
      {activePanels.map((panel) => (
        <FindingPanelOverlay
          key={`${panel.pinned ? 'pinned' : 'hover'}-${findingPanelKey(panel.rowKey, panel.kind)}`}
          panel={panel}
          onMove={(delta) => (panel.pinned ? props.onMovePinnedFindingPanel(panel.rowKey, panel.kind, delta) : props.onMoveFindingPanel(delta))}
          onPin={() => (panel.pinned ? props.onClosePinnedFindingPanel(panel.rowKey, panel.kind) : props.onPinFindingPanel(panel))}
          onClose={() => (panel.pinned ? props.onClosePinnedFindingPanel(panel.rowKey, panel.kind) : props.onCloseFindingPanel())}
        />
      ))}
      {props.tooltip && !props.pinnedTooltips.some((item) => item.id === props.tooltip!.id) && (
        <OverlayFrame x={props.tooltip.x} y={props.tooltip.y} title={props.tooltip.title} pinned={false} onPin={() => props.onPinTooltip(props.tooltip!)} onClose={props.onClearTooltip}>
          {props.tooltip.lines.map((line) => <div key={line} className="text-[10px]" style={{ color: C.fg2 }}>{line}</div>)}
        </OverlayFrame>
      )}
      {props.pinnedTooltips.map((item) => (
        <OverlayFrame key={item.id} x={item.x} y={item.y} title={item.title} pinned onPin={() => props.onClosePinnedTooltip(item.id)} onClose={() => props.onClosePinnedTooltip(item.id)}>
          {item.lines.map((line) => <div key={line} className="text-[10px]" style={{ color: C.fg2 }}>{line}</div>)}
        </OverlayFrame>
      ))}
    </>
  );
}

function useDismissMenusOnOutsidePointerDown(onDismiss: () => void) {
  useEffect(() => {
    const onPointerDown = (event: PointerEvent) => {
      if (!(event.target instanceof Element) || !event.target.closest('[data-wireframe-menu]')) onDismiss();
    };
    window.addEventListener('pointerdown', onPointerDown);
    return () => window.removeEventListener('pointerdown', onPointerDown);
  }, [onDismiss]);
}

function useWireframePageState(experiments: ExperimentRecord[]) {
  const [problemFilter, setProblemFilter] = useState('');
  const [selectedFamilies, setSelectedFamilies] = useState<string[]>(['__all_problems__']);
  const [expandedRows, setExpandedRows] = useState<Set<string>>(new Set());
  const [openFamilyMenu, setOpenFamilyMenu] = useState(false);
  const [openArmMenu, setOpenArmMenu] = useState<string | null>(null);
  const [selectedArms, setSelectedArms] = useState<ArmFilterMap>({});
  const [problemSortMode, setProblemSortMode] = useState<'most_recent' | 'arm_improvement'>('most_recent');
  const [armSortModes, setArmSortModes] = useState<Record<string, 'outcome' | 'agent' | 'arm'>>({});
  const families = useMemo(() => groupExperimentsByFamily(experiments), [experiments]);

  useEffect(() => setSelectedArms((cur) => syncSelectedArms(cur, families)), [families]);
  useEffect(() => setSelectedFamilies((cur) => syncSelectedFamilies(cur, families)), [families]);
  useDismissMenusOnOutsidePointerDown(useCallback(() => { setOpenFamilyMenu(false); setOpenArmMenu(null); }, []));

  const filteredFamilies = useMemo(() => {
    const search = problemFilter.trim().toLowerCase();
    const familySet = selectedFamilies.includes('__all_problems__') || selectedFamilies.length === 0 ? null : new Set(selectedFamilies);
    return families
      .filter(({ family }) => (familySet == null || familySet.has(family)) && (!search || family.toLowerCase().includes(search)))
      .sort((left, right) => compareFamilies(left, right, problemSortMode));
  }, [families, selectedFamilies, problemFilter, problemSortMode]);

  const problemFilterSuggestion = useMemo(() => {
    const q = problemFilter.trim().toLowerCase();
    return q ? families.find(({ family }) => family.toLowerCase().startsWith(q) && family.toLowerCase() !== q)?.family ?? null : null;
  }, [families, problemFilter]);

  const toggleExpanded = useCallback((key: string) => {
    setExpandedRows((prev) => { const next = new Set(prev); if (next.has(key)) next.delete(key); else next.add(key); return next; });
  }, []);

  return {
    families, filteredFamilies, problemFilter, setProblemFilter, problemFilterSuggestion,
    selectedFamilies, setSelectedFamilies, expandedRows, toggleExpanded,
    openFamilyMenu, setOpenFamilyMenu, openArmMenu, setOpenArmMenu,
    selectedArms, setSelectedArms, problemSortMode, setProblemSortMode, armSortModes, setArmSortModes,
    hasHiddenProblems: !selectedFamilies.includes('__all_problems__') && selectedFamilies.length > 0 && selectedFamilies.length < families.length,
  };
}

function useWireframeTooltipState() {
  const [tooltip, setTooltip] = useRafTooltip<HoverPayload | null>(null);
  const [columnTooltip, setColumnTooltip] = useRafTooltip<HoverPayload | null>(null);
  const [pinnedTooltips, setPinnedTooltips] = useState<HoverPayload[]>([]);
  const clearTooltip = useCallback(() => setTooltip(null), [setTooltip]);
  const pinTooltip = useCallback((payload: HoverPayload) => {
    if (payload.id) setPinnedTooltips((cur) => [...cur.filter((item) => item.id !== payload.id), payload]);
  }, []);
  const closePinnedTooltip = useCallback((id: string | undefined) => {
    if (id) setPinnedTooltips((cur) => cur.filter((item) => item.id !== id));
  }, []);
  return { tooltip, setTooltip, columnTooltip, setColumnTooltip, pinnedTooltips, clearTooltip, pinTooltip, closePinnedTooltip };
}

export function WireframeExperimentsPage() {
  const query = useQuery({ queryKey: ['experiments'], queryFn: api.experiments });
  const runsQuery = useQuery({ queryKey: ['runs'], queryFn: api.runs });
  const tooltips = useWireframeTooltipState();
  const findings = useFindingPanels(tooltips.clearTooltip);
  const experiments = useMemo(() => withPatternDemoData(query.data?.experiments ?? []), [query.data]);
  const runsById = useMemo(() => new Map((runsQuery.data ?? []).map((run) => [run.id, run])), [runsQuery.data]);
  const state = useWireframePageState(experiments);

  if (query.isLoading) return <div className="flex h-full items-center justify-center text-xs" style={{ color: C.fg1 }}>Loading experiments…</div>;
  if (query.isError || !query.data) return <div className="flex h-full items-center justify-center text-xs" style={{ color: C.red }}>Failed to load experiment data.</div>;
  if (state.families.length === 0) return <div className="flex h-full items-center justify-center text-xs" style={{ color: C.fg1 }}>No data available for wireframe.</div>;

  return (
    <div className="flex flex-col gap-3 p-4">
      <WireframeToolbar
        families={state.families} selectedFamilies={state.selectedFamilies} hasHiddenProblems={state.hasHiddenProblems}
        openFamilyMenu={state.openFamilyMenu} problemFilter={state.problemFilter} problemFilterSuggestion={state.problemFilterSuggestion}
        problemSortMode={state.problemSortMode} onToggleFamilyMenu={() => state.setOpenFamilyMenu((open) => !open)}
        onSetSelectedFamilies={state.setSelectedFamilies} onChangeProblemFilter={state.setProblemFilter} onChangeSortMode={state.setProblemSortMode}
      />
      {state.filteredFamilies.map(({ family, arms }) => (
        <WireframeFamilySection
          key={family} family={family} arms={arms} runs={runsQuery.data ?? []} runsById={runsById}
          selected={state.selectedArms[family] ?? [getLatestArm(arms)]} armSortMode={state.armSortModes[family] ?? 'outcome'}
          isArmMenuOpen={state.openArmMenu === family} expandedRows={state.expandedRows}
          onToggleArmMenu={() => state.setOpenArmMenu((cur) => (cur === family ? null : family))}
          onShowAllArms={() => state.setSelectedArms((cur) => ({ ...cur, [family]: arms.map((a) => a.arm) }))}
          onSetArms={(updater) => state.setSelectedArms((cur) => ({ ...cur, [family]: updater(cur[family] ?? [getLatestArm(arms)]) }))}
          onChangeArmSortMode={(mode) => state.setArmSortModes((cur) => ({ ...cur, [family]: mode }))}
          onToggleExpanded={state.toggleExpanded} onTooltip={tooltips.setTooltip} onColumnTooltip={tooltips.setColumnTooltip}
          onPinTooltip={tooltips.pinTooltip} onOpenFinding={findings.openFindingPanel} onCloseFinding={findings.closeFindingPanel}
          onPinFinding={findings.openPinnedFindingPanel}
        />
      ))}
      <WireframeOverlays
        columnTooltip={tooltips.columnTooltip} tooltip={tooltips.tooltip} pinnedTooltips={tooltips.pinnedTooltips}
        findingPanel={findings.findingPanel} pinnedFindingPanels={findings.pinnedFindingPanels}
        onClearTooltip={tooltips.clearTooltip} onPinTooltip={tooltips.pinTooltip} onClosePinnedTooltip={tooltips.closePinnedTooltip}
        onPinFindingPanel={(panel) => { findings.setPinnedFindingPanels((cur) => [...cur, { ...panel, pinned: true }]); findings.setFindingPanel(null); }}
        onCloseFindingPanel={() => findings.setFindingPanel(null)} onMoveFindingPanel={findings.moveFindingPanel}
        onMovePinnedFindingPanel={findings.movePinnedFindingPanel} onClosePinnedFindingPanel={findings.closePinnedFindingPanel}
      />
    </div>
  );
}
