import { test, expect, type Page } from '@playwright/test';

// Deterministic ids from the synthetic Quality fixture (make review-surface-quality-data).
const INELIGIBLE_RUN = 'synthetic-quality.synthetic-run-1.b02-p0-baseline';
const LABELLED_RUN = 'synthetic-quality.synthetic-run-1.b00-p0-baseline';
// The fixture's guided arm runs behind a verification gate (verification-effort@1); baseline does not.
const GATED_RUN = 'synthetic-quality.synthetic-run-1.b00-p0-guided';

// The suite's Quality data also covers the experiment fixture's runs (run detail's Quality
// panel), so the labelled Quality experiment is opened by its deep link.
async function openQuality(page: Page) {
  await page.goto('/quality?experiment=synthetic-quality');
  await expect(page.getByRole('article').first()).toBeVisible();
}

async function removeLabels(page: Page, runId: string) {
  const labels = await (await page.request.get(`/api/quality/labels?run_id=${runId}`)).json();
  for (const label of labels) await page.request.delete(`/api/quality/labels/${encodeURIComponent(label.id)}`);
}

test.describe('quality navigation', () => {
  test('the /quality route opens the experiment view under its lock, labelled synthetic', async ({ page }) => {
    await page.goto('/quality');
    await expect(page.getByRole('article').first()).toBeVisible();
    await expect(page.getByText('Synthetic', { exact: true })).toBeVisible();
    const selector = page.getByRole('combobox', { name: 'Experiment' });
    await expect(selector).toContainText(/synthetic-quality · lock [0-9a-f]{12}/);
    const option = selector.locator('option', { hasText: 'synthetic-quality' });
    await selector.selectOption((await option.getAttribute('value'))!);
    await expect(page).toHaveURL(/experiment=synthetic-quality&lock=[0-9a-f]{12}/);
    await expect(page.getByRole('heading', { name: 'synthetic/ledger@0' })).toBeVisible();
  });

  test('the experiment view names its pre-registered primary outcome', async ({ page }) => {
    await openQuality(page);
    // The default primary is the solvable-set solve rate, always reported beside its raw
    // SCB counterpart (RAW_COUNTERPART in raidar.scoring.catalog.outcomes).
    const primary = page.getByRole('status', { name: 'Primary outcome' });
    await expect(primary).toContainText('Primary outcome: solve_rate_solvable');
    await expect(primary).toContainText('default for continue progression');
    await expect(primary).toContainText('raw solve_rate reported beside it');
  });

  test('an errata-applied primary names the raw outcome reported beside it', async ({ page }) => {
    await page.route('**/api/quality/experiments', async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      for (const item of body.experiments) {
        item.primary_outcome = 'solve_rate_errata';
        item.primary_source = 'lock (analysis.primary_outcome)';
        item.primary_raw = 'solve_rate';
      }
      await route.fulfill({ response, json: body });
    });
    await openQuality(page);
    const primary = page.getByRole('status', { name: 'Primary outcome' });
    await expect(primary).toContainText('Primary outcome: solve_rate_errata');
    await expect(primary).toContainText('lock (analysis.primary_outcome)');
    await expect(primary).toContainText('raw solve_rate reported beside it');
  });

  test('a trial link opens its run detail and back returns', async ({ page }) => {
    await openQuality(page);
    await page.getByRole('table', { name: 'Quality trials' }).getByRole('link', { name: 'b02-p0-baseline' }).click();
    await expect(page).toHaveURL(new RegExp(`/quality/runs/${INELIGIBLE_RUN.replace(/\./g, '\\.')}$`));
    await expect(page.getByRole('table', { name: 'Checkpoint quality strip' })).toBeVisible();
    // Back returns to the run's own experiment and problem (the header nav has its own Quality link).
    await page.getByRole('main', { name: 'Trial quality' }).getByRole('link', { name: 'Quality', exact: true }).click();
    await expect(page).toHaveURL(/\/quality\?experiment=synthetic-quality&lock=[0-9a-f]{12}&problem=synthetic%2Fledger%400$/);
    await expect(page.getByRole('heading', { name: 'synthetic/ledger@0' })).toBeVisible();
  });

  test('missing experiment and lock links require an explicit choice of available data', async ({ page }) => {
    for (const target of ['experiment=no-such-experiment', 'experiment=synthetic-quality&lock=no-such-lock']) {
      await page.goto(`/quality?${target}`);
      await expect(page.getByRole('alert')).toBeVisible();
      await expect(page.getByRole('article')).toHaveCount(0);
      await expect(page.getByRole('status', { name: 'Primary outcome' })).toHaveCount(0);
      const selector = page.getByRole('combobox', { name: 'Experiment' });
      await expect(selector).toHaveValue('');
      const option = selector.locator('option', { hasText: 'synthetic-quality · lock' });
      await selector.selectOption((await option.getAttribute('value'))!);
      await expect(page.getByRole('alert')).toHaveCount(0);
      await expect(page.getByRole('heading', { name: 'synthetic/ledger@0' })).toBeVisible();
    }
  });
});

