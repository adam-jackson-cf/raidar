// Journey: Trace. A harness debugger cycles to an error span, searches the trial's payloads,
// and leaves an annotation that persists in the instance's data directory until deleted.
// Run: node scripts/surface/lever.mjs --data-dir <empty dir> --evidence-dir <dir> \
//        --journey review-surface/journeys/trace-and-annotate.journey.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';
import { surface } from '../../scripts/surface/lever.mjs';

// Deterministic ids from the synthetic review fixture.
const FAILING_RUN = 'synthetic-bugfix-gpt-5.5-low-04';
const NOTE = 'journey: ledger write fails before verification';

async function readStoredNotes(storedPath) {
  try {
    const raw = await fs.readFile(storedPath, 'utf8');
    return JSON.parse(raw).map((item) => `${item.span_id}|${item.kind}|${item.note}`);
  } catch (error) {
    if (error && typeof error === 'object' && 'code' in error && error.code === 'ENOENT') {
      return [];
    }
    throw error;
  }
}

export async function runTraceAndAnnotateJourney(lever = surface()) {
  const stored = path.join(lever.dataDir, 'surface', 'data', 'user-annotations.json');

  const outcome = await lever.withPage(async (page, { errors }) => {
    await page.goto(`/runs/${FAILING_RUN}`);
    await page.locator('[role="tree"]').waitFor();
    await page.locator('button[title="Cycle through error spans"]').click();
    await page.waitForURL(/span=/);
    const errorSpan = new URL(page.url()).searchParams.get('span');

    await page.getByPlaceholder(/Search this trial/).fill('ledger');
    await page.getByRole('button', { name: 'Search', exact: true }).click();
    const matches = page.getByText(/\d+ match/);
    await matches.waitFor();
    const matchText = (await matches.textContent()).trim();
    await page.locator('button:has(span:has-text("ledger"))').last().click();
    await page.waitForURL((url) => url.searchParams.get('span') !== errorSpan);
    const evidenceSpan = new URL(page.url()).searchParams.get('span');

    const form = page.locator('div', { has: page.getByPlaceholder('What did you notice?') }).last();
    await form.getByRole('button', { name: 'issue' }).click();
    await page.getByPlaceholder('What did you notice?').fill(NOTE);
    await page.getByRole('button', { name: /Annotate span/ }).click();
    await page.getByText(NOTE).first().waitFor();
    assert.deepEqual(await readStoredNotes(stored), [`${evidenceSpan}|issue|${NOTE}`]);

    await page.reload();
    await page.getByText(NOTE).first().waitFor();
    await page.locator('button[title="Delete annotation"]').last().click();
    await page.getByText(NOTE).first().waitFor({ state: 'detached' });
    assert.deepEqual(await readStoredNotes(stored), []);
    assert.deepEqual(errors, []);
    return { error_span: errorSpan, search: matchText, annotated_span: evidenceSpan, annotation_persisted_and_deleted: true };
  });
  lever.record(outcome);
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  test('a debugger traces a failing trial to its evidence and annotates it', () =>
    runTraceAndAnnotateJourney());
}
