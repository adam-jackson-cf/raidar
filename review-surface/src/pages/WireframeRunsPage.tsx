import { useEffect, useMemo, useState, type ChangeEvent } from 'react';
import { ChevronDown, ChevronRight, Search, SlidersHorizontal } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { C } from '@/presentation/colors';
import { api } from '@/api/client';
import type { RunRecord } from '@/api/types';
import { WireframeRunDetailPanel } from './wireframe-components/WireframeRunDetailPanel';
import { WireframeRunListItem } from './wireframe-components/WireframeRunListItem';
import { compactSpec } from './wireframe-components/wireframeLabels';

type SyntheticFilterValue = 'synthetic' | 'real';

const SYNTHETIC_FILTER_OPTIONS: Array<{ value: SyntheticFilterValue; label: string }> = [
  { value: 'synthetic', label: 'synthetic' },
  { value: 'real', label: 'not synthetic' },
];

function truncateProblemLabel(value: string, maxChars = 18) {
  if (value.length <= maxChars) return value;
  return `${value.slice(0, maxChars - 1)}…`;
}

function providerValue(run: RunRecord) {
  return run.model.includes('/') ? run.model.split('/')[0] : run.harness;
}

function providerLabel(value: string) {
  if (value.toLowerCase() === 'openai') return 'OpenAI';
  if (value.toLowerCase() === 'anthropic') return 'Anthropic';
  return value.charAt(0).toUpperCase() + value.slice(1);
}

function syntheticFilterValue(run: RunRecord): SyntheticFilterValue {
  return run.synthetic ? 'synthetic' : 'real';
}

function runGroupKey(run: RunRecord) {
  return `${run.problem}::${run.arm}::${run.agent_spec}`;
}

type GroupedProblem = {
  problem: string;
  synthetic: boolean;
  arms: Array<{
    arm: string;
    blocks: Array<{ arm: string; experimentId: string; agentSpec: string; runs: RunRecord[] }>;
  }>;
};

function groupRunsByProblem(filtered: RunRecord[]): GroupedProblem[] {
  const byExperiment = new Map<
    string,
    { problem: string; arm: string; experimentId: string; agentSpec: string; runs: RunRecord[] }
  >();
  for (const run of filtered) {
    const key = runGroupKey(run);
    const entry = byExperiment.get(key) ?? {
      problem: run.problem,
      arm: run.arm,
      experimentId: key,
      agentSpec: run.agent_spec,
      runs: [],
    };
    entry.runs.push(run);
    byExperiment.set(key, entry);
  }
  const byProblem = new Map<string, GroupedProblem>();
  for (const block of byExperiment.values()) {
    const problem = byProblem.get(block.problem) ?? { problem: block.problem, synthetic: false, arms: [] };
    problem.synthetic = problem.synthetic || block.runs.some((run) => run.synthetic);
    let arm = problem.arms.find((item) => item.arm === block.arm);
    if (!arm) {
      arm = { arm: block.arm, blocks: [] };
      problem.arms.push(arm);
    }
    arm.blocks.push({
      arm: block.arm,
      experimentId: block.experimentId,
      agentSpec: block.agentSpec,
      runs: block.runs,
    });
    byProblem.set(block.problem, problem);
  }
  return [...byProblem.values()];
}

function toggleNonEmptySelection<T>(current: T[], value: T): T[] {
  if (!current.includes(value)) return [...current, value];
  return current.length === 1 ? current : current.filter((item) => item !== value);
}

function FilterCheckboxGroup<T extends string>({
  title,
  options,
  selected,
  onToggle,
  renderLabel,
  scrollable = false,
}: {
  title: string;
  options: T[];
  selected: T[];
  onToggle: (value: T) => void;
  renderLabel: (value: T) => React.ReactNode;
  scrollable?: boolean;
}) {
  return (
    <div>
      <div className="mb-1 text-[9px] font-semibold uppercase tracking-wide" style={{ color: C.fg0 }}>
        {title}
      </div>
      <div className={scrollable ? 'max-h-32 space-y-1 overflow-auto' : 'space-y-1'}>
        {options.map((option) => (
          <label key={option} className="flex cursor-pointer items-center gap-2 rounded px-1 py-0.5 hover:bg-white/5" style={{ color: C.fg2 }}>
            <input type="checkbox" checked={selected.includes(option)} onChange={() => onToggle(option)} />
            {renderLabel(option)}
          </label>
        ))}
      </div>
    </div>
  );
}

