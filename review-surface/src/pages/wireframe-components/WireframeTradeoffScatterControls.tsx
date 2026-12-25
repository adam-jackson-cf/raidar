import { useEffect, useMemo, useState } from 'react';
import { Info, SlidersHorizontal } from 'lucide-react';
import { C } from '@/presentation/colors';
import type { RunRecord } from '@/api/types';

export type TooltipPayload = {
  id: string;
  x: number;
  y: number;
  title: string;
  lines: string[];
};

const TOKEN_COLORS = { input: C.cyan, output: C.orange };

export function reduxModelLabel(agentSpec: string) {
  const text = agentSpec.toLowerCase();
  const [, model = text] = text.split('·').map((part) => part.trim());
  const gpt = text.match(/gpt[\s-]?([0-9]+(?:\.[0-9]+)?)/);
  if (gpt?.[1]) return `GPT${gpt[1]}`;
  const sonnet = model.match(/claude[-_ ]?sonnet[-_ ]?([0-9]+(?:\.[0-9]+)?)/);
  if (sonnet?.[1]) return `Sonnet ${sonnet[1]}`;
  if (text.includes('opus')) return 'Opus';
  if (text.includes('haiku')) return 'Haiku';
  if (text.includes('claude')) return 'Claude';

  const [, fallbackModel = agentSpec] = agentSpec.split('·').map((part) => part.trim());
  return fallbackModel
    .replace(/^openai\s+/i, '')
    .replace(/^anthropic\s+/i, '')
    .replace(/[^a-z0-9.]+/gi, ' ')
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .join(' ');
}

function titleCase(value: string) {
  return value
    .split(/[^a-z0-9]+/i)
    .filter(Boolean)
    .map((part) => part[0]?.toUpperCase() + part.slice(1).toLowerCase())
    .join(' ');
}

function providerValue(run: RunRecord) {
  return run.model.includes('/') ? run.model.split('/')[0] : run.harness;
}

function providerLabel(value: string) {
  if (value.toLowerCase() === 'openai') return 'OpenAI';
  if (value.toLowerCase() === 'anthropic') return 'Anthropic';
  return titleCase(value);
}

function effortValue(run: RunRecord) {
  const source = `${run.model} ${run.agent_spec}`.toLowerCase();
  const namedEffort = source.match(/(?:reasoning|thinking)[-_\s:]+(low|medium|high)/i);
  const modelSuffix = run.model.match(/:(low|medium|high)$/i);
  return (namedEffort?.[1] ?? modelSuffix?.[1] ?? 'default').toLowerCase();
}

function effortLabel(value: string) {
  return value === 'default' ? 'None' : titleCase(value);
}

function armValue(run: RunRecord) {
  return run.arm ?? 'unknown';
}

function armLabel(value: string) {
  return value === 'unknown' ? 'unknown arm' : `arm ${value}`;
}

function toggleNonEmpty(current: string[], item: string): string[] {
  if (!current.includes(item)) return [...current, item];
  return current.length === 1 ? current : current.filter((value) => value !== item);
}

function filterScatterPoints(
  allPoints: RunRecord[],
  selectedProviders: string[],
  selectedEfforts: string[],
  selectedArms: string[],
): RunRecord[] {
  const providers = new Set(selectedProviders);
  const efforts = new Set(selectedEfforts);
  const arms = new Set(selectedArms);
  return allPoints.filter(
    (run) =>
      (providers.size === 0 || providers.has(providerValue(run))) &&
      (efforts.size === 0 || efforts.has(effortValue(run))) &&
      (arms.size === 0 || arms.has(armValue(run))),
  );
}

