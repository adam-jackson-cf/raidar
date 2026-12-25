// Adapted from Raindrop Workshop (MIT) — app/src/components/JsonView.tsx
import React, { useMemo, useState } from 'react';
import { C } from '@/presentation/colors';

const MONO = 'ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace';
const SIZE = 11;
const LH = 1.4;
const ROW_GAP = 2;
const INDENT = 20;

const mono: React.CSSProperties = { fontFamily: MONO, fontSize: SIZE, lineHeight: LH };

const dc = {
  key: C.fg3,
  string: '#b5a078',
  number: '#7aaccc',
  boolean: '#6ab',
  null: C.fg0,
  brace: C.fg0,
  comma: C.fg0,
  guide: 'rgba(255,255,255,0.06)',
  guideHover: 'rgba(255,255,255,0.15)',
  count: C.fg0,
  arrow: C.fg1,
};

const Arrow: React.FC<{ open: boolean }> = ({ open }) => (
  <svg
    width={14}
    height={14}
    viewBox="0 0 24 24"
    fill="none"
    stroke={dc.arrow}
    strokeWidth={2}
    strokeLinecap="round"
    strokeLinejoin="round"
    style={{
      display: 'inline-block',
      verticalAlign: 'middle',
      marginRight: 3,
      transition: 'transform 0.15s',
      transform: open ? 'rotate(90deg)' : '',
    }}
  >
    <polyline points="9 18 15 12 9 6" />
  </svg>
);

const Key: React.FC<{ name: string; isIdx?: boolean }> = ({ name, isIdx }) => (
  <span style={{ color: dc.key, fontWeight: isIdx ? 400 : 600, fontFamily: MONO }}>{name}</span>
);

const ExpandableString: React.FC<{ value: string }> = ({ value }) => {
  const [expanded, setExpanded] = useState(false);
  const display = expanded ? value : value.slice(0, 300) + '…';
  return (
    <>
      <span style={{ color: dc.string, fontFamily: MONO }}>&quot;{display}&quot;</span>
      <span
        onClick={(e) => {
          e.stopPropagation();
          setExpanded(!expanded);
        }}
        style={{
          color: C.accent,
          cursor: 'pointer',
          fontSize: SIZE - 1,
          marginLeft: 4,
          fontFamily: MONO,
          userSelect: 'none',
        }}
      >
        {expanded ? 'less' : 'more'}
      </span>
    </>
  );
};

function renderPrimitive(value: unknown): { color: string; italic: boolean; display: React.ReactNode } {
  if (value === null || value === undefined) {
    return { color: dc.null, italic: true, display: String(value) };
  }
  if (typeof value === 'boolean') return { color: dc.boolean, italic: false, display: String(value) };
  if (typeof value === 'number') return { color: dc.number, italic: false, display: String(value) };
  if (typeof value === 'string') {
    const display = value.length > 300 ? <ExpandableString value={value} /> : <>&quot;{value}&quot;</>;
    return { color: dc.string, italic: false, display };
  }
  return { color: C.fg2, italic: false, display: String(value) };
}

function KeyPrefix({ keyName }: { keyName?: string | number }) {
  if (keyName === undefined) return null;
  return (
    <>
      <Key name={String(keyName)} isIdx={typeof keyName === 'number'} />
      <span style={{ color: dc.brace, fontFamily: MONO }}>: </span>
    </>
  );
}

function formatCollectionCount(count: number, isArr: boolean): string {
  const unit = isArr ? (count === 1 ? 'item' : 'items') : count === 1 ? 'key' : 'keys';
  return `${count} ${unit}`;
}

type NodeProps = {
  keyName?: string | number;
  value: unknown;
  depth: number;
  maxExpand: number;
  isLast: boolean;
};

