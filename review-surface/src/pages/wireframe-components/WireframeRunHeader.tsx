import { useState, type MouseEvent, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { ArrowUpRight, Check, ChevronDown, ChevronRight, Copy, MessageSquarePlus } from 'lucide-react';
import { C } from '@/presentation/colors';
import { fmtDuration, fmtScore, fmtTokens } from '@/presentation/format';
import { runLabel, runSummary, scoreTier } from '@/presentation/verdict';
import { WireframeUnscoredReasons } from './WireframeUnscoredReasons';
import type { RunRecord } from '@/api/types';

type HoverPayload = {
  x: number;
  y: number;
  title: string;
  lines: string[];
};

const FACT_HELPERS: Record<string, string[]> = {
  score: [
    'Composite outcome score for this trial.',
    'This is the primary quality signal used when comparing trials.',
  ],
  tokens: [
    'Input and output token usage captured for this trial.',
    'Use this to understand spend and verbosity pressure.',
  ],
  'trial time': [
    'Total elapsed time for this trial.',
    'Useful for comparing speed against outcome and token spend.',
  ],
  steps: [
    "Projected span count in this trial's trace.",
    'A higher count usually means a more involved execution path.',
  ],
  diagnostic: [
    'Supporting scorer health signal for this run.',
    'Formed from retained diagnostic scoring output, not from the primary outcome calculation.',
    'Use it to understand evidence quality or execution health when outcome and trace status disagree.',
  ],
  status: [
    'Execution status for the trial trace.',
    'OK means the trial completed; ERROR indicates execution failed.',
  ],
  valid: [
    'Whether this trial passed validity checks and can be trusted for review.',
    'Invalid runs may be unscored or excluded from comparison.',
  ],
};

function Fact({
  label,
  value,
  color = C.fg3,
  tooltip,
  onOpen,
  onClose,
}: {
  label: string;
  value: string;
  color?: string;
  tooltip: string[];
  onOpen: (payload: HoverPayload) => void;
  onClose: () => void;
}) {
  const open = (event: MouseEvent<HTMLDivElement>) => {
    onOpen({
      x: event.clientX + 14,
      y: event.clientY + 14,
      title: label,
      lines: tooltip,
    });
  };

  return (
    <div
      className="flex cursor-help flex-col gap-0.5"
      onMouseEnter={open}
      onMouseMove={open}
      onMouseLeave={onClose}
      onFocus={(event) => {
        const rect = event.currentTarget.getBoundingClientRect();
        onOpen({ x: rect.left, y: rect.bottom + 4, title: label, lines: tooltip });
      }}
      onBlur={onClose}
      tabIndex={0}
    >
      <span className="text-[9px] font-medium uppercase tracking-wider" style={{ color: C.fg0 }}>
        {label}
      </span>
      <span className="num text-xs" style={{ color }}>
        {value}
      </span>
    </div>
  );
}

function ArtifactPath({ label, path }: { label: string; path: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex min-w-0 items-center gap-1.5">
      <span className="shrink-0 text-[9px] uppercase tracking-wider" style={{ color: C.fg0 }}>
        {label}
      </span>
      <code className="num min-w-0 truncate rounded px-1.5 py-px text-[10px]" style={{ color: C.fg2, background: C.subtleStrong }} title={path}>
        {path}
      </code>
      <button
        className="shrink-0 rounded p-0.5 transition hover:bg-white/10"
        title="Copy path"
        onClick={() => {
          void navigator.clipboard.writeText(path);
          setCopied(true);
          setTimeout(() => setCopied(false), 1500);
        }}
      >
        {copied ? <Check className="size-3" style={{ color: C.green }} /> : <Copy className="size-3" style={{ color: C.fg0 }} />}
      </button>
    </div>
  );
}

function WireframeFactTooltip({ tooltip }: { tooltip: HoverPayload | null }) {
  if (!tooltip) return null;
  return (
    <div
      className="pointer-events-none fixed z-50 max-w-64 rounded-md border px-2 py-1.5 text-[10px] shadow-2xl"
      style={{
        left: tooltip.x,
        top: tooltip.y,
        color: C.fg3,
        background: C.tooltipBg,
        borderColor: C.tooltipBorder,
      }}
    >
      <div className="mb-1 text-[11px] font-medium capitalize" style={{ color: C.fg5 }}>
        {tooltip.title}
      </div>
      {tooltip.lines.map((line) => (
        <div key={line}>{line}</div>
      ))}
    </div>
  );
}

function WireframeRunFacts({
  run,
  tierColor,
  onOpen,
  onClose,
}: {
  run: RunRecord;
  tierColor: string;
  onOpen: (payload: HoverPayload) => void;
  onClose: () => void;
}) {
  const noTokens = run.total_input_tokens === 0 && run.total_output_tokens === 0;
  const statusColor = run.status === 'OK' ? C.green : run.status === 'ERROR' ? C.red : C.fg2;
  return (
    <div className="flex flex-wrap gap-x-6 gap-y-2">
      <Fact
        label="score"
        value={fmtScore(run.composite_score)}
        color={tierColor}
        tooltip={[
          ...FACT_HELPERS.score,
          `composite: ${fmtScore(run.composite_score)}`,
          `quality: ${fmtScore(run.quality_score)}`,
          `diagnostic: ${fmtScore(run.diagnostic_score)}`,
        ]}
        onOpen={onOpen}
        onClose={onClose}
      />
      {noTokens ? (
        <Fact
          label="tokens"
          value="not recorded"
          color={C.fg0}
          tooltip={[...FACT_HELPERS.tokens, 'No token usage captured for this trial.']}
          onOpen={onOpen}
          onClose={onClose}
        />
      ) : (
        <Fact
          label="tokens"
          value={`${fmtTokens(run.total_input_tokens)} in · ${fmtTokens(run.total_output_tokens)} out`}
          tooltip={[
            ...FACT_HELPERS.tokens,
            `input: ${run.total_input_tokens.toLocaleString()}`,
            `output: ${run.total_output_tokens.toLocaleString()}`,
          ]}
          onOpen={onOpen}
          onClose={onClose}
        />
      )}
      <Fact label="trial time" value={fmtDuration(run.duration_ms)} tooltip={[...FACT_HELPERS['trial time'], `duration: ${fmtDuration(run.duration_ms)}`]} onOpen={onOpen} onClose={onClose} />
      <Fact label="steps" value={String(run.span_count)} tooltip={[...FACT_HELPERS.steps, `spans: ${run.span_count}`]} onOpen={onOpen} onClose={onClose} />
      <Fact label="diagnostic" value={fmtScore(run.diagnostic_score)} tooltip={[...FACT_HELPERS.diagnostic, `diagnostic: ${fmtScore(run.diagnostic_score)}`]} onOpen={onOpen} onClose={onClose} />
      <Fact label="status" value={run.status} color={statusColor} tooltip={[...FACT_HELPERS.status, `status: ${run.status}`]} onOpen={onOpen} onClose={onClose} />
      <Fact label="valid" value={run.valid ? 'yes' : 'no'} color={run.valid ? C.green : C.red} tooltip={[...FACT_HELPERS.valid, `valid: ${run.valid ? 'yes' : 'no'}`]} onOpen={onOpen} onClose={onClose} />
    </div>
  );
}

function WireframeRunArtifacts({ run }: { run: RunRecord }) {
  const [detailsOpen, setDetailsOpen] = useState(false);
  return (
    <div className="flex flex-col gap-1">
      <button className="flex items-center gap-1.5 text-left text-[10px]" style={{ color: C.fg0 }} onClick={() => setDetailsOpen((open) => !open)}>
        {detailsOpen ? <ChevronDown className="size-3" /> : <ChevronRight className="size-3" />}
        Run artifacts
      </button>
      {detailsOpen && (
        <div className="flex flex-col gap-1.5 rounded-md p-2" style={{ background: C.subtle }}>
          <ArtifactPath label="run json" path={run.artifact_paths.run_json} />
          {run.artifact_paths.findings_json && <ArtifactPath label="findings json" path={run.artifact_paths.findings_json} />}
        </div>
      )}
    </div>
  );
}

function WireframeRunTitleBar({ run, onAnnotateRun }: { run: RunRecord; onAnnotateRun: () => void }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="text-sm font-medium" style={{ color: C.fg5 }}>
        {run.problem}@{run.arm} · {runLabel(run.id)}
      </span>
      {run.synthetic && (
        <span
          className="rounded border px-1.5 py-px text-[9px] font-semibold uppercase tracking-wide"
          style={{ color: '#f59e0b', borderColor: '#f59e0b66', background: 'rgba(245, 158, 11, 0.16)' }}
        >
          Synth
        </span>
      )}
      {!run.valid && (
        <span className="rounded px-1.5 py-px text-[9px] font-bold" style={{ color: C.red, background: 'rgba(235,20,20,0.1)' }}>
          invalid
        </span>
      )}
      <div className="ml-auto flex items-center gap-2">
        <button
          type="button"
          className="inline-flex size-6 items-center justify-center rounded border transition hover:bg-white/10"
          style={{ color: C.accent, borderColor: C.selectedBorder }}
          title="Annotate this run"
          aria-label="Annotate this run"
          onClick={onAnnotateRun}
        >
          <MessageSquarePlus className="size-3.5" />
        </button>
        <Link
          to={`/#family-${encodeURIComponent(run.problem)}`}
          className="inline-flex size-6 items-center justify-center rounded border transition hover:bg-white/10"
          style={{ color: C.accent, borderColor: C.selectedBorder }}
          title={`Compare agent specs for ${run.problem}`}
          aria-label="Compare agent specs"
        >
          <ArrowUpRight className="size-3.5" />
        </Link>
      </div>
    </div>
  );
}

