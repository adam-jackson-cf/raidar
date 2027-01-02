// Adapted from Raindrop Workshop (MIT) — app/src/components/RunDetail.tsx (layout)
import { useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { api } from '@/api/client';
import { RunListItem } from '@/components/RunListItem';
import { SearchPanel } from '@/components/SearchPanel';
import { SpanDetail } from '@/components/SpanDetail';
import { SpanTree, useSelectedSpanParam } from '@/components/SpanTree';
import { RunFindingsSection } from '@/pages/RunFindingsPanel';
import { RunSummaryPanels } from '@/pages/RunSummaryPanels';
import { C } from '@/presentation/colors';
import type { Annotation, AnnotationKind, RunDetail as RunDetailData } from '@/api/types';

const KIND_ORDER: Record<Annotation['kind'], number> = { issue: 0, note: 1, good: 2 };

function sortedAnnotations(annotations: Annotation[]): Annotation[] {
  return [...annotations].sort(
    (a, b) => KIND_ORDER[a.kind] - KIND_ORDER[b.kind] || a.id.localeCompare(b.id),
  );
}

function RunDetailError({ runId, error }: { runId: string; error: unknown }) {
  const message = (error as Error | null)?.message ?? 'unknown error';
  const notFound = message.includes('404');
  return (
    <div className="flex h-full flex-col items-center justify-center gap-1.5">
      <span className="text-sm" style={{ color: notFound ? C.fg3 : C.red }}>
        {notFound ? 'Trial not found' : `Failed to load trial: ${message}`}
      </span>
      <span className="text-xs" style={{ color: C.fg0 }}>
        {notFound
          ? `No projected trial with id “${runId}”. Re-run make review-surface-data if the job exists.`
          : 'Check that the review-surface server is running.'}
      </span>
    </div>
  );
}

function RunTraceSection({
  runId,
  data,
  selectedSpan,
  selectedSpanId,
  onSelectSpan,
  onFocusAnnotate,
}: {
  runId: string;
  data: RunDetailData;
  selectedSpan: RunDetailData['spans'][number] | null;
  selectedSpanId: string | null;
  onSelectSpan: (spanId: string | null) => void;
  onFocusAnnotate: () => void;
}) {
  return (
    <div
      className="flex min-h-[420px] flex-1 flex-col overflow-hidden rounded-lg"
      style={{ border: `1px solid ${C.border}` }}
    >
      <SearchPanel runId={runId} onSelect={onSelectSpan} frameless />
      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <div
          className="min-h-0 flex-1 lg:basis-[60%]"
          style={{ borderRight: selectedSpan ? `1px solid ${C.border}` : 'none' }}
        >
          <SpanTree
            spans={data.spans}
            annotations={data.annotations}
            selectedSpanId={selectedSpanId}
            onSelect={onSelectSpan}
          />
        </div>
        {selectedSpan && (
          <div className="min-h-0 lg:basis-[40%]" style={{ background: C.surface }}>
            <SpanDetail span={selectedSpan} annotations={data.annotations} onAnnotate={onFocusAnnotate} />
          </div>
        )}
      </div>
    </div>
  );
}

function useRunDetailState(runId: string) {
  const queryClient = useQueryClient();
  const { selectedSpanId, selectSpan } = useSelectedSpanParam();
  const detail = useQuery({ queryKey: ['run-detail', runId], queryFn: () => api.runDetail(runId) });
  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['run-detail', runId] });
    void queryClient.invalidateQueries({ queryKey: ['annotations', runId] });
  };
  const createMutation = useMutation({
    mutationFn: (input: { kind: AnnotationKind; note: string; span_id: string | null }) =>
      api.createAnnotation({ run_id: runId, span_id: input.span_id, kind: input.kind, note: input.note }),
    onSuccess: invalidate,
  });
  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.deleteAnnotation(id),
    onSuccess: invalidate,
  });
  return { detail, selectedSpanId, createMutation, deleteMutation, selectSpan };
}

function RunDetailView({ runId }: { runId: string }) {
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const { detail, selectedSpanId, createMutation, deleteMutation, selectSpan } = useRunDetailState(runId);

  if (detail.isLoading) {
    return <div className="flex h-full items-center justify-center text-xs" style={{ color: C.fg1 }}>Loading trial…</div>;
  }
  if (detail.isError || !detail.data) {
    return <RunDetailError runId={runId} error={detail.error} />;
  }

  const data: RunDetailData = detail.data;
  const selectedSpan = selectedSpanId ? (data.spans.find((s) => s.id === selectedSpanId) ?? null) : null;
  const spanNameById = new Map(data.spans.map((s) => [s.id, s.name]));
  const annotations = sortedAnnotations(data.annotations);
  const focusAnnotate = () => {
    textareaRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    textareaRef.current?.focus();
  };

  return (
    <div className="sb flex h-full flex-col gap-3 overflow-auto p-3">
      <RunSummaryPanels data={data} selectedSpanId={selectedSpanId} onSelectSpan={selectSpan} />
      <RunFindingsSection
        annotations={annotations} spanNameById={spanNameById} selectedSpan={selectedSpan}
        pending={createMutation.isPending} textareaRef={textareaRef} onSelectSpan={selectSpan}
        onCreate={(input) => createMutation.mutate(input)}
        onDelete={(id) => { if (id.startsWith('user-')) deleteMutation.mutate(id); }}
      />
      <RunTraceSection
        runId={runId} data={data} selectedSpan={selectedSpan} selectedSpanId={selectedSpanId}
        onSelectSpan={selectSpan} onFocusAnnotate={focusAnnotate}
      />
    </div>
  );
}

