// Adapted from Raindrop Workshop (MIT) — app/src/components/SpanTree.tsx
import { useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { ChevronsDownUp, ChevronsUpDown, CircleAlert } from 'lucide-react';
import { buildRows, SpanRow, type FlatRow } from '@/components/SpanTreeRow';
import { C } from '@/presentation/colors';
import { toggleSetItem } from '@/presentation/format';
import type { Annotation, Span } from '@/api/types';

const TREE_NAV_KEYS = new Set(['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight', 'Escape']);

function applyFoldKey(key: string, row: FlatRow | undefined, collapsed: Set<string>, toggle: (id: string) => void) {
  if (!row || !row.hasChildren) return;
  const shouldToggle = key === 'ArrowRight' ? collapsed.has(row.span.id) : !collapsed.has(row.span.id);
  if (shouldToggle) toggle(row.span.id);
}

function handleArrowMove(key: string, rows: FlatRow[], index: number, onSelect: (spanId: string | null) => void) {
  const nextIndex = key === 'ArrowDown' ? Math.min(index + 1, rows.length - 1) : Math.max(index - 1, 0);
  const target = rows[nextIndex] ?? rows[0];
  if (target) onSelect(target.span.id);
}

type TreeKeyArgs = {
  key: string;
  rows: FlatRow[];
  selectedSpanId: string | null;
  collapsed: Set<string>;
  onSelect: (spanId: string | null) => void;
  toggle: (id: string) => void;
};

function handleTreeKey({ key, rows, selectedSpanId, collapsed, onSelect, toggle }: TreeKeyArgs) {
  if (key === 'Escape') {
    onSelect(null);
    return;
  }
  const index = rows.findIndex((row) => row.span.id === selectedSpanId);
  if (key === 'ArrowDown' || key === 'ArrowUp') {
    handleArrowMove(key, rows, index, onSelect);
    return;
  }
  if (selectedSpanId) applyFoldKey(key, rows[index], collapsed, toggle);
}

function ErrorJumpButton({ errorCount, onNextError }: { errorCount: number; onNextError: () => void }) {
  if (errorCount === 0) return null;
  const suffix = errorCount === 1 ? '' : 's';
  return (
    <button
      title="Cycle through error spans"
      onClick={onNextError}
      className="num inline-flex items-center gap-1 rounded-full px-1.5 py-px text-[10px] normal-case tracking-normal transition hover:bg-white/10"
      style={{ color: C.red, background: `${C.red}10`, border: `1px solid ${C.red}38` }}
    >
      <CircleAlert className="size-2.5" />
      {errorCount} error{suffix} ▸
    </button>
  );
}

type SpanTreeHeaderProps = {
  errorCount: number;
  onExpandAll: () => void;
  onCollapseSections: () => void;
  onNextError: () => void;
};

function SpanTreeHeader({ errorCount, onExpandAll, onCollapseSections, onNextError }: SpanTreeHeaderProps) {
  return (
    <div
      className="sticky top-0 z-10 flex items-center gap-1.5 px-2 py-1.5"
      style={{ background: C.surface, borderBottom: `1px solid ${C.border}` }}
    >
      <div
        className="flex items-center gap-1.5 text-[9px] font-medium uppercase tracking-wider"
        style={{ color: C.fg0, width: 280 }}
      >
        Span
        <button title="Expand all" className="rounded p-0.5 transition hover:bg-white/10" onClick={onExpandAll}>
          <ChevronsUpDown className="size-3" style={{ color: C.fg1 }} />
        </button>
        <button title="Collapse to sections" className="rounded p-0.5 transition hover:bg-white/10" onClick={onCollapseSections}>
          <ChevronsDownUp className="size-3" style={{ color: C.fg1 }} />
        </button>
        <ErrorJumpButton errorCount={errorCount} onNextError={onNextError} />
      </div>
      <div className="flex-1 text-[9px] font-medium uppercase tracking-wider" style={{ color: C.fg0 }}>
        Timeline
        <span className="ml-2 normal-case tracking-normal" style={{ color: C.fg0 }}>
          ↑↓ navigate · ←→ fold · esc clear
        </span>
      </div>
      <div className="pr-3 text-right text-[9px] font-medium uppercase tracking-wider" style={{ color: C.fg0, width: 58 }}>
        Dur
      </div>
    </div>
  );
}

function groupAnnotationsBySpan(annotations: Annotation[]): Map<string, Annotation[]> {
  const map = new Map<string, Annotation[]>();
  for (const a of annotations) {
    if (!a.span_id) continue;
    const list = map.get(a.span_id) ?? [];
    list.push(a);
    map.set(a.span_id, list);
  }
  return map;
}

function computeTimeBounds(spans: Span[]): { minTime: number; totalDur: number } {
  const starts = spans.filter((s) => s.start_time_ms != null);
  if (starts.length === 0) return { minTime: 0, totalDur: 0 };
  const min = Math.min(...starts.map((s) => s.start_time_ms as number));
  const max = Math.max(...starts.map((s) => s.end_time_ms ?? (s.start_time_ms as number)));
  return { minTime: min, totalDur: Math.max(max - min, 1) };
}

function computeSectionIds(spans: Span[], parentById: Map<string, string | null>): string[] {
  const hasChildren = new Set(spans.map((s) => s.parent_span_id).filter(Boolean) as string[]);
  const rootIds = new Set(
    spans.filter((s) => !s.parent_span_id || !parentById.has(s.parent_span_id)).map((s) => s.id),
  );
  return spans
    .filter((s) => hasChildren.has(s.id) && s.parent_span_id != null && rootIds.has(s.parent_span_id))
    .map((s) => s.id);
}

function revealAncestors(prev: Set<string>, selectedSpanId: string, parentById: Map<string, string | null>): Set<string> {
  const next = new Set(prev);
  let cursor = parentById.get(selectedSpanId) ?? null;
  while (cursor) {
    next.delete(cursor);
    cursor = parentById.get(cursor) ?? null;
  }
  return next;
}

type SpanTreeProps = {
  spans: Span[];
  annotations: Annotation[];
  selectedSpanId: string | null;
  onSelect: (spanId: string | null) => void;
};

export function useSelectedSpanParam() {
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedSpanId = searchParams.get('span');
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
  return { selectedSpanId, selectSpan };
}

function useSpanTreeState(spans: Span[], annotations: Annotation[], selectedSpanId: string | null) {
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const parentById = useMemo(() => new Map(spans.map((s) => [s.id, s.parent_span_id])), [spans]);
  const sectionIds = useMemo(() => computeSectionIds(spans, parentById), [spans, parentById]);
  const errorSpans = useMemo(
    () => buildRows(spans, new Set()).filter((row) => row.span.status === 'ERROR').map((r) => r.span.id),
    [spans],
  );

  useEffect(() => {
    if (!selectedSpanId) return;
    setCollapsed((prev) => revealAncestors(prev, selectedSpanId, parentById));
  }, [selectedSpanId, parentById]);

  const rows = useMemo(() => buildRows(spans, collapsed), [spans, collapsed]);
  const annotationsBySpan = useMemo(() => groupAnnotationsBySpan(annotations), [annotations]);
  const { minTime, totalDur } = useMemo(() => computeTimeBounds(spans), [spans]);

  return {
    collapsed,
    rows,
    errorSpans,
    annotationsBySpan,
    minTime,
    totalDur,
    toggle: (id: string) => setCollapsed((prev) => toggleSetItem(prev, id)),
    expandAll: () => setCollapsed(new Set()),
    collapseSections: () => setCollapsed(new Set(sectionIds)),
  };
}

export function SpanTree({ spans, annotations, selectedSpanId, onSelect }: SpanTreeProps) {
  const state = useSpanTreeState(spans, annotations, selectedSpanId);

  const nextError = () => {
    if (state.errorSpans.length === 0) return;
    const current = selectedSpanId ? state.errorSpans.indexOf(selectedSpanId) : -1;
    onSelect(state.errorSpans[(current + 1) % state.errorSpans.length]);
  };

  if (spans.length === 0) {
    return <div className="p-4 text-xs" style={{ color: C.fg1 }}>No spans recorded for this run.</div>;
  }

  return (
    <div
      className="sb h-full overflow-auto outline-none"
      tabIndex={0}
      role="tree"
      aria-label="Span tree — arrow keys navigate, escape clears selection"
      onKeyDown={(event) => {
        if (!TREE_NAV_KEYS.has(event.key)) return;
        event.preventDefault();
        handleTreeKey({
          key: event.key,
          rows: state.rows,
          selectedSpanId,
          collapsed: state.collapsed,
          onSelect,
          toggle: state.toggle,
        });
      }}
    >
      <SpanTreeHeader
        errorCount={state.errorSpans.length}
        onExpandAll={state.expandAll}
        onCollapseSections={state.collapseSections}
        onNextError={nextError}
      />
      {state.rows.map((row) => (
        <SpanRow
          key={row.span.id}
          row={row}
          selected={row.span.id === selectedSpanId}
          collapsed={state.collapsed.has(row.span.id)}
          minTime={state.minTime}
          totalDur={state.totalDur}
          annotations={state.annotationsBySpan.get(row.span.id) ?? []}
          onSelect={() => onSelect(row.span.id === selectedSpanId ? null : row.span.id)}
          onToggle={() => state.toggle(row.span.id)}
        />
      ))}
    </div>
  );
}
