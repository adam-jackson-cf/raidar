import { useEffect, useRef } from 'react';
import { ChevronRight } from 'lucide-react';
import { AnnotationChip } from '@/components/AnnotationChip';
import { C, SPAN_TYPE_INFO } from '@/presentation/colors';
import { fmtDuration } from '@/presentation/format';
import type { Annotation, Span } from '@/api/types';

export interface FlatRow {
  span: Span;
  depth: number;
  hasChildren: boolean;
}

export function buildRows(spans: Span[], collapsed: Set<string>): FlatRow[] {
  const byId = new Map(spans.map((s) => [s.id, s]));
  const children = new Map<string, Span[]>();
  const roots: Span[] = [];
  for (const s of spans) {
    if (!s.parent_span_id || !byId.has(s.parent_span_id)) {
      roots.push(s);
    } else {
      const list = children.get(s.parent_span_id) ?? [];
      list.push(s);
      children.set(s.parent_span_id, list);
    }
  }
  const rows: FlatRow[] = [];
  const walk = (span: Span, depth: number) => {
    const kids = children.get(span.id) ?? [];
    rows.push({ span, depth, hasChildren: kids.length > 0 });
    if (!collapsed.has(span.id)) {
      for (const kid of kids) walk(kid, depth + 1);
    }
  };
  for (const root of roots) walk(root, 0);
  return rows;
}

function spanRowStyle(selected: boolean, isErr: boolean): React.CSSProperties {
  const background = selected ? C.selected : isErr ? C.traceErrorBg : 'transparent';
  const borderColor = selected ? C.accent : isErr ? C.red : 'transparent';
  return {
    minHeight: 28,
    borderBottom: `1px solid ${C.rowBorder}`,
    background,
    borderLeft: `2px solid ${borderColor}`,
    transition: 'background 0.2s ease',
  };
}

function SpanFoldControl({
  hasChildren,
  collapsed,
  onToggle,
}: {
  hasChildren: boolean;
  collapsed: boolean;
  onToggle: () => void;
}) {
  if (!hasChildren) return <span className="size-4 flex-shrink-0" />;
  return (
    <button
      className="flex size-4 flex-shrink-0 items-center justify-center rounded transition hover:bg-white/10"
      title={collapsed ? 'Expand' : 'Collapse'}
      onClick={(e) => {
        e.stopPropagation();
        onToggle();
      }}
    >
      <ChevronRight
        className="size-3 transition-transform"
        style={{ color: C.fg1, transform: collapsed ? '' : 'rotate(90deg)' }}
      />
    </button>
  );
}

function SpanTimelineBar({
  span,
  minTime,
  totalDur,
  color,
  selected,
}: {
  span: Span;
  minTime: number;
  totalDur: number;
  color: string;
  selected: boolean;
}) {
  if (span.start_time_ms == null || totalDur <= 0) {
    return <div className="relative mx-2 flex-1" style={{ height: 10 }} />;
  }
  const leftPct = ((span.start_time_ms - minTime) / totalDur) * 100;
  const widthPct = Math.max(((span.duration_ms ?? 0) / totalDur) * 100, 0.5);
  return (
    <div className="relative mx-2 flex-1" style={{ height: 10 }}>
      <div
        className="absolute rounded-sm"
        style={{
          left: `${leftPct}%`,
          width: `${widthPct}%`,
          top: 0,
          height: 10,
          minWidth: 2,
          backgroundColor: color,
          boxShadow: `0 0 8px ${color}80`,
          opacity: selected ? 1 : 0.85,
        }}
      />
    </div>
  );
}

type SpanRowProps = {
  row: FlatRow;
  selected: boolean;
  collapsed: boolean;
  minTime: number;
  totalDur: number;
  annotations: Annotation[];
  onSelect: () => void;
  onToggle: () => void;
};

function SpanRowLabel({
  row,
  collapsed,
  accentColor,
  annotations,
  onToggle,
}: {
  row: FlatRow;
  collapsed: boolean;
  accentColor: string;
  annotations: Annotation[];
  onToggle: () => void;
}) {
  const { span, depth, hasChildren } = row;
  const info = SPAN_TYPE_INFO[span.span_type];
  return (
    <div
      className="flex min-w-0 flex-shrink-0 items-center gap-1.5"
      style={{ width: 280, paddingLeft: depth * 14 + 6 }}
    >
      <SpanFoldControl hasChildren={hasChildren} collapsed={collapsed} onToggle={onToggle} />
      <span
        className="num rounded px-1 py-0.5 text-[9px] font-bold"
        style={{ color: info.color, background: `${info.color}12` }}
      >
        {info.label}
      </span>
      <span className="num truncate text-[11px]" style={{ color: accentColor }} title={span.name}>
        {span.name}
      </span>
      {annotations.map((a) => (
        <AnnotationChip key={a.id} annotation={a} />
      ))}
    </div>
  );
}

export function SpanRow({
  row,
  selected,
  collapsed,
  minTime,
  totalDur,
  annotations,
  onSelect,
  onToggle,
}: SpanRowProps) {
  const { span } = row;
  const info = SPAN_TYPE_INFO[span.span_type];
  const isErr = span.status === 'ERROR';
  const accentColor = isErr ? C.red : info.color;
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (selected) ref.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }, [selected]);

  return (
    <div
      ref={ref}
      data-span-row={span.id}
      className="flex cursor-pointer items-center"
      style={spanRowStyle(selected, isErr)}
      onClick={onSelect}
    >
      <SpanRowLabel
        row={row}
        collapsed={collapsed}
        accentColor={accentColor}
        annotations={annotations}
        onToggle={onToggle}
      />
      <SpanTimelineBar
        span={span}
        minTime={minTime}
        totalDur={totalDur}
        color={accentColor}
        selected={selected}
      />
      <div className="flex-shrink-0 pr-3 text-right" style={{ width: 58 }}>
        <span className="num text-[10px]" style={{ color: C.fg0 }}>
          {fmtDuration(span.duration_ms)}
        </span>
      </div>
    </div>
  );
}