type WireframeRunFilterPopoverProps = {
  providerOptions: string[];
  agentSpecOptions: string[];
  selectedProviders: string[];
  selectedAgentSpecs: string[];
  selectedSynthetic: SyntheticFilterValue[];
  onToggleProvider: (provider: string) => void;
  onToggleAgentSpec: (spec: string) => void;
  onToggleSynthetic: (value: SyntheticFilterValue) => void;
};

function WireframeRunFilterPopover({
  providerOptions,
  agentSpecOptions,
  selectedProviders,
  selectedAgentSpecs,
  selectedSynthetic,
  onToggleProvider,
  onToggleAgentSpec,
  onToggleSynthetic,
}: WireframeRunFilterPopoverProps) {
  const syntheticLabels = new Map(SYNTHETIC_FILTER_OPTIONS.map((opt) => [opt.value, opt.label]));
  return (
    <div
      className="absolute left-auto right-0 top-full z-30 mt-1 w-64 rounded-md border p-2 text-[10px] shadow-xl"
      style={{ borderColor: C.selectedBorder, background: C.popover }}
    >
      <div className="grid gap-2">
        <FilterCheckboxGroup title="Provider" options={providerOptions} selected={selectedProviders} onToggle={onToggleProvider} renderLabel={(provider) => providerLabel(provider)} />
        <FilterCheckboxGroup title="Agent spec" options={agentSpecOptions} selected={selectedAgentSpecs} onToggle={onToggleAgentSpec} renderLabel={(spec) => <span className="truncate" title={spec}>{compactSpec(spec)}</span>} scrollable />
        <FilterCheckboxGroup title="Synthetic" options={SYNTHETIC_FILTER_OPTIONS.map((opt) => opt.value)} selected={selectedSynthetic} onToggle={onToggleSynthetic} renderLabel={(value) => syntheticLabels.get(value) ?? value} />
      </div>
    </div>
  );
}

function WireframeSpecBlock({
  armKey,
  block,
  selectedRunId,
  collapsed,
  onToggle,
  onSelectRun,
}: {
  armKey: string;
  block: GroupedProblem['arms'][number]['blocks'][number];
  selectedRunId: string | undefined;
  collapsed: boolean;
  onToggle: () => void;
  onSelectRun: (id: string) => void;
}) {
  return (
    <div key={`${armKey}:${block.experimentId}`} className="flex flex-col gap-1">
      <div className="flex items-center gap-1.5 px-2 text-[9px]" style={{ color: C.fg1 }}>
        <button
          type="button"
          className="inline-flex size-4 shrink-0 items-center justify-center rounded hover:bg-white/5"
          aria-label={collapsed ? 'Expand agent spec' : 'Collapse agent spec'}
          onClick={onToggle}
        >
          {collapsed ? <ChevronRight size={11} /> : <ChevronDown size={11} />}
        </button>
        <span className="truncate text-[10px]" style={{ color: C.cyan }} title={block.agentSpec}>
          {compactSpec(block.agentSpec)}
        </span>
        <span className="ml-auto">{block.runs.length} runs</span>
      </div>
      {!collapsed && (
        <div className="flex flex-col gap-1 px-1">
          {block.runs.map((run, index) => (
            <WireframeRunListItem
              key={run.id}
              run={run}
              previousRun={block.runs[index - 1]}
              selected={selectedRunId === run.id}
              onClick={() => onSelectRun(run.id)}
            />
          ))}
        </div>
      )}
    </div>
  );
}

function WireframeArmGroup({
  problemName,
  arm,
  selectedRunId,
  collapsedArms,
  collapsedAgentSpecs,
  onToggleArm,
  onToggleSpec,
  onSelectRun,
}: {
  problemName: string;
  arm: GroupedProblem['arms'][number];
  selectedRunId: string | undefined;
  collapsedArms: Set<string>;
  collapsedAgentSpecs: Set<string>;
  onToggleArm: (key: string) => void;
  onToggleSpec: (key: string) => void;
  onSelectRun: (id: string) => void;
}) {
  const armKey = `${problemName}:${arm.arm}`;
  const armRunCount = arm.blocks.reduce((total, block) => total + block.runs.length, 0);
  const isArmCollapsed = collapsedArms.has(armKey);
  return (
    <div className="flex flex-col gap-1">
      <div className="flex items-center gap-1.5 px-2 text-[10px]" style={{ color: C.fg1 }}>
        <button
          type="button"
          className="inline-flex size-4 shrink-0 items-center justify-center rounded hover:bg-white/5"
          aria-label={isArmCollapsed ? 'Expand arm' : 'Collapse arm'}
          onClick={() => onToggleArm(armKey)}
        >
          {isArmCollapsed ? <ChevronRight size={11} /> : <ChevronDown size={11} />}
        </button>
        <span>{arm.arm}</span>
        <span className="ml-auto">{armRunCount} runs</span>
      </div>
      {!isArmCollapsed &&
        arm.blocks.map((block) => {
          const blockKey = `${armKey}:${block.experimentId}`;
          return (
            <WireframeSpecBlock
              key={block.experimentId}
              armKey={armKey}
              block={block}
              selectedRunId={selectedRunId}
              collapsed={collapsedAgentSpecs.has(blockKey)}
              onToggle={() => onToggleSpec(blockKey)}
              onSelectRun={onSelectRun}
            />
          );
        })}
    </div>
  );
}