test.describe('quality experiment view', () => {
  test('component curves: one small multiple per component, both arms in the legend', async ({ page }) => {
    await openQuality(page);
    await expect(page.getByRole('region', { name: 'Component curves' }).getByRole('figure')).toHaveCount(8);
    const legend = page.getByRole('list', { name: 'Arms' });
    await expect(legend).toContainText('baseline');
    await expect(legend).toContainText('guided');
  });

  test('paired Δ gives a verdict per component and accounts for left-out blocks', async ({ page }) => {
    await openQuality(page);
    const table = page.getByRole('table', { name: 'Paired delta' });
    const dataRows = table.getByRole('row').filter({ has: page.getByRole('rowheader') });
    await expect(dataRows).toHaveCount(8);
    // Six blocks less the invalid one leave five pairs, and five pairs cannot reach p < 0.05
    // under the exact sign-flip test; the components that also lose the ineligible block
    // fall under the lock's five-pair minimum (test_quality_projection pins both verdicts).
    const row = (name: string) => dataRows.filter({ has: page.getByRole('rowheader', { name }) });
    await expect(row('E Erosion')).toContainText('Inconclusive');
    await expect(row('E Erosion')).toContainText('5 / −1');
    await expect(row('S Score')).toContainText('Insufficient');
    await expect(row('S Score')).toContainText('4 / −2');
    await expect(page.getByRole('list', { name: 'Quality exclusions' })).toContainText('invalid trial (infra-excluded)');
  });

  test('a significant paired Δ shows its direction as the verdict', async ({ page }) => {
    // The fixture's five pairs cannot reach significance, so the projection's verdict is set here.
    await page.route('**/api/quality/experiments', async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      for (const experiment of body.experiments) {
        for (const problem of experiment.problems) {
          for (const item of problem.paired) {
            if (item.component === 'E') item.verdict = 'improved';
            if (item.component === 'G') item.verdict = 'worse';
          }
        }
      }
      await route.fulfill({ response, json: body });
    });
    await openQuality(page);
    const table = page.getByRole('table', { name: 'Paired delta' });
    const row = (name: string) => table.getByRole('row').filter({ has: page.getByRole('rowheader', { name }) });
    await expect(row('E Erosion')).toContainText('Improved');
    await expect(row('G Regression')).toContainText('Worse');
  });

  test('SCB distributions, head-to-head scatter and sensitivity render with their sources', async ({ page }) => {
    await openQuality(page);
    const distributions = page.getByRole('region', { name: 'Distributions' });
    await expect(distributions.getByRole('figure')).toHaveCount(3);
    await expect(distributions).toContainText('Lint density');
    await expect(distributions).toContainText('CC-mass concentration');
    await expect(distributions).toContainText('Function LOC');
    const scatters = page.getByRole('region', { name: 'Head-to-head by checkpoint' }).getByRole('figure');
    await expect(scatters).toHaveCount(2);
    await expect(scatters.first()).toContainText('Lint errors per checkpoint');
    await expect(scatters.nth(1)).toContainText('Functions with CC > 10');
    await expect(scatters.first().getByText(/\d+ plotted · \d+ excluded/)).toHaveText(/\d+ plotted · \d+ excluded/);
    await expect(page.getByRole('list', { name: 'Weight ablation' }).getByRole('listitem')).toHaveCount(5);
    await expect(page.getByRole('table', { name: 'Component correlation' })).toContainText(/-?\d\.\d\d/);
  });
});

