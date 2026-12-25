import { useRef, useState, type RefObject } from 'react';
import { ChevronDown, ChevronRight, MessageSquarePlus, X } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';
import { GateChips } from '@/components/GateChips';
import { SearchPanel } from '@/components/SearchPanel';
import { SpanTree } from '@/components/SpanTree';
import { C } from '@/presentation/colors';
import { api } from '@/api/client';
import type { Annotation, AnnotationKind, RunDetail as RunDetailData, Span } from '@/api/types';
import { WireframeAnnotationCards } from './WireframeAnnotationCards';
import { WireframeRunHeader } from './WireframeRunHeader';
import { WireframeScorecardPanel } from './WireframeScorecardPanel';
import { WireframeSpanDetail } from './WireframeSpanDetail';

const KIND_ORDER: Record<Annotation['kind'], number> = { issue: 0, note: 1, good: 2 };

function sortedAnnotations(annotations: Annotation[]): Annotation[] {
  return [...annotations].sort(
    (a, b) => KIND_ORDER[a.kind] - KIND_ORDER[b.kind] || a.created_at - b.created_at,
  );
}

type WireframeAnnotationModalProps = {
  targetSpan: Span | null;
  pending: boolean;
  textareaRef: RefObject<HTMLTextAreaElement>;
  onClose: () => void;
  onSubmit: (note: string) => void;
};

function AnnotationModalHeader({ targetSpan, onClose }: { targetSpan: Span | null; onClose: () => void }) {
  return (
    <div className="mb-2 flex items-center gap-2">
      <MessageSquarePlus className="size-3.5" style={{ color: C.accent }} />
      <span className="text-xs font-medium" style={{ color: C.fg4 }}>
        {targetSpan ? 'Annotate this span' : 'Annotate this run'}
      </span>
      <span className="min-w-0 flex-1 truncate text-[10px]" style={{ color: C.fg0 }}>
        {targetSpan ? targetSpan.name : 'run note'}
      </span>
      <button
        type="button"
        className="inline-flex size-6 items-center justify-center rounded border hover:bg-white/5"
        style={{ borderColor: C.border, color: C.fg2 }}
        onClick={onClose}
        aria-label="Close annotation form"
      >
        <X className="size-3.5" />
      </button>
    </div>
  );
}

function WireframeAnnotationModal({ targetSpan, pending, textareaRef, onClose, onSubmit }: WireframeAnnotationModalProps) {
  const [note, setNote] = useState('');
  const save = () => {
    const trimmed = note.trim();
    if (!trimmed || pending) return;
    onSubmit(trimmed);
  };

  return (
    <div className="fixed inset-0 z-40 flex items-end justify-end p-4" style={{ background: C.overlay }}>
      <div className="w-full max-w-md rounded-lg border p-3 shadow-2xl" style={{ background: C.surface, borderColor: C.border }}>
        <AnnotationModalHeader targetSpan={targetSpan} onClose={onClose} />
        <textarea
          ref={textareaRef}
          value={note}
          onChange={(event) => setNote(event.currentTarget.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
              event.preventDefault();
              save();
            }
          }}
          placeholder="What did you notice?"
          className="sb min-h-[88px] w-full resize-y rounded-md px-2 py-1.5 text-xs outline-none"
          style={{ border: `1px solid ${C.border}`, background: C.input, color: C.fg4 }}
        />
        <div className="mt-2 flex items-center justify-end gap-2">
          <button type="button" className="rounded-md border px-2.5 py-1 text-[11px]" style={{ borderColor: C.border, color: C.fg2 }} onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            onClick={save}
            disabled={pending || note.trim().length === 0}
            className="rounded-md px-2.5 py-1 text-[11px] font-medium disabled:opacity-40"
            style={{ background: C.button, color: C.buttonFg, border: `1px solid ${C.borderLight}` }}
          >
            {pending ? 'Saving...' : 'Save note'}
          </button>
        </div>
      </div>
    </div>
  );
}

function WireframeRunFindingsSection({
  annotations,
  spanNameById,
  onSelectSpan,
}: {
  annotations: Annotation[];
  spanNameById: Map<string, string>;
  onSelectSpan: (spanId: string | null) => void;
}) {
  const [findingsOpen, setFindingsOpen] = useState(false);
  if (annotations.length === 0) return null;
  return (
    <section className="rounded-lg p-2.5" style={{ background: C.surface, border: `1px solid ${C.border}` }}>
      <button
        className={`${findingsOpen ? 'mb-2' : ''} flex items-center gap-2 text-left`}
        onClick={() => setFindingsOpen((open) => !open)}
      >
        {findingsOpen ? (
          <ChevronDown className="size-3.5" style={{ color: C.fg0 }} />
        ) : (
          <ChevronRight className="size-3.5" style={{ color: C.fg0 }} />
        )}
        <span className="text-xs font-medium" style={{ color: C.fg3 }}>Findings</span>
      </button>
      {findingsOpen && (
        <div className="sb grid max-h-72 gap-1.5 overflow-auto xl:grid-cols-2">
          <WireframeAnnotationCards annotations={annotations} spanNameById={spanNameById} onJumpToSpan={onSelectSpan} />
        </div>
      )}
    </section>
  );
}