type WireframeProblemGroupProps = {
  problem: GroupedProblem;
  selectedRunId: string | undefined;
  collapsedProblems: Set<string>;
  collapsedArms: Set<string>;
  collapsedAgentSpecs: Set<string>;
  onToggleProblem: (key: string) => void;
  onToggleArm: (key: string) => void;
  onToggleSpec: (key: string) => void;
  onSelectRun: (id: string) => void;
};

function WireframeProblemGroup({
  problem,
  selectedRunId,
  collapsedProblems,
  collapsedArms,
  collapsedAgentSpecs,
  onToggleProblem,
  onToggleArm,
  onToggleSpec,
  onSelectRun,
}: WireframeProblemGroupProps) {
  const isProblemCollapsed = collapsedProblems.has(problem.problem);
  return (
    <div className="flex flex-col gap-2 border-b pb-2 last:border-b-0" style={{ borderColor: C.rowBorder }}>
      <div className="flex items-center gap-1.5 px-2 pt-1 text-xs font-semibold" style={{ color: C.fg2 }}>
        <button
          type="button"
          className="inline-flex size-4 shrink-0 items-center justify-center rounded hover:bg-white/5"
          aria-label={isProblemCollapsed ? 'Expand problem' : 'Collapse problem'}
          onClick={() => onToggleProblem(problem.problem)}
        >
          {isProblemCollapsed ? <ChevronRight size={12} /> : <ChevronDown size={12} />}
        </button>
        <span className="min-w-0 truncate" title={problem.problem}>{truncateProblemLabel(problem.problem)}</span>
        {problem.synthetic && (
          <span className="rounded border px-1 py-0.5 text-[8px] font-semibold uppercase tracking-wide" style={{ color: '#f59e0b', borderColor: '#f59e0b66', background: 'rgba(245, 158, 11, 0.16)' }}>
            synth
          </span>
        )}
      </div>
      {!isProblemCollapsed &&
        problem.arms.map((arm) => (
          <WireframeArmGroup
            key={`${problem.problem}:${arm.arm}`}
            problemName={problem.problem}
            arm={arm}
            selectedRunId={selectedRunId}
            collapsedArms={collapsedArms}
            collapsedAgentSpecs={collapsedAgentSpecs}
            onToggleArm={onToggleArm}
            onToggleSpec={onToggleSpec}
            onSelectRun={onSelectRun}
          />
        ))}
    </div>
  );
}