export function useScatterFilters(allPoints: RunRecord[]) {
  const [selectedProviders, setSelectedProviders] = useState<string[]>([]);
  const [selectedEfforts, setSelectedEfforts] = useState<string[]>([]);
  const [selectedArms, setSelectedArms] = useState<string[]>([]);
  const providerOptions = useMemo(() => [...new Set(allPoints.map(providerValue))], [allPoints]);
  const effortOptions = useMemo(() => [...new Set(allPoints.map(effortValue))], [allPoints]);
  const armOptions = useMemo(
    () => [...new Set(allPoints.map(armValue))].sort((left, right) => right.localeCompare(left)),
    [allPoints],
  );

  useEffect(() => {
    const valid = new Set(providerOptions);
    setSelectedProviders((cur) => (cur.length === 0 ? providerOptions : cur.filter((item) => valid.has(item))));
  }, [providerOptions]);

  useEffect(() => {
    const valid = new Set(effortOptions);
    setSelectedEfforts((cur) => (cur.length === 0 ? effortOptions : cur.filter((item) => valid.has(item))));
  }, [effortOptions]);

  useEffect(() => {
    const valid = new Set(armOptions);
    setSelectedArms((cur) => (cur.length === 0 ? armOptions : cur.filter((item) => valid.has(item))));
  }, [armOptions]);

  const points = useMemo(
    () => filterScatterPoints(allPoints, selectedProviders, selectedEfforts, selectedArms),
    [allPoints, selectedProviders, selectedEfforts, selectedArms],
  );

  return {
    points,
    providerOptions,
    effortOptions,
    armOptions,
    selectedProviders,
    selectedEfforts,
    selectedArms,
    toggleProvider: (v: string) => setSelectedProviders((cur) => toggleNonEmpty(cur, v)),
    toggleEffort: (v: string) => setSelectedEfforts((cur) => toggleNonEmpty(cur, v)),
    toggleArm: (v: string) => setSelectedArms((cur) => toggleNonEmpty(cur, v)),
  };
}