function WireframeRunTraceSection({
  runId,
  data,
  selectedSpan,
  selectedSpanId,
  onSelectSpan,
  onAnnotateSpan,
}: {
  runId: string;
  data: RunDetailData;
  selectedSpan: Span | null;
  selectedSpanId: string | null;
  onSelectSpan: (spanId: string | null) => void;
  onAnnotateSpan: (span: Span) => void;
}) {
  return (
    <section className="flex min-h-[420px] flex-1 flex-col overflow-hidden rounded-lg" style={{ border: `1px solid ${C.border}` }}>
      <SearchPanel runId={runId} onSelect={onSelectSpan} frameless />
      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <div className="min-h-0 flex-1 lg:basis-[60%]" style={{ borderRight: selectedSpan ? `1px solid ${C.border}` : 'none' }}>
          <SpanTree spans={data.spans} annotations={data.annotations} selectedSpanId={selectedSpanId} onSelect={onSelectSpan} />
        </div>
        {selectedSpan && (
          <div className="min-h-0 flex-1 overflow-hidden lg:basis-[40%]" style={{ background: C.surface }}>
            <WireframeSpanDetail
              span={selectedSpan}
              annotations={data.annotations}
              onAnnotate={() => onAnnotateSpan(selectedSpan)}
              onClose={() => onSelectSpan(null)}
            />
          </div>
        )}
      </div>
    </section>
  );
}

function useWireframeRunDetail(runId: string) {
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedSpanId = searchParams.get('span');
  const detail = useQuery({ queryKey: ['run-detail', runId], queryFn: () => api.runDetail(runId) });
  const createMutation = useMutation({
    mutationFn: (input: { kind: AnnotationKind; note: string; span_id: string | null }) =>
      api.createAnnotation({ run_id: runId, span_id: input.span_id, kind: input.kind, note: input.note }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['run-detail', runId] });
      void queryClient.invalidateQueries({ queryKey: ['annotations', runId] });
    },
  });
  const selectSpan = (spanId: string | null) => {
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (spanId) next.set('span', spanId);
        else next.delete('span');
        return next;
      },
      { replace: true },
    );
  };
  return { detail, createMutation, selectedSpanId, selectSpan };
}

export function WireframeRunDetailPanel({ runId }: { runId: string }) {
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const [annotationTarget, setAnnotationTarget] = useState<Span | null | undefined>(undefined);
  const { detail, createMutation, selectedSpanId, selectSpan } = useWireframeRunDetail(runId);

  if (detail.isLoading) {
    return <div className="flex h-full items-center justify-center text-xs" style={{ color: C.fg1 }}>Loading run…</div>;
  }
  if (detail.isError || !detail.data) {
    const message = (detail.error as Error | null)?.message ?? 'unknown error';
    return <div className="flex h-full items-center justify-center text-xs" style={{ color: C.red }}>{`Failed to load trial: ${message}`}</div>;
  }

  const data: RunDetailData = detail.data;
  const selectedSpan = selectedSpanId ? (data.spans.find((s) => s.id === selectedSpanId) ?? null) : null;
  const annotations = sortedAnnotations(data.annotations);
  const spanNameById = new Map(data.spans.map((s) => [s.id, s.name]));

  return (
    <div className="sb flex h-full min-h-0 flex-col gap-3 overflow-y-auto overflow-x-hidden p-3">
      <WireframeRunHeader run={data.run} onAnnotateRun={() => setAnnotationTarget(null)}>
        <GateChips spans={data.spans} onSelect={selectSpan} />
      </WireframeRunHeader>
      <WireframeScorecardPanel spans={data.spans} onSelect={selectSpan} />
      <WireframeRunFindingsSection annotations={annotations} spanNameById={spanNameById} onSelectSpan={selectSpan} />
      <WireframeRunTraceSection runId={runId} data={data} selectedSpan={selectedSpan} selectedSpanId={selectedSpanId} onSelectSpan={selectSpan} onAnnotateSpan={setAnnotationTarget} />
      {annotationTarget !== undefined && (
        <WireframeAnnotationModal
          targetSpan={annotationTarget}
          pending={createMutation.isPending}
          textareaRef={textareaRef}
          onClose={() => setAnnotationTarget(undefined)}
          onSubmit={(note) => {
            createMutation.mutate(
              { kind: 'note', note, span_id: annotationTarget?.id ?? null },
              { onSuccess: () => setAnnotationTarget(undefined) },
            );
          }}
        />
      )}
    </div>
  );
}