test.describe('quality run detail', () => {
  test('strip shows every checkpoint plus the headline row, with eligibility reasons', async ({ page }) => {
    await page.goto(`/quality/runs/${INELIGIBLE_RUN}`);
    const strip = page.getByRole('table', { name: 'Checkpoint quality strip' });
    await expect(strip.getByRole('row', { name: /^cp \d+/ })).toHaveCount(5);
    const problemRow = strip.getByRole('row', { name: /^Problem\b/ });
    await expect(problemRow).toContainText('scb-canonical@1');
    const badge = problemRow.getByRole('status', { name: 'ineligible' }).first();
    await expect(badge).toHaveAttribute('title', /no value for checkpoint_3/);
    await expect(page.getByRole('list', { name: 'Policy eligibility reasons' })).toContainText('component_ineligible H');
    await expect(
      strip
        .getByRole('row', { name: /^cp 1\b/ })
        .getByRole('button', { name: /not applicable — .*no transition into the first checkpoint/i })
        .first(),
    ).toHaveAttribute('title', /no transition into the first checkpoint/);
  });

  test('a cell drill-down lists file:line evidence for that checkpoint', async ({ page }) => {
    await page.goto(`/quality/runs/${INELIGIBLE_RUN}`);
    await page.getByRole('button', { name: /Erosion: .*Show evidence/ }).nth(3).click();
    const drilldown = page.getByRole('region', { name: /evidence$/ });
    await expect(drilldown).toContainText('checkpoint_4');
    await expect(drilldown.getByRole('list', { name: 'Evidence items' }).getByRole('listitem').first()).toContainText(
      /ledger\/\w+\.py:\d+-\d+/,
    );
    await drilldown.getByRole('button', { name: 'Close evidence' }).click();
    await expect(page.getByRole('region', { name: /evidence$/ })).toHaveCount(0);
  });

  test('a column header drill-down spans all checkpoints', async ({ page }) => {
    await page.goto(`/quality/runs/${INELIGIBLE_RUN}`);
    await page.getByRole('button', { name: 'Rework evidence, all checkpoints' }).click();
    const drilldown = page.getByRole('region', { name: /evidence$/ });
    await expect(drilldown).toContainText('all checkpoints');
    await expect(drilldown.getByRole('list', { name: 'Evidence items' }).getByRole('listitem').first()).toContainText('->');
  });

  test('empty evidence preserves measurement status and only claims clean for completely measured clean values', async ({ page }) => {
    const statuses = ['unavailable', 'insufficient_evidence', 'not_applicable', 'ok', 'ok'];
    await page.route(`**/api/quality/runs/${INELIGIBLE_RUN}`, async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      body.evidence = body.evidence.filter((item: { component: string }) => item.component !== 'G');
      for (const [index, row] of body.rows.entries()) {
        const status = statuses[index];
        row.cells.G = { status, value: status === 'ok' ? (index === 3 ? 1 : 0.5) : null, reason: `measurement ${index + 1}` };
      }
      await route.fulfill({ response, json: body });
    });
    const cleanClaim = 'No changed symbol was executed by a failing regression test.';
    for (let index = 0; index < statuses.length; index += 1) {
      await page.goto(`/quality/runs/${INELIGIBLE_RUN}?component=G&checkpoint=checkpoint_${index + 1}`);
      const drilldown = page.getByRole('region', { name: /evidence$/ });
      await expect(drilldown).toBeVisible();
      if (index < 3) {
        await expect(drilldown.getByRole('status', { name: 'Measurement status' })).toContainText(`measurement ${index + 1}`);
        await expect(drilldown.getByRole('status', { name: 'Measurement status' })).toContainText(statuses[index].replace(/_/g, ' '));
        await expect(drilldown).not.toContainText(cleanClaim);
      } else if (index === 3) {
        await expect(drilldown).toContainText(cleanClaim);
        await expect(drilldown.getByRole('status', { name: 'Measurement status' })).toHaveCount(0);
      } else {
        await expect(drilldown).not.toContainText(cleanClaim);
        await expect(drilldown).toContainText('No located findings were retained');
      }
    }
    await page.getByRole('button', { name: 'Regression evidence, all checkpoints' }).click();
    const mixed = page.getByRole('region', { name: /evidence$/ });
    await expect(mixed).not.toContainText(cleanClaim);
    for (let index = 0; index < 3; index += 1) {
      await expect(mixed.getByRole('status', { name: 'Measurement status' })).toContainText(`measurement ${index + 1}`);
    }
  });

  test('an unknown run says so and offers the way back', async ({ page }) => {
    await page.goto('/quality/runs/no-such-run');
    await expect(page.getByText('No quality data for no-such-run.')).toBeVisible();
  });
});

