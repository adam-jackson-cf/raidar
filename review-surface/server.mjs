// Review-surface server: serves the built SPA plus a Workshop-shaped read API
// over the projected review data, and persists user annotations locally.
// Zero runtime dependencies (node:http only).
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { randomUUID } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { createQualityApi } from './quality-api.mjs';
import { createUserStateStore, DataFileError, readJson, readRunJson } from './read-json.mjs';
import { buildRunOutline, searchRun, sliceSpanPayload } from './run-search.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const dataRoot = process.env.REVIEW_SURFACE_DATA_ROOT || path.join(here, 'data');
const distRoot = path.join(here, 'dist');
const annotationStore = createUserStateStore(path.join(dataRoot, 'user-annotations.json'));
const port = Number(process.env.REVIEW_SURFACE_PORT || 5950);
const handleQualityApi = createQualityApi({ dataRoot, sendJson, readBody });
const allowedHosts = new Set([`localhost:${port}`, `127.0.0.1:${port}`]);
const mutationMethods = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);
const MAX_BODY_BYTES = 1_048_576;

function requestError(req) {
  const host = req.headers.host?.toLowerCase();
  if (!allowedHosts.has(host)) return { status: 403, error: 'untrusted host' };
  if (!mutationMethods.has(req.method)) return null;
  if ((req.headers.origin !== undefined && req.headers.origin !== `http://${host}`)
      || req.headers['sec-fetch-site'] === 'cross-site') {
    return { status: 403, error: 'cross-origin mutations are forbidden' };
  }
  if (['POST', 'PUT', 'PATCH'].includes(req.method)
      && req.headers['content-type']?.split(';', 1)[0].trim().toLowerCase() !== 'application/json') {
    return { status: 415, error: 'application/json required' };
  }
  return null;
}

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
};

function loadRunIndex() {
  return readJson(path.join(dataRoot, 'runs.json'));
}

function loadRunDetail(runId) {
  if (!/^[A-Za-z0-9._-]+$/.test(runId)) return null;
  return readRunJson(path.join(dataRoot, 'runs', `${runId}.json`));
}

function annotationsForRun(runId, detail = undefined) {
  const resolved = detail === undefined ? loadRunDetail(runId) : detail;
  const generated = resolved?.annotations ?? [];
  const user = annotationStore.read().filter((item) => item.run_id === runId);
  return [...generated, ...user];
}

function sendJson(res, status, value) {
  const body = JSON.stringify(value);
  res.writeHead(status, { 'content-type': 'application/json; charset=utf-8' });
  res.end(body);
}

function findSpan(spanId) {
  const splitAt = spanId.lastIndexOf(':s');
  if (splitAt === -1) return null;
  const detail = loadRunDetail(spanId.slice(0, splitAt));
  return detail?.spans.find((span) => span.id === spanId) ?? null;
}

async function readBody(req) {
  const declared = Number(req.headers['content-length']);
  if (Number.isFinite(declared) && declared > MAX_BODY_BYTES) {
    throw new DataFileError(413, 'request body too large');
  }
  const chunks = [];
  let totalBytes = 0;
  for await (const chunk of req) {
    totalBytes += chunk.length;
    if (totalBytes > MAX_BODY_BYTES) {
      throw new DataFileError(413, 'request body too large');
    }
    chunks.push(chunk);
  }
  try {
    return JSON.parse(Buffer.concat(chunks).toString('utf8'));
  } catch {
    return null;
  }
}

function handleRunsGet(res, url, parts) {
  if (parts.length === 2) return sendJson(res, 200, loadRunIndex().runs), true;
  if (parts[2] === 'detail' && parts[3]) {
    const detail = loadRunDetail(parts[3]);
    if (!detail) return sendJson(res, 404, { error: 'run not found' }), true;
    return sendJson(res, 200, { ...detail, annotations: annotationsForRun(parts[3], detail) }), true;
  }
  if (parts[3] === 'outline' || parts[3] === 'search') {
    const detail = loadRunDetail(parts[2]);
    if (!detail) return sendJson(res, 404, { error: 'run not found' }), true;
    const payload = parts[3] === 'outline'
      ? buildRunOutline(detail, annotationsForRun(detail.run.id, detail))
      : searchRun(detail, url.searchParams);
    return sendJson(res, 200, payload), true;
  }
  return false;
}

