// Quality element API: serves the Python-emitted Quality
// projection and persists reviewer Jev calibration labels locally. Mounted by
// server.mjs under /api/quality/*; zero runtime dependencies.
import path from 'node:path';
import { randomUUID } from 'node:crypto';
import { createUserStateStore, readJson, readRunJson } from './read-json.mjs';

export const JEV_LABELS = ['correct', 'false_positive', 'false_negative', 'uncertain'];
// Label provenance: a person on this surface is a `human` reviewer (source
// `user`); a `model` reviewer must name its model id in `reviewer_model`.
export const JEV_REVIEWERS = ['human', 'model'];
const SAFE_ID = /^[A-Za-z0-9._-]+$/;

function parseReviewer(body) {
  const reviewer = body.reviewer == null || body.reviewer === 'user' ? 'human' : body.reviewer;
  const reviewerModel = body.reviewer_model ? String(body.reviewer_model).slice(0, 200) : null;
  if (!JEV_REVIEWERS.includes(reviewer) || (reviewer === 'model') !== Boolean(reviewerModel)) {
    return {
      error: `reviewer (${JEV_REVIEWERS.join('|')}) needs reviewer_model exactly when it is model`,
    };
  }
  return { reviewer, reviewerModel };
}

function validateLabelRequest(body) {
  if (!body?.run_id || !body?.request_id || !body?.policy || !JEV_LABELS.includes(body.label)) {
    return { error: `run_id, request_id, policy and label (${JEV_LABELS.join('|')}) required` };
  }
  const reviewerInfo = parseReviewer(body);
  if (reviewerInfo.error) return reviewerInfo;
  return {
    runId: String(body.run_id),
    requestId: String(body.request_id),
    policy: String(body.policy),
    label: body.label,
    note: body.note ? String(body.note).slice(0, 4000) : null,
    ...reviewerInfo,
  };
}

function buildLabelRecord(parsed) {
  return {
    id: `jevlabel-${randomUUID()}`,
    run_id: parsed.runId,
    request_id: parsed.requestId,
    policy: parsed.policy,
    label: parsed.label,
    note: parsed.note,
    source: parsed.reviewer === 'human' ? 'user' : 'model',
    reviewer: parsed.reviewer,
    reviewer_model: parsed.reviewerModel,
    category: 'jev_label',
    created_at: Date.now(),
  };
}

export function createQualityApi({ dataRoot, sendJson, readBody }) {
  const qualityRoot = path.join(dataRoot, 'quality');
  const labelStore = createUserStateStore(path.join(dataRoot, 'jev-labels.json'));

  const loadDetail = (runId) =>
    SAFE_ID.test(runId) ? readRunJson(path.join(qualityRoot, 'runs', `${runId}.json`)) : null;

  async function createLabel(req, res) {
    const parsed = validateLabelRequest(await readBody(req));
    if (parsed.error) return sendJson(res, 400, { error: parsed.error });
    const detail = loadDetail(parsed.runId);
    const decision = detail?.jev_decisions?.find(
      (item) => item.request_id === parsed.requestId && item.policy === parsed.policy,
    );
    if (!decision) return sendJson(res, 404, { error: 'no such Jev decision on this run' });
    if (decision.label) return sendJson(res, 409, { error: 'decision already carries an imported label' });
    const label = buildLabelRecord(parsed);
    // One label per decision (jev-lab semantics): a new label replaces the pending one.
    await labelStore.update((current) => {
      const others = current.filter(
        (item) => !(item.request_id === label.request_id && item.policy === label.policy),
      );
      return { next: [...others, label], result: label };
    });
    return sendJson(res, 200, label);
  }

  function handleQualityRuns(req, res, runId) {
    if (req.method !== 'GET') return false;
    if (!runId) {
      sendJson(res, 200, readJson(path.join(qualityRoot, 'runs.json')));
      return true;
    }
    const detail = loadDetail(runId);
    if (!detail) sendJson(res, 404, { error: 'quality run not found' });
    else sendJson(res, 200, detail);
    return true;
  }

  async function handleQualityLabels(req, res, url, labelId) {
    if (!labelId && req.method === 'GET') {
      const runId = url.searchParams.get('run_id');
      const labels = labelStore.read();
      sendJson(res, 200, runId ? labels.filter((item) => item.run_id === runId) : labels);
      return true;
    }
    if (!labelId && req.method === 'POST') {
      await createLabel(req, res);
      return true;
    }
    if (labelId && req.method === 'DELETE') {
      const id = decodeURIComponent(labelId);
      await labelStore.update((current) => ({
        next: current.filter((item) => item.id !== id),
        result: { ok: true },
      }));
      sendJson(res, 200, { ok: true });
      return true;
    }
    return false;
  }

  return async function handleQualityApi(req, res, url) {
    const parts = url.pathname.split('/').filter(Boolean); // ['api', 'quality', ...]
    const resource = parts[2];
    if (resource === 'runs' && handleQualityRuns(req, res, parts[3])) return;
    if (resource === 'experiments' && req.method === 'GET') {
      return sendJson(res, 200, readJson(path.join(qualityRoot, 'experiments.json')));
    }
    if (resource === 'labels' && await handleQualityLabels(req, res, url, parts[3])) return;
    return sendJson(res, 404, { error: 'unknown quality endpoint' });
  };
}