test.describe('parked jev decisions', () => {
  test.afterEach(async ({ page }) => removeLabels(page, LABELLED_RUN));

  test('decisions are collapsed, read-only history with no labelling controls', async ({ page }) => {
    await page.goto(`/quality/runs/${LABELLED_RUN}`);
    const history = page.getByRole('region', { name: 'Jev history' });
    await expect(history).toBeVisible();
    await expect(history).toContainText('parked, read-only history; not part of any score');
    const decision = history.getByRole('list', { name: 'Jev decisions (history)' }).getByRole('listitem').first();
    await expect(decision).toBeHidden();
    await history.locator('summary').click();
    await expect(decision).toBeVisible();
    await expect(decision).toContainText('code-quality.rubric-smells');
    await expect(history.getByRole('button')).toHaveCount(0);
    await expect(page.getByRole('list', { name: 'Jev decisions (labelling)' })).toHaveCount(0);
  });

  test('the label API refuses unknown decisions and labels outside the vocabulary', async ({ page }) => {
    const bad = await page.request.post('/api/quality/labels', {
      data: { run_id: LABELLED_RUN, request_id: 'jevp_missing', policy: 'code-quality.rubric-smells', label: 'correct' },
    });
    expect(bad.status()).toBe(404);
    const vocabulary = await page.request.post('/api/quality/labels', {
      data: { run_id: LABELLED_RUN, request_id: 'x', policy: 'code-quality.rubric-smells', label: 'ok' },
    });
    expect(vocabulary.status()).toBe(400);
    const unnamedModel = await page.request.post('/api/quality/labels', {
      data: { run_id: LABELLED_RUN, request_id: 'x', policy: 'code-quality.rubric-smells', label: 'correct', reviewer: 'model' },
    });
    expect(unnamedModel.status()).toBe(400);
  });
});

test.describe('quality run detail: verification effort', () => {
  test('a gated run shows its verification effort per checkpoint and each step expands to its rounds', async ({ page }) => {
    await page.goto(`/quality/runs/${GATED_RUN}`);
    const panel = page.getByRole('region', { name: 'Verification effort' });
    await expect(panel).toBeVisible();
    await expect(panel).toContainText('verification-effort@1');
    const totals = panel.getByRole('group', { name: 'Verification effort totals' });
    await expect(totals).toContainText('First-pass clean');
    await expect(totals).toContainText('Unresolved');
    await expect(totals).toContainText('Failed blocking checks');
    const steps = panel
      .getByRole('table', { name: 'Verification effort per checkpoint' })
      .getByRole('row', { name: /gate rounds/ });
    await expect(steps).toHaveCount(5);
    await expect(panel.getByRole('columnheader', { name: /Failed blocking checks/ })).toBeVisible();
    const unresolved = steps.nth(3);
    await expect(unresolved.getByRole('cell').nth(1)).toHaveText('unresolved');
    await unresolved.getByRole('button', { name: 'checkpoint_4 gate rounds' }).click();
    const rounds = panel.getByRole('list', { name: 'Gate rounds' }).getByRole('listitem');
    await expect(rounds).toHaveCount(4);
    await expect(rounds.first()).toHaveAttribute('data-verdict', 'refused');
    await expect(rounds.first()).toContainText(/failed: python\./);
  });

  test('an ungated run has no gate panel, not a row of zeros', async ({ page }) => {
    await page.goto(`/quality/runs/${LABELLED_RUN}`);
    await expect(page.getByRole('table', { name: 'Checkpoint quality strip' })).toBeVisible();
    await expect(page.getByRole('region', { name: 'Verification effort' })).toHaveCount(0);
  });
});