async function createAnnotation(req, res) {
  const body = await readBody(req);
  if (!body?.run_id || !['issue', 'good', 'note'].includes(body.kind)) {
    return sendJson(res, 400, { error: 'run_id and valid kind required' });
  }
  const annotation = {
    id: `user-${randomUUID()}`,
    run_id: String(body.run_id),
    span_id: body.span_id ? String(body.span_id) : null,
    kind: body.kind,
    note: body.note ? String(body.note).slice(0, 4000) : null,
    source: 'user',
    created_at: Date.now(),
    category: 'annotation',
    evidence: [],
  };
  await annotationStore.update((current) => ({
    next: [...current, annotation],
    result: annotation,
  }));
  return sendJson(res, 200, annotation);
}

async function handleAnnotations(req, res, url, parts) {
  if (!parts[2] && req.method === 'GET') {
    const runId = url.searchParams.get('run_id');
    if (!runId) return sendJson(res, 400, { error: 'run_id required' }), true;
    return sendJson(res, 200, annotationsForRun(runId)), true;
  }
  if (!parts[2] && req.method === 'POST') {
    await createAnnotation(req, res);
    return true;
  }
  if (parts[2] && req.method === 'DELETE') {
    const id = decodeURIComponent(parts[2]);
    if (!id.startsWith('user-')) {
      return sendJson(res, 400, { error: 'only user annotations can be deleted' }), true;
    }
    await annotationStore.update((current) => ({
      next: current.filter((item) => item.id !== id),
      result: { ok: true },
    }));
    return sendJson(res, 200, { ok: true }), true;
  }
  return false;
}

function handleSpansGet(res, url, parts) {
  if (!parts[2] || parts[3] !== 'payload') return false;
  const span = findSpan(decodeURIComponent(parts[2]));
  if (!span) return sendJson(res, 404, { error: 'span not found' }), true;
  return sendJson(res, 200, sliceSpanPayload(span, url.searchParams)), true;
}

const API_ROUTES = {
  quality: (req, res, url) => handleQualityApi(req, res, url).then(() => true),
  experiments: (req, res, _url, parts) => {
    if (req.method !== 'GET' || parts.length !== 2) return false;
    sendJson(res, 200, readJson(path.join(dataRoot, 'experiments.json')));
    return true;
  },
  runs: (req, res, url, parts) => (req.method === 'GET' ? handleRunsGet(res, url, parts) : false),
  spans: (req, res, url, parts) => (req.method === 'GET' ? handleSpansGet(res, url, parts) : false),
  annotations: (req, res, url, parts) => handleAnnotations(req, res, url, parts),
};

async function handleApi(req, res, url) {
  const parts = url.pathname.split('/').filter(Boolean); // ['api', ...]
  const handler = API_ROUTES[parts[1]];
  if (handler && await handler(req, res, url, parts)) return;
  return sendJson(res, 404, { error: 'unknown endpoint' });
}

function serveStatic(res, url) {
  const requested = url.pathname === '/' ? '/index.html' : url.pathname;
  const resolved = path.normalize(path.join(distRoot, requested));
  if (resolved !== distRoot && !resolved.startsWith(distRoot + path.sep)) {
    res.writeHead(403);
    return res.end('forbidden');
  }
  const target = fs.existsSync(resolved) && fs.statSync(resolved).isFile()
    ? resolved
    : path.join(distRoot, 'index.html'); // SPA fallback
  if (!fs.existsSync(target)) {
    res.writeHead(503, { 'content-type': 'text/plain' });
    return res.end('review-surface app not built; run: cd review-surface && npm install && npm run build');
  }
  res.writeHead(200, {
    'content-type': MIME[path.extname(target)] ?? 'application/octet-stream',
    'cache-control': 'no-cache, no-store, must-revalidate',
    pragma: 'no-cache',
    expires: '0',
  });
  res.end(fs.readFileSync(target));
}

const server = http.createServer(async (req, res) => {
  try {
    let url;
    try {
      url = new URL(req.url ?? '/', `http://localhost:${port}`);
    } catch {
      return sendJson(res, 400, { error: 'invalid request URL' });
    }
    const error = requestError(req);
    if (error) return sendJson(res, error.status, { error: error.error });
    if (url.pathname.startsWith('/api/')) {
      await handleApi(req, res, url);
      return;
    }
    serveStatic(res, url);
  } catch (error) {
    const status = error instanceof DataFileError ? error.status : 500;
    sendJson(res, status, { error: error instanceof Error ? error.message : String(error) });
  }
});

server.listen(port, '127.0.0.1', () => {
  console.log(`Raidar review surface on http://localhost:${port}`);
});
