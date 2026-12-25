import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { WireframeBarChart } from './WireframeBarChart';
import {
  reduxModelLabel,
  ScatterFilterPopover,
  ScatterHeader,
  ScatterLegend,
  useScatterFilters,
  type TooltipPayload,
} from './WireframeTradeoffScatterControls';
import { C } from '@/presentation/colors';
import { fmtDuration, fmtScore } from '@/presentation/format';
import { runLabel } from '@/presentation/verdict';
import type { RunRecord } from '@/api/types';

const MODEL_COLORS = [C.accent, C.cyan, C.green, C.orange, C.purple, '#F5CE4E', '#E879F9', '#94A3B8'];
const WIDTH = 560;
const HEIGHT = 210;
const PAD = { left: 23, right: 0, top: 16, bottom: 28 };

function OverlayFrame({
  payload,
  showControls = true,
  children,
}: {
  payload: TooltipPayload;
  showControls?: boolean;
  children: ReactNode;
}) {
  return (
    <div
      className="fixed z-30 min-w-60 max-w-72 rounded-md border p-2.5 text-[11px]"
      style={{
        left: Math.min(payload.x + 14, window.innerWidth - 300),
        top: Math.min(payload.y + 14, window.innerHeight - 180),
        borderColor: C.selectedBorder,
        background: C.surface,
        color: C.fg3,
      }}
    >
      <div className="mb-2 flex items-start justify-between gap-2">
        <div className="min-w-0 truncate text-[11px]" style={{ color: C.fg4 }}>
          {payload.title}
        </div>
        {showControls ? (
          <div className="ml-auto flex items-center gap-1.5">
            <button type="button" aria-label="Close overlay" className="inline-flex size-5 items-center justify-center rounded border text-[11px] font-medium leading-none">
              x
            </button>
          </div>
        ) : null}
      </div>
      {children}
    </div>
  );
}

function TooltipContent({ payload }: { payload: TooltipPayload }) {
  return (
    <div className="space-y-1">
      {payload.lines.map((line) => (
        <div key={line} className="leading-relaxed" style={{ color: C.fg2 }}>
          {line}
        </div>
      ))}
    </div>
  );
}

function runSequence(run: RunRecord) {
  const match = run.id.match(/(\d+)$/);
  if (!match) return Number.MAX_SAFE_INTEGER;
  return Number(match[1]);
}

function bestRunForEachArmSpec(runs: RunRecord[]) {
  const grouped = new Map<string, RunRecord[]>();

  for (const run of runs) {
    const key = `${run.arm}|${run.agent_spec}`;
    const bucket = grouped.get(key) ?? [];
    bucket.push(run);
    grouped.set(key, bucket);
  }

  const selected = [] as RunRecord[];
  for (const bucket of grouped.values()) {
    const sorted = [...bucket].sort((left, right) => {
      const leftOutcome = left.composite_score ?? -1;
      const rightOutcome = right.composite_score ?? -1;
      if (leftOutcome !== rightOutcome) return rightOutcome - leftOutcome;
      const leftCost = (left.total_input_tokens ?? 0) + (left.total_output_tokens ?? 0);
      const rightCost = (right.total_input_tokens ?? 0) + (right.total_output_tokens ?? 0);
      if (leftCost !== rightCost) {
        return leftCost - rightCost;
      }
      if (left.duration_ms !== right.duration_ms) return left.duration_ms - right.duration_ms;
      return runSequence(left) - runSequence(right);
    });
    const best = sorted[0];
    if (best) {
      selected.push(best);
    }
  }

  return selected;
}

function durationTickLabel(ms: number) {
  if (ms >= 60000) return `${Math.round(ms / 60000)}m`;
  if (ms >= 1000) return `${Math.round(ms / 1000)}s`;
  return `${Math.round(ms)}ms`;
}