function useWireframeRunFilters(runs: RunRecord[]) {
  const [problemSearch, setProblemSearch] = useState('');
  const [selectedProviders, setSelectedProviders] = useState<string[]>([]);
  const [selectedAgentSpecs, setSelectedAgentSpecs] = useState<string[]>([]);
  const [selectedSynthetic, setSelectedSynthetic] = useState<SyntheticFilterValue[]>(
    SYNTHETIC_FILTER_OPTIONS.map((option) => option.value),
  );
  const q = problemSearch.trim().toLowerCase();
  const problems = useMemo(() => [...new Set(runs.map((run) => run.problem))].sort(), [runs]);
  const providerOptions = useMemo(() => [...new Set(runs.map(providerValue))].sort(), [runs]);
  const agentSpecOptions = useMemo(() => [...new Set(runs.map((run) => run.agent_spec))].sort(), [runs]);

  useEffect(() => {
    const valid = new Set(providerOptions);
    setSelectedProviders((cur) => (cur.length === 0 ? providerOptions : cur.filter((item) => valid.has(item))));
  }, [providerOptions]);

  useEffect(() => {
    const valid = new Set(agentSpecOptions);
    setSelectedAgentSpecs((cur) => (cur.length === 0 ? agentSpecOptions : cur.filter((item) => valid.has(item))));
  }, [agentSpecOptions]);

  const problemSuggestion = useMemo(() => {
    if (!q) return '';
    const match = problems.find((problem) => problem.toLowerCase().startsWith(q));
    return match && match.toLowerCase() !== q ? match : '';
  }, [q, problems]);

  const grouped = useMemo(() => {
    const providers = new Set(selectedProviders);
    const specs = new Set(selectedAgentSpecs);
    const synthetics = new Set(selectedSynthetic);
    const filtered = runs.filter(
      (run) =>
        (providers.size === 0 || providers.has(providerValue(run))) &&
        (specs.size === 0 || specs.has(run.agent_spec)) &&
        synthetics.has(syntheticFilterValue(run)) &&
        (!q || run.problem.toLowerCase().includes(q)),
    );
    return groupRunsByProblem(filtered);
  }, [runs, q, selectedAgentSpecs, selectedProviders, selectedSynthetic]);

  return {
    problemSearch,
    setProblemSearch,
    problemSuggestion,
    providerOptions,
    agentSpecOptions,
    selectedProviders,
    selectedAgentSpecs,
    selectedSynthetic,
    grouped,
    toggleProvider: (p: string) => setSelectedProviders((cur) => toggleNonEmptySelection(cur, p)),
    toggleAgentSpec: (s: string) => setSelectedAgentSpecs((cur) => toggleNonEmptySelection(cur, s)),
    toggleSynthetic: (v: SyntheticFilterValue) => setSelectedSynthetic((cur) => toggleNonEmptySelection(cur, v)),
  };
}

type WireframeRunSearchBarProps = {
  problemSearch: string;
  problemSuggestion: string;
  filterOpen: boolean;
  onChangeSearch: (value: string) => void;
  onToggleFilter: () => void;
  filterPopover: React.ReactNode;
};

function WireframeRunSearchBar({
  problemSearch,
  problemSuggestion,
  filterOpen,
  onChangeSearch,
  onToggleFilter,
  filterPopover,
}: WireframeRunSearchBarProps) {
  const suggestionSuffix = problemSuggestion ? problemSuggestion.slice(problemSearch.length) : '';
  return (
    <div className="flex items-center gap-2 rounded border px-2 py-1" style={{ borderColor: C.border, background: C.inputSoft }}>
      <Search className="size-3.5 shrink-0" style={{ color: C.fg0 }} />
      <div className="relative min-w-0 flex-1">
        {problemSearch && suggestionSuffix && (
          <div className="pointer-events-none absolute inset-0 flex items-center text-xs">
            <span className="invisible whitespace-pre">{problemSearch}</span>
            <span style={{ color: C.fg0 }}>{suggestionSuffix}</span>
          </div>
        )}
        <input
          value={problemSearch}
          onChange={(event: ChangeEvent<HTMLInputElement>) => onChangeSearch(event.currentTarget.value)}
          onKeyDown={(event) => {
            if (event.key === 'Tab' && problemSuggestion) {
              event.preventDefault();
              onChangeSearch(problemSuggestion);
            }
          }}
          placeholder="Search problems"
          className="relative w-full bg-transparent text-xs outline-none"
          style={{ color: C.fg4 }}
        />
      </div>
      <div className="relative shrink-0" data-wireframe-runs-filter>
        <button
          type="button"
          className="inline-flex size-6 items-center justify-center rounded-md border transition hover:bg-white/5"
          style={{ borderColor: filterOpen ? C.selectedBorder : C.border, color: filterOpen ? C.fg4 : C.fg2, background: filterOpen ? C.subtleStrong : 'transparent' }}
          aria-label="Filter runs"
          title="Filter runs"
          onClick={onToggleFilter}
        >
          <SlidersHorizontal size={13} />
        </button>
        {filterPopover}
      </div>
    </div>
  );
}

type WireframeRunListProps = {
  runs: RunRecord[];
  selectedRunId: string | undefined;
  isLoading: boolean;
  onSelectRun: (id: string) => void;
};

function toggleStringSet(setter: React.Dispatch<React.SetStateAction<Set<string>>>, key: string) {
  setter((prev) => {
    const next = new Set(prev);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    return next;
  });
}