const JsonCollection: React.FC<NodeProps & { isArr: boolean }> = ({
  keyName,
  value,
  depth,
  maxExpand,
  isLast,
  isArr,
}) => {
  const [open, setOpen] = useState(depth < maxExpand);
  const trail = isLast ? '' : ',';
  const entries: [string | number, unknown][] = isArr
    ? (value as unknown[]).map((v, i) => [i, v])
    : Object.entries(value as Record<string, unknown>);
  const [openBrace, closeBrace] = isArr ? ['[', ']'] : ['{', '}'];

  if (entries.length === 0) {
    return (
      <div style={{ ...mono, paddingLeft: depth * INDENT }}>
        <KeyPrefix keyName={keyName} />
        <span style={{ color: dc.brace, fontFamily: MONO }}>
          {openBrace}
          {closeBrace}
        </span>
        <span style={{ color: dc.comma, fontFamily: MONO }}>{trail}</span>
      </div>
    );
  }

  if (!open) {
    return (
      <div
        style={{ ...mono, paddingLeft: depth * INDENT, cursor: 'pointer' }}
        onClick={(e) => {
          e.stopPropagation();
          setOpen(true);
        }}
      >
        <Arrow open={false} />
        <KeyPrefix keyName={keyName} />
        <span style={{ color: dc.brace, fontFamily: MONO }}>{openBrace}</span>
        <span style={{ color: dc.count, fontFamily: MONO, fontSize: SIZE - 1, margin: '0 4px' }}>
          {formatCollectionCount(entries.length, isArr)}
        </span>
        <span style={{ color: dc.brace, fontFamily: MONO }}>{closeBrace}</span>
        <span style={{ color: dc.comma, fontFamily: MONO }}>{trail}</span>
      </div>
    );
  }

  return (
    <div>
      <div
        style={{ ...mono, paddingLeft: depth * INDENT, cursor: 'pointer' }}
        onClick={(e) => {
          e.stopPropagation();
          setOpen(false);
        }}
      >
        <Arrow open />
        <KeyPrefix keyName={keyName} />
        <span style={{ color: dc.brace, fontFamily: MONO }}>{openBrace}</span>
      </div>
      <div style={{ position: 'relative' }}>
        <div
          style={{
            position: 'absolute',
            top: 0,
            bottom: 0,
            left: depth * INDENT + 5,
            width: 8,
            borderLeft: `1px solid ${dc.guide}`,
            cursor: 'pointer',
            transition: 'border-color 0.1s',
          }}
          onClick={(e) => {
            e.stopPropagation();
            setOpen(false);
          }}
          onMouseEnter={(e) => {
            e.currentTarget.style.borderLeftColor = dc.guideHover;
          }}
          onMouseLeave={(e) => {
            e.currentTarget.style.borderLeftColor = dc.guide;
          }}
        />
        {entries.map(([k, v], i) => (
          <JsonNode
            key={typeof k === 'number' ? i : k}
            keyName={k}
            value={v}
            depth={depth + 1}
            maxExpand={maxExpand}
            isLast={i === entries.length - 1}
          />
        ))}
      </div>
      <div style={{ ...mono, paddingLeft: depth * INDENT + 10 }}>
        <span style={{ color: dc.brace, fontFamily: MONO }}>{closeBrace}</span>
        <span style={{ color: dc.comma, fontFamily: MONO }}>{trail}</span>
      </div>
    </div>
  );
};

const JsonNode: React.FC<NodeProps> = (props) => {
  const { keyName, value, depth, isLast } = props;
  if (value !== null && typeof value === 'object') {
    return <JsonCollection {...props} isArr={Array.isArray(value)} />;
  }
  const { color, italic, display } = renderPrimitive(value);
  return (
    <div style={{ ...mono, paddingLeft: depth * INDENT, wordBreak: 'break-word', marginTop: ROW_GAP }}>
      <KeyPrefix keyName={keyName} />
      <span style={{ color, fontStyle: italic ? 'italic' : 'normal', fontFamily: MONO }}>{display}</span>
      <span style={{ color: dc.comma, fontFamily: MONO }}>{isLast ? '' : ','}</span>
    </div>
  );
};

function parseJsonString(value: string): unknown {
  const s = value.trim();
  const isBraceWrapped = (s[0] === '{' && s[s.length - 1] === '}') || (s[0] === '[' && s[s.length - 1] === ']');
  if (!isBraceWrapped) return value;
  try {
    const parsed = JSON.parse(s) as unknown;
    return parsed && typeof parsed === 'object' ? deepParseJson(parsed) : value;
  } catch {
    return value;
  }
}

function deepParseJson(value: unknown): unknown {
  if (typeof value === 'string') return parseJsonString(value);
  if (Array.isArray(value)) return value.map(deepParseJson);
  if (value && typeof value === 'object') {
    const result: Record<string, unknown> = {};
    for (const [k, val] of Object.entries(value as Record<string, unknown>)) {
      result[k] = deepParseJson(val);
    }
    return result;
  }
  return value;
}

export function JsonView({ data, maxExpand = 3 }: { data: unknown; maxExpand?: number }) {
  const parsed = useMemo(() => {
    if (typeof data !== 'string') return data;
    try {
      return JSON.parse(data) as unknown;
    } catch {
      return data;
    }
  }, [data]);

  const normalized = useMemo(() => deepParseJson(parsed), [parsed]);

  if (parsed !== null && typeof parsed === 'object') {
    return (
      <div style={{ fontFamily: MONO, fontSize: SIZE }} onClick={(e) => e.stopPropagation()}>
        <JsonNode value={normalized} depth={0} maxExpand={maxExpand} isLast />
      </div>
    );
  }

  return (
    <pre
      style={{
        fontFamily: MONO,
        fontSize: SIZE,
        color: C.fg2,
        whiteSpace: 'pre-wrap',
        wordBreak: 'break-word',
        margin: 0,
      }}
    >
      {String(parsed)}
    </pre>
  );
}