export function WireframeRunHeader({
  run,
  children,
  onAnnotateRun,
}: {
  run: RunRecord;
  children?: ReactNode;
  onAnnotateRun: () => void;
}) {
  const [factTooltip, setFactTooltip] = useState<HoverPayload | null>(null);
  const tier = scoreTier(run.unscored ? null : run.composite_score);

  return (
    <div
      className="flex flex-col gap-2.5 rounded-lg p-3"
      style={{ background: C.surface, border: `1px solid ${C.border}`, borderLeft: `3px solid ${tier.color}` }}
    >
      <WireframeRunTitleBar run={run} onAnnotateRun={onAnnotateRun} />
      <div className="flex flex-col gap-1">
        <span className="text-xs leading-relaxed" style={{ color: C.fg3 }}>
          {runSummary(run)}
        </span>
        <span className="num text-[10px]" style={{ color: C.cyan }} title={run.agent_spec}>
          {run.agent_spec}
        </span>
      </div>
      {children}
      <WireframeRunFacts run={run} tierColor={tier.color} onOpen={setFactTooltip} onClose={() => setFactTooltip(null)} />
      <WireframeFactTooltip tooltip={factTooltip} />
      <WireframeUnscoredReasons reasons={run.unscored_reasons} />
      <WireframeRunArtifacts run={run} />
    </div>
  );
}