function useCloseFilterOnOutsideClick(filterOpen: boolean, onClose: () => void) {
  useEffect(() => {
    if (!filterOpen) return;
    const close = (event: MouseEvent) => {
      if (!(event.target as HTMLElement).closest('[data-wireframe-runs-filter]')) onClose();
    };
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, [filterOpen, onClose]);
}

function renderRunFilterPopover(filterOpen: boolean, filters: ReturnType<typeof useWireframeRunFilters>) {
  if (!filterOpen) return null;
  return (
    <WireframeRunFilterPopover
      providerOptions={filters.providerOptions}
      agentSpecOptions={filters.agentSpecOptions}
      selectedProviders={filters.selectedProviders}
      selectedAgentSpecs={filters.selectedAgentSpecs}
      selectedSynthetic={filters.selectedSynthetic}
      onToggleProvider={filters.toggleProvider}
      onToggleAgentSpec={filters.toggleAgentSpec}
      onToggleSynthetic={filters.toggleSynthetic}
    />
  );
}

function WireframeRunList({ runs, selectedRunId, onSelectRun, isLoading }: WireframeRunListProps) {
  const [filterOpen, setFilterOpen] = useState(false);
  const [collapsedProblems, setCollapsedProblems] = useState<Set<string>>(new Set());
  const [collapsedArms, setCollapsedArms] = useState<Set<string>>(new Set());
  const [collapsedAgentSpecs, setCollapsedAgentSpecs] = useState<Set<string>>(new Set());
  const filters = useWireframeRunFilters(runs);
  useCloseFilterOnOutsideClick(filterOpen, () => setFilterOpen(false));

  return (
    <aside className="flex h-full min-h-0 w-64 shrink-0 flex-col gap-2 border-r p-2" style={{ borderColor: C.border, background: C.surface }}>
      <WireframeRunSearchBar
        problemSearch={filters.problemSearch}
        problemSuggestion={filters.problemSuggestion}
        filterOpen={filterOpen}
        onChangeSearch={filters.setProblemSearch}
        onToggleFilter={() => setFilterOpen((open) => !open)}
        filterPopover={renderRunFilterPopover(filterOpen, filters)}
      />
      <div className="sb flex min-h-0 flex-1 flex-col gap-1 overflow-auto rounded border" style={{ borderColor: C.border }}>
        {isLoading && <div className="p-2 text-xs" style={{ color: C.fg1 }}>Loading runs…</div>}
        {!isLoading && filters.grouped.length === 0 && <div className="p-2 text-xs" style={{ color: C.fg0 }}>No trials match this filter.</div>}
        {filters.grouped.map((problem) => (
          <WireframeProblemGroup
            key={problem.problem}
            problem={problem}
            selectedRunId={selectedRunId}
            collapsedProblems={collapsedProblems}
            collapsedArms={collapsedArms}
            collapsedAgentSpecs={collapsedAgentSpecs}
            onToggleProblem={(key) => toggleStringSet(setCollapsedProblems, key)}
            onToggleArm={(key) => toggleStringSet(setCollapsedArms, key)}
            onToggleSpec={(key) => toggleStringSet(setCollapsedAgentSpecs, key)}
            onSelectRun={onSelectRun}
          />
        ))}
      </div>
    </aside>
  );
}

export function WireframeRunsPage() {
  const { runId } = useParams<{ runId: string }>();
  const navigate = useNavigate();

  const runs = useQuery({ queryKey: ['runs', 'wireframe'], queryFn: api.runs });

  const onSelectRun = (id: string) => {
    navigate(`/wireframe/runs/${encodeURIComponent(id)}`);
  };

  return (
    <div className="flex h-full min-h-0 flex-1 overflow-hidden" style={{ borderTop: `1px solid ${C.border}` }}>
      <WireframeRunList
        runs={runs.data ?? []}
        isLoading={runs.isLoading}
        selectedRunId={runId}
        onSelectRun={onSelectRun}
      />
      <main className="h-full min-h-0 min-w-0 flex-1 overflow-hidden">
        {runId ? (
          <WireframeRunDetailPanel runId={runId} />
        ) : (
          <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center">
            <span className="text-sm" style={{ color: C.fg3 }}>
              Pick a trial to inspect score, findings, and execution traces.
            </span>
            <span className="max-w-sm text-xs leading-relaxed" style={{ color: C.fg0 }}>
              Use the problem selector to jump between runs and compare outcomes quickly.
            </span>
            <Link
              to="/wireframe"
              className="text-xs underline decoration-dotted underline-offset-2"
              style={{ color: C.accent }}
            >
              Open wireframe experiments
            </Link>
          </div>
        )}
      </main>
    </div>
  );
}
