import { expect, test, type Page, type Route } from '@playwright/test';
import { clickUntilVisible, gotoMatrixOptionsOrSkip } from './fixtures/matrix-options-nav';

// DB clarity: fixture-mode browser check of the Measurement Workbench source summary. Every
// browser-side Supabase RPC the panel uses is answered by a stub (page.route); any other browser RPC
// gets a stub error and is recorded. Auth, the server-side samples read and the admin-role read use
// the configured e2e environment as in the other fixture specs; "admin" and "member" here simulate
// the release data each role would receive, not the sessions themselves. Synthetic data only.
// Authenticated-only (chromium-auth); the file name ends in "matrix-options.spec.ts" so the existing
// chromium-auth testMatch picks it up without a config change.

const SAMPLE_ID = 'sample-clarity';
const HELD_DRA = 'dra-clarity-held';
const OPEN_DRA = 'dra-clarity-open';
const CAVEAT = 'Synthetic caveat for the browser fixture.';

interface Stub { role: 'admin' | 'member'; unknownRpcs: string[] }

function row(i: number, dra: string, title: string) {
  return {
    sample_id: SAMPLE_ID, sample_station_id: 'STA-CL', sample_event_id: 'event-cl', event_date: '2026-01-03',
    measurement_id: `cl-${dra}-${i}`, medium: 'sediment', substance_id: '11111111-1111-4111-8111-111111111111',
    substance_key: 'synthetic', substance_display_name: 'Synthetic Substance', value: i + 1, unit: 'mg/kg',
    detection_limit: null, qualifier: null, censored: false, coordinate_quality_tier: 'medium',
    classification: 'unknown', source_dra_id: dra, source_dra_title: title, source_dra_citation: 'Synthetic citation',
  };
}

// Admin sees a held S3 source (150 rows, two pages) plus an ordinary one; the member sees only the
// ordinary source (the held source is not visible to members).
function rowsFor(role: Stub['role']) {
  const open = Array.from({ length: 5 }, (_, i) => row(i, OPEN_DRA, 'Shared Synthetic Title'));
  if (role === 'member') return open;
  return [...Array.from({ length: 150 }, (_, i) => row(i, HELD_DRA, 'Shared Synthetic Title')), ...open];
}

function dras(role: Stub['role']) {
  return role === 'member' ? [] : [{ dra_id: HELD_DRA, statistics_mode: 'S3', release_caveat: CAVEAT, on_hold: true }];
}

function reply(route: Route, status: number, body: unknown) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
}

async function stubRpcs(page: Page, stub: Stub) {
  await page.route('**/rest/v1/rpc/*', async (route) => {
    const fn = new URL(route.request().url()).pathname.split('/').pop();
    switch (fn) {
      case 'fetch_unlocated_samples':
        return reply(route, 200, {
          unlocated_samples: [{ id: SAMPLE_ID, station_id: 'STA-CL', display_name: 'Synthetic Clarity Station', classification: 'unknown' }],
          total_unlocated: 1, returned_count: 1, truncated: false,
        });
      case 'fetch_release_controlled_dras':
        return reply(route, 200, dras(stub.role));
      case 'fetch_measurements_with_release_state':
        return reply(route, 200, { rows: rowsFor(stub.role), release_controlled_dras: dras(stub.role) });
      case 'fetch_measurements_for_samples':
        return reply(route, 200, rowsFor(stub.role));
      case 'fetch_coverage_with_release_state_v2':
        return reply(route, 404, { code: 'PGRST202', message: 'Could not find the function matrix_map.fetch_coverage_with_release_state_v2 in the schema cache' });
      default:
        stub.unknownRpcs.push(String(fn));
        return reply(route, 500, { code: 'STUB', message: 'unstubbed RPC in fixture-mode e2e: ' + String(fn) });
    }
  });
}

async function openAndSelect(page: Page, testInfo: { project: { name: string } }) {
  test.skip(testInfo.project.name !== 'chromium-auth', 'Workbench fixture check needs the authenticated project');
  await gotoMatrixOptionsOrSkip(page);
  await clickUntilVisible(page, 'Database', 'matrix-options-interactive-map-embed');
  await page.getByRole('checkbox', { name: 'Synthetic Clarity Station' }).check({ timeout: 30_000 });
}