function RuntimeScatterSvg({
  points,
  modelColor,
  runPayload,
  onOpenTooltip,
  onCloseTooltip,
  onSelectRun,
}: {
  points: RunRecord[];
  modelColor: (model: string) => string;
  runPayload: (run: RunRecord, clientX: number, clientY: number) => TooltipPayload;
  onOpenTooltip: (payload: TooltipPayload) => void;
  onCloseTooltip: () => void;
  onSelectRun: (runId: string) => void;
}) {
  const maxDuration = Math.max(...points.map((run) => run.duration_ms), 1) * 1.2;
  const attractorMaxX = WIDTH - PAD.right;
  const xTicks = [0.25, 0.5, 0.75, 1];
  const x = (run: RunRecord) => PAD.left + (run.duration_ms / maxDuration) * (WIDTH - PAD.left - PAD.right);
  const y = (run: RunRecord) => PAD.top + (1 - (run.composite_score ?? 0)) * (HEIGHT - PAD.top - PAD.bottom);
  return (
    <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} className="w-full" role="img" aria-label="Outcome against trial duration">
      <polygon
        points={`${PAD.left},${HEIGHT - PAD.bottom - 4} ${attractorMaxX},${PAD.top} ${PAD.left},${PAD.top}`}
        fill={C.greenBg}
        stroke={C.greenBorder}
        strokeWidth="1"
      />
      <text x={PAD.left + 4} y={PAD.top + 11} fontSize="6" fill={C.green}>
        attractive region
      </text>
      {[0, 0.25, 0.5, 0.75, 1].map((tick) => {
        const ty = PAD.top + (1 - tick) * (HEIGHT - PAD.top - PAD.bottom);
        return (
          <g key={tick}>
            <line x1={PAD.left} x2={WIDTH - PAD.right} y1={ty} y2={ty} stroke={C.rowBorder} />
            <text x={PAD.left - 6} y={ty + 3} textAnchor="end" fontSize="8" fill={C.fg0}>
              {tick.toFixed(2)}
            </text>
          </g>
        );
      })}
      {xTicks.map((frac) => {
        const tx = PAD.left + frac * (WIDTH - PAD.left - PAD.right);
        return (
          <g key={frac}>
            <line x1={tx} x2={tx} y1={PAD.top} y2={HEIGHT - PAD.bottom} stroke={C.rowBorder} />
            <text x={tx} y={HEIGHT - PAD.bottom + 10} textAnchor="middle" fontSize="8" fill={C.fg0}>
              {durationTickLabel(maxDuration * frac)}
            </text>
          </g>
        );
      })}
      <text x={(WIDTH - PAD.right + PAD.left) / 2} y={HEIGHT - 3} textAnchor="middle" fontSize="8" fill={C.fg0}>
        runtime {'>'}
      </text>
      {points.map((run) => {
        const model = reduxModelLabel(run.agent_spec);
        return (
          <circle
            key={run.id}
            cx={x(run)}
            cy={y(run)}
            r={4.75}
            fill={modelColor(model)}
            fillOpacity={0.86}
            stroke={run.status === 'ERROR' ? C.red : C.surface}
            strokeWidth={run.status === 'ERROR' ? 2 : 1}
            style={{ cursor: 'pointer' }}
            onMouseEnter={(event) => onOpenTooltip(runPayload(run, event.clientX, event.clientY))}
            onMouseMove={(event) => onOpenTooltip(runPayload(run, event.clientX, event.clientY))}
            onMouseLeave={onCloseTooltip}
            onClick={() => onSelectRun(run.id)}
          />
        );
      })}
    </svg>
  );
}

function ScatterChartBody({
  activeTab,
  points,
  modelColor,
  runPayload,
  onOpenTooltip,
  onCloseTooltip,
  onSelectRun,
}: {
  activeTab: 'runtime' | 'tokens';
  points: RunRecord[];
  modelColor: (model: string) => string;
  runPayload: (run: RunRecord, clientX: number, clientY: number) => TooltipPayload;
  onOpenTooltip: (payload: TooltipPayload) => void;
  onCloseTooltip: () => void;
  onSelectRun: (runId: string) => void;
}) {
  if (points.length === 0) {
    return (
      <div className="flex h-40 items-center justify-center rounded-md border text-xs" style={{ borderColor: C.border, color: C.fg1 }}>
        Select at least one matching trial to plot this chart.
      </div>
    );
  }
  if (activeTab === 'runtime') {
    return (
      <RuntimeScatterSvg
        points={points}
        modelColor={modelColor}
        runPayload={runPayload}
        onOpenTooltip={onOpenTooltip}
        onCloseTooltip={onCloseTooltip}
        onSelectRun={onSelectRun}
      />
    );
  }
  return (
    <WireframeBarChart
      runs={points}
      modelLabel={reduxModelLabel}
      onOpenTooltip={onOpenTooltip}
      onCloseTooltip={onCloseTooltip}
    />
  );
}