export function ScatterFilterPopover({
  providerOptions,
  effortOptions,
  armOptions,
  selectedProviders,
  selectedEfforts,
  selectedArms,
  onToggleProvider,
  onToggleEffort,
  onToggleArm,
}: {
  providerOptions: string[];
  effortOptions: string[];
  armOptions: string[];
  selectedProviders: string[];
  selectedEfforts: string[];
  selectedArms: string[];
  onToggleProvider: (value: string) => void;
  onToggleEffort: (value: string) => void;
  onToggleArm: (value: string) => void;
}) {
  return (
    <div
      className="absolute right-0 top-full z-20 mt-1 w-56 rounded-md border p-3 text-xs shadow-xl"
      style={{ borderColor: C.border, background: C.surface, color: C.fg3 }}
    >
      <div className="mb-2 text-xs font-semibold" style={{ color: C.fg4 }}>Filters</div>
      <div className="space-y-2">
        <div>
          <div className="mb-1 border-b pb-1 text-[10px] font-semibold uppercase tracking-wide" style={{ borderColor: C.border, color: C.fg1 }}>Provider</div>
          <div className="space-y-1">
            {providerOptions.map((provider) => (
              <label key={provider} className="flex cursor-pointer items-center gap-2 rounded px-1 py-0.5 " style={{ color: C.fg2 }}>
                <input type="checkbox" checked={selectedProviders.includes(provider)} onChange={() => onToggleProvider(provider)} />
                {providerLabel(provider)}
              </label>
            ))}
          </div>
        </div>
        <div>
          <div className="mb-1 flex items-center gap-1.5 border-b pb-1 text-[10px] font-semibold uppercase tracking-wide" style={{ borderColor: C.border, color: C.fg1 }}>
            Effort
            <span className="group relative inline-flex" aria-label="Effort explanation">
              <Info size={11} />
              <span
                className="pointer-events-none absolute right-0 top-4 z-30 hidden w-52 rounded-md border p-2 text-[10px] normal-case leading-snug tracking-normal group-hover:block"
                style={{ borderColor: C.selectedBorder, background: C.surface, color: C.fg2 }}
              >
                OpenAI effort maps reasoning effort. Anthropic effort maps thinking effort. None means no explicit effort was captured.
              </span>
            </span>
          </div>
          <div className="space-y-1">
            {effortOptions.map((effort) => (
              <label key={effort} className="flex cursor-pointer items-center gap-2 rounded px-1 py-0.5 " style={{ color: C.fg2 }}>
                <input type="checkbox" checked={selectedEfforts.includes(effort)} onChange={() => onToggleEffort(effort)} />
                {effortLabel(effort)}
              </label>
            ))}
          </div>
        </div>
        <div>
          <div className="mb-1 border-b pb-1 text-[10px] font-semibold uppercase tracking-wide" style={{ borderColor: C.border, color: C.fg1 }}>Arm</div>
          <div className="space-y-1">
            {armOptions.map((arm) => (
              <label key={arm} className="flex cursor-pointer items-center gap-2 rounded px-1 py-0.5 " style={{ color: C.fg2 }}>
                <input type="checkbox" checked={selectedArms.includes(arm)} onChange={() => onToggleArm(arm)} />
                {armLabel(arm)}
              </label>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

export function ScatterLegend({
  activeTab,
  modelLabels,
  points,
  modelColor,
  onOpenTooltip,
  onCloseTooltip,
}: {
  activeTab: 'runtime' | 'tokens';
  modelLabels: string[];
  points: RunRecord[];
  modelColor: (model: string) => string;
  onOpenTooltip: (payload: TooltipPayload) => void;
  onCloseTooltip: () => void;
}) {
  if (activeTab !== 'runtime') {
    return (
      <>
        <span className="num inline-flex items-center gap-1 rounded py-0.5 pl-0 pr-1 text-xs" style={{ color: C.fg1 }}>
          <span className="size-2 rounded-sm" style={{ background: TOKEN_COLORS.input }} />
          input
        </span>
        <span className="num inline-flex items-center gap-1 rounded py-0.5 pl-0 pr-1 text-xs" style={{ color: C.fg1 }}>
          <span className="size-2 rounded-sm" style={{ background: TOKEN_COLORS.output }} />
          output
        </span>
      </>
    );
  }
  return (
    <>
      {modelLabels.map((model) => {
        const specs = [...new Set(points.filter((run) => reduxModelLabel(run.agent_spec) === model).map((run) => run.agent_spec))];
        const payloadAt = (event: { clientX: number; clientY: number }): TooltipPayload => ({
          id: `legend:${model}`,
          x: event.clientX,
          y: event.clientY,
          title: model,
          lines: ['agent specs sharing this colour:', ...specs],
        });
        return (
          <button
            key={model}
            type="button"
            className="num inline-flex items-center gap-1 rounded py-0.5 pl-0 pr-1 text-xs transition "
            style={{ color: C.fg1 }}
            onMouseEnter={(event) => onOpenTooltip(payloadAt(event))}
            onMouseMove={(event) => onOpenTooltip(payloadAt(event))}
            onMouseLeave={onCloseTooltip}
          >
            <span className="size-2 rounded-full" style={{ background: modelColor(model) }} />
            {model}
          </button>
        );
      })}
    </>
  );
}

type ScatterHeaderProps = {
  activeTab: 'runtime' | 'tokens';
  showSubtitle: boolean;
  filterOpen: boolean;
  filterRef: React.RefObject<HTMLDivElement>;
  onChangeTab: (tab: 'runtime' | 'tokens') => void;
  onToggleFilter: () => void;
  filterPopover: React.ReactNode;
};

export function ScatterHeader({
  activeTab,
  showSubtitle,
  filterOpen,
  filterRef,
  onChangeTab,
  onToggleFilter,
  filterPopover,
}: ScatterHeaderProps) {
  return (
    <div className="flex items-start gap-2">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-1.5">
          {([['tokens', 'Outcome vs spend'], ['runtime', 'Outcome vs runtime']] as const).map(([tab, label]) => (
            <button
              key={tab}
              type="button"
              aria-pressed={activeTab === tab}
              className="rounded-md px-2 py-1 text-xs font-medium transition "
              style={{
                color: activeTab === tab ? C.fg4 : C.fg2,
                background: activeTab === tab ? C.selected : C.subtle,
                border: `1px solid ${activeTab === tab ? C.selectedBorder : C.border}`,
              }}
              onClick={() => onChangeTab(tab)}
            >
              {label}
            </button>
          ))}
        </div>
        {showSubtitle && (
          <p className="mt-0.5 text-[11px]" style={{ color: C.fg0 }}>
            Problem view: highest outcome run for each agent spec, then cheapest, quickest, earliest run.
          </p>
        )}
      </div>
      <div ref={filterRef} className="relative ml-auto shrink-0">
        <button
          type="button"
          className="inline-flex h-7 w-7 items-center justify-center rounded-md border transition "
          style={{ borderColor: filterOpen ? C.selectedBorder : C.border, color: filterOpen ? C.fg4 : C.fg2, background: filterOpen ? C.hover : 'transparent' }}
          aria-label="Filter chart"
          title="Filter chart"
          onClick={onToggleFilter}
        >
          <SlidersHorizontal size={14} />
        </button>
        {filterPopover}
      </div>
    </div>
  );
}