test.describe('DB clarity source summary (fixture mode)', () => {
  test('admin: once-per-source disclosure, row cues, keyboard caveat, pages and eligibility', async ({ page }, testInfo) => {
    // Narrow supported layout (review width).
    await page.setViewportSize({ width: 1280, height: 900 });
    const stub: Stub = { role: 'admin', unknownRpcs: [] };
    await stubRpcs(page, stub);
    await openAndSelect(page, testInfo);

    const summary = page.getByTestId('matrix-map-measurement-source-summary');
    await expect(summary).toBeVisible({ timeout: 30_000 });
    await expect(summary).toContainText('For the 155 filtered measurement rows across all pages.');
    await expect(summary.getByTestId('matrix-map-source-entry')).toHaveCount(2);
    const held = summary.getByTestId('matrix-map-source-entry').nth(0);
    await expect(held).toContainText('Held');
    await expect(held).toContainText('Excluded from statistics');
    await expect(summary.getByTestId('matrix-map-source-entry').nth(1)).toContainText('No release control recorded');
    // The caveat text is not repeated on rows.
    const table = page.getByTestId('matrix-map-measurement-table-scroll');
    await expect(table).not.toContainText(CAVEAT);
    await expect(table.getByTestId('matrix-map-release-controlled-marker').first()).toBeVisible();
    await expect(table.getByRole('row').nth(1)).toContainText('Held; Excluded from statistics');
    await expect(table.getByRole('columnheader', { name: 'Medium' })).toHaveCount(0);

    // Keyboard: focus a row's Caveat control and press Enter -> details open, focus on its summary.
    const caveatButton = table.getByRole('button', { name: 'Show full caveat for source 1' }).first();
    await caveatButton.focus();
    await page.keyboard.press('Enter');
    const details = held.getByTestId('matrix-map-source-details');
    await expect(details).toHaveAttribute('open', '');
    await expect(held.getByText('Full caveat and attribution')).toBeFocused();
    await expect(held.getByTestId('matrix-map-source-caveat')).toHaveText(CAVEAT);
    // One more keyboard action on the summary closes it again.
    await page.keyboard.press('Enter');
    await expect(details).not.toHaveAttribute('open', '');

    // Page change: summary scope and badges unchanged.
    const workbench = table.locator('xpath=..');
    await workbench.getByRole('button', { name: 'Next', exact: true }).click();
    await expect(workbench.getByText('Page 2 of 2')).toBeVisible();
    await expect(summary).toContainText('For the 155 filtered measurement rows across all pages.');
    await expect(table.getByText('Source 2: Shared Synthetic Title')).toHaveCount(5);

    // Statistics: classification and eligibility shown together.
    const left = page.getByTestId('matrix-map-left-panel-selection-stats');
    await expect(left.getByTestId('matrix-map-left-panel-unclassified-note')).toContainText('Classification does not decide statistical eligibility.');
    await expect(left.getByTestId('matrix-map-stats-s3-exclusion')).toContainText('Displayed rows: 155. Eligible rows: 5. Excluded rows: 150.', { timeout: 30_000 });
    expect(stub.unknownRpcs).toEqual([]);
  });

  test('member: the held source is not shown anywhere', async ({ page }, testInfo) => {
    const stub: Stub = { role: 'member', unknownRpcs: [] };
    await stubRpcs(page, stub);
    await openAndSelect(page, testInfo);
    const summary = page.getByTestId('matrix-map-measurement-source-summary');
    await expect(summary).toBeVisible({ timeout: 30_000 });
    await expect(summary.getByTestId('matrix-map-source-entry')).toHaveCount(1);
    // No release-controlled source in scope: attribution only, no release vocabulary.
    await expect(summary).toContainText('Shared Synthetic Title');
    expect(await summary.innerText()).not.toMatch(/release|held|excluded from statistics|caveat/i);
    const workbenchText = await page.getByTestId('matrix-map-measurement-table-scroll').innerText();
    expect(workbenchText).not.toMatch(/Held|Excluded from statistics|Release-controlled/);
    await expect(page.getByText(CAVEAT)).toHaveCount(0);
    await expect(page.getByTestId('matrix-map-stats-s3-exclusion')).toHaveCount(0);
    expect(stub.unknownRpcs).toEqual([]);
  });
});
