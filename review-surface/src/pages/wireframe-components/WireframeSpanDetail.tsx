import { MessageSquarePlus, X } from 'lucide-react';
import { SpanDetail } from '@/components/SpanDetail';
import { C } from '@/presentation/colors';
import type { Annotation, Span } from '@/api/types';

export function WireframeSpanDetail({
  span,
  annotations,
  onAnnotate,
  onClose,
}: {
  span: Span;
  annotations: Annotation[];
  onAnnotate: () => void;
  onClose: () => void;
}) {
  return (
    <SpanDetail
      span={span}
      annotations={annotations}
      payloadBackground={C.subtle}
      headerActions={
        <>
          <button
            className="inline-flex items-center rounded p-1 transition hover:bg-white/10"
            style={{ color: C.accent, border: `1px solid ${C.selectedBorder}` }}
            title="Annotate this span"
            aria-label="Annotate this span"
            onClick={onAnnotate}
          >
            <MessageSquarePlus className="size-3" />
          </button>
          <button
            className="inline-flex items-center rounded p-1 transition hover:bg-white/10"
            style={{ color: C.fg2, border: `1px solid ${C.border}` }}
            title="Close span details"
            aria-label="Close span details"
            onClick={onClose}
          >
            <X className="size-3" />
          </button>
        </>
      }
    />
  );
}