function RunsSidebarList({
  runs,
  runId,
  filter,
  onSelectRun,
}: {
  runs: { data?: RunDetailData['run'][]; isLoading: boolean; isError: boolean };
  runId: string | undefined;
  filter: string;
  onSelectRun: (id: string) => void;
}) {
  const filtered = useMemo(() => {
    const list = runs.data ?? [];
    const q = filter.trim().toLowerCase();
    if (!q) return list;
    return list.filter(
      (r) => r.problem.toLowerCase().includes(q) || r.agent_spec.toLowerCase().includes(q) || r.id.toLowerCase().includes(q),
    );
  }, [runs.data, filter]);

  const grouped = useMemo(() => {
    const groups = new Map<string, { problem: string; spec: string; experimentId: string; runs: typeof filtered }>();
    for (const run of filtered) {
      const entry = groups.get(run.experiment_id) ?? {
        problem: `${run.problem}@${run.arm}`,
        spec: run.agent_spec,
        experimentId: run.experiment_id,
        runs: [],
      };
      entry.runs.push(run);
      groups.set(run.experiment_id, entry);
    }
    return [...groups.values()];
  }, [filtered]);

  return (
    <div className="sb flex min-h-0 flex-1 flex-col gap-1 overflow-auto">
      {runs.isLoading && <div className="p-2 text-xs" style={{ color: C.fg1 }}>Loading runs…</div>}
      {runs.isError && <div className="p-2 text-xs" style={{ color: C.red }}>Failed to load trials.</div>}
      {grouped.map((group) => (
        <div key={group.experimentId} className="flex flex-col gap-1">
          <div className="sticky top-0 z-10 flex flex-col px-1 py-1" style={{ background: C.surface }} title={group.experimentId}>
            <span className="truncate text-[10px] font-medium" style={{ color: C.fg2 }}>{group.problem}</span>
            <span className="num truncate text-[9px]" style={{ color: C.cyan }}>{group.spec}</span>
          </div>
          {group.runs.map((run) => (
            <RunListItem key={run.id} run={run} selected={run.id === runId} onClick={() => onSelectRun(run.id)} />
          ))}
        </div>
      ))}
      {runs.data && filtered.length === 0 && (
        <div className="p-2 text-xs" style={{ color: C.fg0 }}>No trials match the filter.</div>
      )}
    </div>
  );
}

function RunsEmptyState() {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center">
      <span className="text-sm" style={{ color: C.fg2 }}>
        Pick a trial to see why it scored what it did
      </span>
      <span className="max-w-sm text-xs leading-relaxed" style={{ color: C.fg0 }}>
        Each run opens with a plain-language verdict, the scorecard behind it, the issues Raidar found, and the full execution trace.
      </span>
      <span className="max-w-sm text-xs leading-relaxed" style={{ color: C.fg0 }}>
        Not sure where to start? Compare agent specs on the{' '}
        <Link to="/" className="underline decoration-dotted underline-offset-2" style={{ color: C.accent }}>Experiments</Link>{' '}
        page — it points you to the run worth opening first.
      </span>
    </div>
  );
}

export function RunsPage() {
  const { runId } = useParams<{ runId: string }>();
  const navigate = useNavigate();
  const [filter, setFilter] = useState('');
  const runs = useQuery({ queryKey: ['runs'], queryFn: api.runs });

  return (
    <div className="flex min-h-0 flex-1">
      <aside className="flex w-72 shrink-0 flex-col gap-2 p-2.5" style={{ borderRight: `1px solid ${C.border}`, background: C.surface }}>
        <input
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          placeholder="Filter problem / agent spec / id…"
          className="rounded-md px-2 py-1.5 text-xs outline-none"
          style={{ border: `1px solid ${C.border}`, background: 'rgba(0,0,0,0.45)', color: C.fg4 }}
        />
        <RunsSidebarList runs={runs} runId={runId} filter={filter} onSelectRun={(id) => navigate(`/runs/${encodeURIComponent(id)}`)} />
      </aside>
      <main className="min-w-0 flex-1">
        {runId ? <RunDetailView key={runId} runId={runId} /> : <RunsEmptyState />}
      </main>
    </div>
  );
}
