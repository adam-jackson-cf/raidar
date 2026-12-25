// Run search, outline, and span payload slicing for the review-surface API.
import vm from 'node:vm';

const MAX_SEARCH_PATTERN_CHARS = 256;
const MAX_REGEX_PATTERN_CHARS = 200;
const MAX_SEARCH_BUDGET_MS = 100;
const MAX_PER_SPAN_MATCHES = 10;
const SEARCH_SCOPES = [
  ['span_input', (span) => span.input_payload],
  ['span_output', (span) => span.output_payload],
  ['span_attributes', (span) => span.attributes],
];

function recordToolCall(toolsByName, span) {
  const entry = toolsByName.get(span.name) ?? { name: span.name, count: 0, errors: 0, example: null };
  entry.count += 1;
  if (span.status === 'ERROR') entry.errors += 1;
  if (!entry.example || span.status === 'ERROR') {
    entry.example = {
      span_id: span.id,
      status: span.status,
      input_preview: (span.input_payload ?? '').slice(0, 120),
      output_preview: (span.output_payload ?? '').slice(0, 120),
    };
  }
  toolsByName.set(span.name, entry);
}

function spanErrorRecord(span) {
  return {
    span_id: span.id,
    name: span.name,
    ts: span.start_time_ms,
    first_line_of_output: (span.output_payload ?? '').split('\n')[0]?.slice(0, 160) ?? '',
  };
}

export function buildRunOutline(detail, annotations) {
  const typeCounts = {};
  const toolsByName = new Map();
  const errors = [];
  for (const span of detail.spans) {
    typeCounts[span.span_type] = (typeCounts[span.span_type] ?? 0) + 1;
    if (span.span_type === 'TOOL_CALL') recordToolCall(toolsByName, span);
    if (span.status === 'ERROR') errors.push(spanErrorRecord(span));
  }
  return {
    run: detail.run,
    summary: {
      span_type_counts: typeCounts,
      tool_calls: { total: toolsByName.size, by_name: [...toolsByName.values()] },
    },
    errors: errors.slice(0, 50),
    annotations,
  };
}

function clampPositiveInt(raw, fallback, max) {
  const value = Number(raw ?? fallback);
  if (!Number.isFinite(value) || value < 0) return fallback;
  return Math.min(Math.floor(value), max);
}

function hasUnsafeRegexConstruct(pattern) {
  // Reject nested quantifiers, backreferences, and quantified alternations that risk ReDoS.
  return /\\[1-9]/.test(pattern)
    || /\([^)]*[+*?]\)[+*?{]/.test(pattern)
    || /\([^)]*\|[^)]*\)[+*?{]/.test(pattern)
    || /[+*]\s*[+*?]/.test(pattern);
}

function buildSearchConfig(query) {
  const pattern = String(query.get('pattern') ?? '');
  if (!pattern) return { empty: true };
  const useRegex = query.get('regex') === 'true';
  const maxPattern = useRegex ? MAX_REGEX_PATTERN_CHARS : MAX_SEARCH_PATTERN_CHARS;
  if (pattern.length > maxPattern) return { error: 'search pattern too long' };
  const caseSensitive = query.get('case_sensitive') === 'true';
  const maxMatches = Math.max(1, clampPositiveInt(query.get('max_matches'), 50, 200));
  const contextChars = clampPositiveInt(query.get('context_chars'), 80, 300);
  if (!useRegex) {
    return {
      pattern,
      needle: caseSensitive ? pattern : pattern.toLowerCase(),
      caseSensitive,
      maxMatches,
      contextChars,
      isRegex: false,
    };
  }
  if (hasUnsafeRegexConstruct(pattern)) return { error: 'unsafe regex' };
  try {
    const flags = caseSensitive ? 'g' : 'gi';
    new RegExp(pattern, flags);
    return { pattern, flags, caseSensitive, maxMatches, contextChars, isRegex: true };
  } catch {
    return { error: 'invalid regex' };
  }
}