function buildRunTooltipPayload(run: RunRecord, clientX: number, clientY: number): TooltipPayload {
  return {
    id: `run:${run.id}`,
    x: clientX,
    y: clientY,
    title: reduxModelLabel(run.agent_spec),
    lines: [
      `agent spec: ${run.agent_spec}`,
      `run: ${runLabel(run.id)}`,
      `outcome: ${fmtScore(run.composite_score)}`,
      `run time: ${fmtDuration(run.duration_ms)}`,
      `status: ${run.status}`,
      run.id,
    ],
  };
}

function useOutsideClickClose(
  open: boolean,
  ref: React.RefObject<HTMLDivElement>,
  onClose: () => void,
) {
  useEffect(() => {
    if (!open) return;
    const handleMouseDown = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) onClose();
    };
    document.addEventListener('mousedown', handleMouseDown);
    return () => document.removeEventListener('mousedown', handleMouseDown);
  }, [open, ref, onClose]);
}

type TradeoffScatterProps = {
  runs: RunRecord[];
  borderless?: boolean;
  showSubtitle?: boolean;
};

function renderScatterPopover(filterOpen: boolean, filters: ReturnType<typeof useScatterFilters>) {
  if (!filterOpen) return null;
  return (
    <ScatterFilterPopover
      providerOptions={filters.providerOptions}
      effortOptions={filters.effortOptions}
      armOptions={filters.armOptions}
      selectedProviders={filters.selectedProviders}
      selectedEfforts={filters.selectedEfforts}
      selectedArms={filters.selectedArms}
      onToggleProvider={filters.toggleProvider}
      onToggleEffort={filters.toggleEffort}
      onToggleArm={filters.toggleArm}
    />
  );
}

export function WireframeTradeoffScatter({ runs, borderless = false, showSubtitle = true }: TradeoffScatterProps) {
  const navigate = useNavigate();
  const [tooltip, setTooltip] = useState<TooltipPayload | null>(null);
  const [filterOpen, setFilterOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<'runtime' | 'tokens'>('tokens');
  const filterRef = useRef<HTMLDivElement>(null);
  const allPoints = useMemo(
    () => bestRunForEachArmSpec(runs).filter((run) => run.composite_score != null && run.duration_ms > 0),
    [runs],
  );
  const filters = useScatterFilters(allPoints);
  useOutsideClickClose(filterOpen, filterRef, () => setFilterOpen(false));
  const modelLabels = useMemo(() => [...new Set(filters.points.map((run) => reduxModelLabel(run.agent_spec)))], [filters.points]);
  if (allPoints.length < 1) return null;

  const modelColor = (model: string) => MODEL_COLORS[modelLabels.indexOf(model) % MODEL_COLORS.length];
  const closeTooltip = () => setTooltip(null);

  return (
    <div className="flex flex-col gap-2 rounded-lg p-2.5" style={{ background: C.surface, border: borderless ? '0' : `1px solid ${C.border}` }}>
      <ScatterHeader
        activeTab={activeTab}
        showSubtitle={showSubtitle}
        filterOpen={filterOpen}
        filterRef={filterRef}
        onChangeTab={setActiveTab}
        onToggleFilter={() => setFilterOpen((open) => !open)}
        filterPopover={renderScatterPopover(filterOpen, filters)}
      />
      <div className="flex flex-wrap items-center justify-start gap-2">
        {modelLabels.length === 0 && <span className="text-xs" style={{ color: C.fg0 }}>No matching runs</span>}
        <ScatterLegend activeTab={activeTab} modelLabels={modelLabels} points={filters.points} modelColor={modelColor} onOpenTooltip={setTooltip} onCloseTooltip={closeTooltip} />
      </div>
      <ScatterChartBody
        activeTab={activeTab}
        points={filters.points}
        modelColor={modelColor}
        runPayload={buildRunTooltipPayload}
        onOpenTooltip={setTooltip}
        onCloseTooltip={closeTooltip}
        onSelectRun={(id) => navigate(`/runs/${encodeURIComponent(id)}`)}
      />
      {tooltip && (
        <OverlayFrame payload={tooltip} showControls={false}>
          <TooltipContent payload={tooltip} />
        </OverlayFrame>
      )}
    </div>
  );
}