function execRegexBounded(pattern, flags, text, startIndex, timeoutMs) {
  return vm.runInNewContext(
    '(() => { const re = new RegExp(pattern, flags); re.lastIndex = startIndex; const m = re.exec(text); return m ? [m.index, m[0].length] : null; })()',
    { pattern, flags, text, startIndex },
    { timeout: Math.max(1, Math.ceil(timeoutMs)) },
  );
}

function searchMatch(span, scope, text, start, length, contextChars) {
  const before = text.slice(Math.max(0, start - contextChars), start);
  const hit = text.slice(start, start + length);
  const after = text.slice(start + length, start + length + contextChars);
  return {
    span_id: span.id,
    span_name: span.name,
    scope,
    match_range: [start, start + length],
    snippet: `…${before}<<MATCH>>${hit}<<END>>${after}…`,
    payload_total_chars: text.length,
  };
}

function collectRegexMatches(span, scope, text, config, state) {
  let cursor = 0;
  let found = 0;
  while (found < MAX_PER_SPAN_MATCHES && state.matches.length < config.maxMatches) {
    const remaining = state.deadline - performance.now();
    if (remaining <= 0) {
      state.timedOut = true;
      return;
    }
    let hit;
    try {
      hit = execRegexBounded(config.pattern, config.flags, text, cursor, remaining);
    } catch {
      state.timedOut = true;
      return;
    }
    if (!hit) return;
    const [index, length] = hit;
    state.matches.push(searchMatch(span, scope, text, index, length, config.contextChars));
    found += 1;
    cursor = length === 0 ? index + 1 : index + length;
    if (cursor > text.length) return;
  }
}

function collectLiteralMatches(span, scope, text, config, state) {
  const haystack = config.caseSensitive ? text : text.toLowerCase();
  const step = Math.max(config.pattern.length, 1);
  let offset = haystack.indexOf(config.needle);
  let found = 0;
  while (offset !== -1 && found < MAX_PER_SPAN_MATCHES && state.matches.length < config.maxMatches) {
    state.matches.push(searchMatch(span, scope, text, offset, config.pattern.length, config.contextChars));
    found += 1;
    offset = haystack.indexOf(config.needle, offset + step);
  }
}

function scanSpan(span, config, state) {
  for (const [scope, accessor] of SEARCH_SCOPES) {
    const text = accessor(span);
    if (!text) continue;
    if (config.isRegex) collectRegexMatches(span, scope, text, config, state);
    else collectLiteralMatches(span, scope, text, config, state);
    if (state.timedOut || state.matches.length >= config.maxMatches) return true;
  }
  return false;
}

export function searchRun(detail, query) {
  const config = buildSearchConfig(query);
  if (config.empty) return { matches: [], truncated: false };
  if (config.error) return { matches: [], truncated: false, error: config.error };
  const state = { matches: [], deadline: performance.now() + MAX_SEARCH_BUDGET_MS, timedOut: false };
  for (const span of detail.spans) {
    if (scanSpan(span, config, state)) {
      return state.timedOut
        ? { matches: state.matches, truncated: true, error: 'search timed out' }
        : { matches: state.matches, truncated: true };
    }
  }
  return { matches: state.matches, truncated: false };
}

export function sliceSpanPayload(span, query) {
  const target = query.get('target') === 'output' ? 'output' : 'input';
  const raw = target === 'output' ? span.output_payload : span.input_payload;
  const text = raw ?? '';
  const maxChars = clampPositiveInt(query.get('max_chars'), 8000, 32000);
  const start = clampPositiveInt(query.get('offset'), 0, text.length);
  const end = Math.min(start + maxChars, text.length);
  const truncated = end < text.length;
  return {
    span_id: span.id,
    target,
    format: 'text',
    value: text.slice(start, end),
    total_chars: text.length,
    returned_range: [start, end],
    truncated,
    next_offset: truncated ? end : undefined,
  };
}
