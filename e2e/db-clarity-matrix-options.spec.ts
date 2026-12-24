import { expect, test, type Locator, type Page, type Route } from '@playwright/test';
import { clickUntilVisible, gotoMatrixOptionsOrSkip } from './fixtures/matrix-options-nav';

// Database reviewer table: fixture-mode browser checks of the Measurement Workbench (Measurements
// and Coverage). Every browser-side Supabase RPC the panel uses is answered by a stub (page.route);
// any other browser RPC gets a stub error and is recorded. Auth, the server-side samples read and the
// admin-role read use the configured e2e environment as in the other fixture specs; "admin" and
// "member" here simulate the release data each role would receive, not the sessions themselves.
// Synthetic data only. Authenticated-only (chromium-auth); the file name ends in
// "matrix-options.spec.ts" so the existing chromium-auth testMatch picks it up without a config change.
//
// Visibility checks use real layout geometry: the details heading must lie inside the viewport AND
// inside the workbench body, and be the element actually hit at its centre (not covered or clipped).

const SAMPLE_ID = 'sample-clarity';
const HELD_DRA = 'dra-clarity-held';
const OPEN_DRA = 'dra-clarity-open';
const LONG_CITATION = `Synthetic citation: ${'Synthetic Author A, Synthetic Author B and Synthetic Author C, a long synthetic report citation for wrapping checks, '.repeat(4)}Synthetic Publisher.`;
const LONG_TITLE = `Other Synthetic Title 2 ${'with a long readable synthetic report name for wrapping and truncation checks '.repeat(3)}end`;
const CAVEAT = `Synthetic caveat for the browser fixture. ${'A long synthetic qualification that must wrap inside the details area. '.repeat(12)}End.`;

interface Stub { role: 'admin' | 'member'; unknownRpcs: string[]; coverage: boolean }

function row(i: number, dra: string, title: string) {
  return {
    sample_id: SAMPLE_ID, sample_station_id: 'STA-CL', sample_event_id: 'event-cl', event_date: '2026-01-03',
    measurement_id: `cl-${dra}-${i}`, medium: 'sediment', substance_id: '11111111-1111-4111-8111-111111111111',
    substance_key: 'synthetic', substance_display_name: 'Synthetic Substance', value: i + 1, unit: 'mg/kg',
    detection_limit: null, qualifier: null, censored: false, coordinate_quality_tier: null,
    classification: 'unknown', source_dra_id: dra, source_dra_title: title, source_dra_citation: LONG_CITATION,
  };
}

// Admin sees four ordinary sources (5 rows each; the first shares the held source's title) and then
// a held S3 source (150 rows), so rows span two pages. The member sees only the first ordinary source.
const OTHER_DRAS = ['dra-clarity-o2', 'dra-clarity-o3', 'dra-clarity-o4'];
function rowsFor(role: Stub['role']) {
  const open = Array.from({ length: 5 }, (_, i) => row(i, OPEN_DRA, 'Shared Synthetic Title'));
  if (role === 'member') return open;
  const others = OTHER_DRAS.flatMap((dra, n) => Array.from({ length: 5 }, (_, i) => row(i, dra, n === 0 ? LONG_TITLE : `Other Synthetic Title ${n + 2}`)));
  const held = Array.from({ length: 150 }, (_, i) => row(i, HELD_DRA, 'Shared Synthetic Title'));
  // Two synthetic non-detect rows in the held source (formatting is exercised by synthetic data only).
  held[0] = { ...held[0], censored: true, qualifier: '<', detection_limit: 0.05, value: 0.05 } as never;
  held[1] = { ...held[1], censored: true, qualifier: '<', detection_limit: null, value: 0.05 } as never;
  return [...open, ...others, ...held];
}

function dras(role: Stub['role']) {
  return role === 'member' ? [] : [{ dra_id: HELD_DRA, statistics_mode: 'S3', release_caveat: CAVEAT, on_hold: true }];
}

// Synthetic coverage (admin): 130 recorded positions of the held source, 100 per page.
const TABLE_ID = 'a'.repeat(64) + ':p1:t' + '0'.repeat(16);
function coveragePosition(i: number) {
  const lessThan = i % 3 === 0;
  return {
    sample_id: SAMPLE_ID, sample_display_name: 'Synthetic Clarity Station', sample_station_id: 'STA-CL',
    sample_event_id: 'event-cl', event_date: '2026-01-03', date_precision: 'exact',
    position_kind: lessThan ? 'PRINTED_LESS_THAN' : 'NOT_ANALYZED',
    source_occurrence_id: `${'b'.repeat(64)}:OCC-${i}`, source_table_id: TABLE_ID,
    source_table_label: 'Synthetic table 1', source_analyte_id: `s8:col:${i + 1}`,
    printed_analyte: `Synthetic Analyte ${i + 1}`, substance_key: null, substance_display_name: null,
    printed_text: lessThan ? '<0.050' : 'NA', printed_threshold: lessThan ? '0.050' : null,
    printed_unit: lessThan ? 'mg/kg' : null, stored_measurement_value: null, stored_measurement_unit: null,
    stored_measurement_qualifier: null, stored_measurement_censored: null, source_page: 7,
    source_row_index: 2, source_physical_column_index: i + 1, original_line_sha256: 'c'.repeat(64),
    coordinate_state: 'unlocated', source_dra_id: HELD_DRA, source_dra_title: 'Shared Synthetic Title',
  };
}
const COVERAGE_TOTAL = 130;
function coveragePayload(offset: number, limit: number) {
  const all = Array.from({ length: COVERAGE_TOTAL }, (_, i) => coveragePosition(i));
  const lt = all.filter((p) => p.position_kind === 'PRINTED_LESS_THAN').length;
  const counts = { measured: 0, not_analyzed: COVERAGE_TOTAL - lt, printed_less_than: lt, printed_uninterpreted: 0 };
  return {
    positions: all.slice(offset, offset + limit), filtered_total: COVERAGE_TOTAL,
    counts_by_kind: { filtered: counts, unfiltered: counts },
    counts_by_dra: [{ source_dra_id: HELD_DRA, ...counts }], column_facets: [],
    samples_with_positions: [SAMPLE_ID], release_controlled_dras: dras('admin'),
  };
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
      case 'fetch_coverage_with_release_state_v2': {
        if (!stub.coverage) {
          return reply(route, 404, { code: 'PGRST202', message: 'Could not find the function matrix_map.fetch_coverage_with_release_state_v2 in the schema cache' });
        }
        const args = (route.request().postDataJSON() ?? {}) as { p_offset?: number; p_limit?: number };
        return reply(route, 200, coveragePayload(args.p_offset ?? 0, args.p_limit ?? 100));
      }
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

/** The workbench body: the scroll-free container the details region is docked in. */
function workbenchBody(page: Page): Locator {
  return page.getByTestId('matrix-map-right-panel-wrapper').locator('div.relative.flex-1').first();
}

/**
 * The details heading is really visible: inside the viewport and the workbench body, with the
 * first meaningful content (heading and record title) the element hit at its centre.
 */
async function expectDetailsStartVisible(page: Page, scope: 'measurements' | 'coverage') {
  const heading = page.locator(`#matrix-map-${scope}-record-detail-heading`);
  const title = page.getByTestId(`matrix-map-${scope}-record-title`);
  await expect(heading).toBeVisible();
  await expect(heading).toBeInViewport({ ratio: 1 });
  await expect(title).toBeInViewport({ ratio: 1 });
  const body = await workbenchBody(page).boundingBox();
  expect(body).not.toBeNull();
  for (const target of [heading, title]) {
    const box = (await target.boundingBox())!;
    expect(box.y).toBeGreaterThanOrEqual(body!.y - 1);
    expect(box.y + box.height).toBeLessThanOrEqual(body!.y + body!.height + 1);
    const hit = await target.evaluate((el) => {
      const r = el.getBoundingClientRect();
      const top = document.elementFromPoint(r.left + Math.min(r.width / 2, 40), r.top + r.height / 2);
      return top !== null && (top === el || el.contains(top));
    });
    expect(hit).toBe(true);
  }
}

async function mapPaneTransform(page: Page): Promise<string> {
  return page.locator('.leaflet-map-pane').first().evaluate((el) => (el as HTMLElement).style.transform).catch(() => '');
}

test.describe('Database reviewer table (fixture mode)', () => {
  test('admin: columns, notes, once-per-source restrictions, keyboard details, pages and eligibility', async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    const stub: Stub = { role: 'admin', unknownRpcs: [], coverage: false };
    await stubRpcs(page, stub);
    await openAndSelect(page, testInfo);

    const summary = page.getByTestId('matrix-map-measurement-source-summary');
    await expect(summary).toBeVisible({ timeout: 30_000 });
    await expect(summary.getByRole('heading', { name: 'What to know about these results' })).toBeVisible();
    await expect(summary).toContainText('For the 170 filtered measurement rows across all pages.');
    await expect(summary.getByTestId('matrix-map-source-entry')).toHaveCount(5);
    const held = summary.getByTestId('matrix-map-source-entry').nth(4);
    // Each badge individually (never the concatenated parent text).
    const heldBadges = await held.getByTestId('matrix-map-source-badge').allTextContents();
    expect(heldBadges.map((t) => t.trim())).toEqual(['Release-controlled', 'On hold', 'Excluded from statistics', 'Caveat applies']);
    const openBadges = await summary.getByTestId('matrix-map-source-entry').nth(0).getByTestId('matrix-map-source-badge').allTextContents();
    expect(openBadges.map((t) => t.trim())).toEqual(['No release control recorded']);
    await expect(held).toContainText('same title as Source 1; a different source');

    const table = page.getByTestId('matrix-map-measurement-table-scroll');
    const headers = (await table.getByRole('columnheader').allTextContents()).map((h) => h.trim());
    expect(headers).toEqual(['Sample', 'Date', 'Substance', 'Result', 'Unit', 'Coordinates', 'Source', 'Details']);
    await expect(table).not.toContainText('Synthetic caveat');
    // Confirmed unlocated sample for this snapshot: "No location", never coordinates or "Manual".
    await expect(table.getByTestId('matrix-map-row-location').first()).toHaveAttribute('data-location-state', 'unlocated');
    await expect(table.getByTestId('matrix-map-row-location').first()).toContainText('No location');
    // Mixed sources: only affected rows carry the cue.
    const firstHeldRow = table.getByTestId('matrix-map-measurement-row').nth(20);
    await expect(firstHeldRow.getByTestId('matrix-map-row-release-cue')).toHaveText('On hold; Excluded from statistics');
    await expect(table.getByTestId('matrix-map-measurement-row').nth(0).getByTestId('matrix-map-row-release-cue')).toHaveCount(0);
    // Synthetic non-detects: formatted only when consistent.
    await expect(firstHeldRow.getByTestId('matrix-map-row-result')).toHaveText('<0.05');
    await expect(table.getByTestId('matrix-map-measurement-row').nth(21).getByTestId('matrix-map-row-result')).toHaveText('Limit unavailable');

    // Keyboard: Enter on the row's Details button opens the details region and moves focus to it.
    const pane0 = await mapPaneTransform(page);
    const button = firstHeldRow.getByTestId('matrix-map-row-details');
    await button.focus();
    await page.keyboard.press('Enter');
    await expect(button).toHaveAttribute('aria-expanded', 'true');
    const controls = await button.getAttribute('aria-controls');
    expect(controls).toBe('matrix-map-measurements-record-detail');
    await expect(page.locator('#matrix-map-measurements-record-detail-heading')).toBeFocused();
    await expectDetailsStartVisible(page, 'measurements');
    const region = page.getByTestId('matrix-map-measurements-record-detail');
    await expect(region.getByTestId('matrix-map-record-caveat-text')).toHaveText(CAVEAT);
    await expect(region.getByTestId('matrix-map-record-detection-limit')).toHaveText('0.05');
    await expect(region).toContainText(LONG_CITATION);
    // Tab never leaves the open details for a control painted under them.
    for (let i = 0; i < 6; i += 1) {
      await page.keyboard.press('Tab');
      expect(await region.evaluate((el) => el.contains(document.activeElement))).toBe(true);
    }
    // The long readable title wraps in the summary entry, inside the summary box.
    const longEntry = summary.getByTestId('matrix-map-source-entry').nth(1);
    await expect(longEntry.getByTestId('matrix-map-source-name')).toHaveText(LONG_TITLE);
    const nameOverflow = await longEntry.getByTestId('matrix-map-source-name').evaluate((el) => el.scrollWidth - el.clientWidth);
    expect(nameOverflow).toBeLessThanOrEqual(1);
    // Smoke check only: the fixture sample is unlocated (the e2e samples read is server-side), so this
    // cannot see a pan. The explicit-pan contract is proven in unit tests (panRequestSeq stays 0 on
    // reading and becomes 1 only on Show on map).
    expect(await mapPaneTransform(page)).toBe(pane0);
    // Escape closes and returns focus to the row's button; Space reopens.
    await page.keyboard.press('Escape');
    await expect(region).toBeHidden();
    await expect(button).toBeFocused();
    await page.keyboard.press('Space');
    await expect(button).toHaveAttribute('aria-expanded', 'true');
    await page.keyboard.press('Escape');

    // Source details open with one keyboard action on its summary.
    const details = held.getByTestId('matrix-map-source-details');
    await held.getByText('Source details').focus();
    await page.keyboard.press('Enter');
    await expect(details).toHaveAttribute('open', '');
    await expect(held.getByTestId('matrix-map-source-caveat')).toHaveText(CAVEAT);

    // Page change: summary scope and badges unchanged; no stale details.
    await firstHeldRow.getByTestId('matrix-map-row-details').click();
    await expect(region).toBeVisible();
    // While details are open the table and pager are inert; close them before paging.
    await expect(page.getByTestId('matrix-map-measurement-table-block')).toHaveAttribute('inert', '');
    // The browser really blocks focus there: the pager cannot take focus while details are open.
    const nextButton = table.locator('xpath=..').getByRole('button', { name: 'Next', exact: true, includeHidden: true });
    await nextButton.evaluate((el) => (el as HTMLElement).focus({ preventScroll: true }));
    expect(await nextButton.evaluate((el) => document.activeElement === el)).toBe(false);
    await page.keyboard.press('Escape');
    await expect(page.getByTestId('matrix-map-measurement-table-block')).not.toHaveAttribute('inert', '');
    const workbench = table.locator('xpath=..');
    await workbench.getByRole('button', { name: 'Next', exact: true }).click();
    await expect(workbench.getByText('Page 2 of 2')).toBeVisible();
    await expect(region).toBeHidden();
    await expect(summary).toContainText('For the 170 filtered measurement rows across all pages.');
    await expect(table.getByText('Source 5: Shared Synthetic Title')).toHaveCount(70);

    // Statistics: classification and eligibility shown together.
    const left = page.getByTestId('matrix-map-left-panel-selection-stats');
    await expect(left.getByTestId('matrix-map-left-panel-unclassified-note')).toContainText('Classification does not decide statistical eligibility.');
    await expect(left.getByTestId('matrix-map-stats-s3-exclusion')).toContainText('Displayed rows: 170. Eligible rows: 20. Excluded rows: 150.', { timeout: 30_000 });
    expect(stub.unknownRpcs).toEqual([]);
  });

  test('Measurements 1280x720, filters expanded: details of a row near the page edge start visible', async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 1280, height: 720 });
    const stub: Stub = { role: 'admin', unknownRpcs: [], coverage: false };
    await stubRpcs(page, stub);
    await openAndSelect(page, testInfo);
    const table = page.getByTestId('matrix-map-measurement-table-scroll');
    await expect(table).toBeVisible({ timeout: 30_000 });
    await page.getByRole('button', { name: /Map & Data Filters/ }).click();
    // The last row of page 1 (row 100): Playwright scrolls the table to reach it, as a reader would.
    const last = table.getByTestId('matrix-map-measurement-row').nth(99);
    await last.getByTestId('matrix-map-row-details').click();
    await expectDetailsStartVisible(page, 'measurements');
    await expect(page.getByTestId('matrix-map-measurements-record-detail').getByTestId('matrix-map-record-caveat-text')).toHaveText(CAVEAT);
    // After closing, a row click (not the button) on another row opens that exact record.
    await page.keyboard.press('Escape');
    await table.getByTestId('matrix-map-measurement-row').nth(98).getByText('STA-CL').click();
    await expect(page.getByTestId('matrix-map-measurements-record-title')).toContainText('Synthetic Substance at STA-CL');
    await expectDetailsStartVisible(page, 'measurements');
    // Focused workbench layout: the same check after focusing the workbench.
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: 'Focus measurement workbench' }).click();
    await expect(page.getByRole('button', { name: 'Collapse measurement workbench focus' })).toBeVisible();
    await table.getByTestId('matrix-map-measurement-row').nth(99).getByTestId('matrix-map-row-details').click();
    await expectDetailsStartVisible(page, 'measurements');
    expect(stub.unknownRpcs).toEqual([]);
  });

  test('Coverage 1600x1000: details of a record near the page edge start visible; printed text unchanged', async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 1600, height: 1000 });
    const stub: Stub = { role: 'admin', unknownRpcs: [], coverage: true };
    await stubRpcs(page, stub);
    await openAndSelect(page, testInfo);
    await page.getByRole('button', { name: 'Coverage' }).click({ timeout: 30_000 });
    const view = page.getByTestId('matrix-map-coverage-view');
    await expect(view).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('matrix-map-coverage-source-summary-notes')).toContainText(
      'All recorded positions in this selection: On hold; Excluded from statistics.',
    );
    const rows = view.getByTestId('matrix-map-coverage-row');
    await expect(rows).toHaveCount(100);
    const last = rows.nth(99);
    await last.getByTestId('matrix-map-coverage-row-details').click();
    await expectDetailsStartVisible(page, 'coverage');
    const region = page.getByTestId('matrix-map-coverage-record-detail');
    // Its height cap comes from the real body height (the display: contents slot is skipped), not the
    // 160px floor.
    const cap = await region.evaluate((el) => parseFloat((el as HTMLElement).style.maxHeight));
    expect(cap).toBeGreaterThan(160);
    await expect(region.getByTestId('matrix-map-coverage-record-printed')).toHaveText('<0.050');
    await expect(region.getByTestId('matrix-map-coverage-record-caveat-text')).toHaveText(CAVEAT);
    await expect(region.getByTestId('matrix-map-coverage-record-location')).toContainText('No location');
    // Short windows too: the Coverage details anchor stays at the visible top even when the
    // workbench body has been scrolled far (content more than twice the visible body height).
    for (const height of [720, 560]) {
      await page.keyboard.press('Escape');
      await page.setViewportSize({ width: 1280, height });
      await last.getByTestId('matrix-map-coverage-row-details').click();
      if (height === 560) {
        const scroll = await workbenchBody(page).evaluate((el) => ({ top: el.scrollTop, sh: el.scrollHeight, ch: el.clientHeight }));
        expect(scroll.top).toBeGreaterThan(0);
        expect(scroll.sh).toBeGreaterThan(2 * scroll.ch);
      }
      await expectDetailsStartVisible(page, 'coverage');
    }
    await page.keyboard.press('Escape');
    await page.setViewportSize({ width: 1600, height: 1000 });
    // Closed before paging (the pager is inert while details are open); the next page has no details.
    await last.getByTestId('matrix-map-coverage-row-details').click();
    await expect(page.getByTestId('matrix-map-coverage-table-block')).toHaveAttribute('inert', '');
    await page.keyboard.press('Escape');
    await view.getByRole('button', { name: 'Next' }).click();
    await expect(view.getByTestId('matrix-map-coverage-page')).toContainText('Page 2 of 2');
    await expect(region).toBeHidden();
    expect(stub.unknownRpcs).toEqual([]);
  });

  test.describe('touch and narrow panel', () => {
    test.use({ hasTouch: true });
    test('a tap on a row opens its details in a narrow workbench; content wraps inside the panel', async ({ page }, testInfo) => {
      await page.setViewportSize({ width: 1280, height: 720 });
      const stub: Stub = { role: 'admin', unknownRpcs: [], coverage: false };
      await stubRpcs(page, stub);
      await openAndSelect(page, testInfo);
      const table = page.getByTestId('matrix-map-measurement-table-scroll');
      await expect(table).toBeVisible({ timeout: 30_000 });
      // Narrow the workbench to its minimum with the keyboard resize handle.
      const wrapper = page.getByTestId('matrix-map-right-panel-wrapper');
      const widthBefore = (await wrapper.boundingBox())!.width;
      const handle = page.getByRole('separator', { name: 'Resize measurement workbench' });
      await handle.focus();
      for (let i = 0; i < 40; i += 1) await page.keyboard.press('ArrowRight');
      // Wait for the width transition to settle (two equal reads), then check it really narrowed.
      let widthAfter = -1;
      await expect.poll(async () => {
        const w = (await wrapper.boundingBox())!.width;
        const settled = w === widthAfter;
        widthAfter = w;
        return settled;
      }, { intervals: [150, 150, 300, 300, 500] }).toBe(true);
      expect(widthAfter).toBeLessThan(widthBefore - 50);
      expect(widthAfter).toBeLessThanOrEqual(400);
      await table.getByTestId('matrix-map-measurement-row').nth(20).getByText('Synthetic Substance').tap();
      await expectDetailsStartVisible(page, 'measurements');
      const regionBox = (await page.getByTestId('matrix-map-measurements-record-detail').boundingBox())!;
      const bodyBox = (await workbenchBody(page).boundingBox())!;
      expect(regionBox.width).toBeLessThanOrEqual(bodyBox.width + 1);
      // Inside the narrowed panel horizontally.
      const panelBox = (await wrapper.boundingBox())!;
      expect(regionBox.x).toBeGreaterThanOrEqual(panelBox.x - 1);
      expect(regionBox.x + regionBox.width).toBeLessThanOrEqual(panelBox.x + panelBox.width + 1);
      const caveat = page.getByTestId('matrix-map-measurements-record-detail').getByTestId('matrix-map-record-caveat-text');
      const overflow = await caveat.evaluate((el) => el.scrollWidth - el.clientWidth);
      expect(overflow).toBeLessThanOrEqual(1);
      // Close is the touch user's way out: a tap closes the details and the table is usable again.
      await page.getByRole('button', { name: 'Close record details' }).tap();
      await expect(page.getByTestId('matrix-map-measurements-record-detail')).toBeHidden();
      await expect(page.getByTestId('matrix-map-measurement-table-block')).not.toHaveAttribute('inert', '');
      expect(stub.unknownRpcs).toEqual([]);
    });
  });

  test('member: the held source is not shown anywhere', async ({ page }, testInfo) => {
    const stub: Stub = { role: 'member', unknownRpcs: [], coverage: false };
    await stubRpcs(page, stub);
    await openAndSelect(page, testInfo);
    const summary = page.getByTestId('matrix-map-measurement-source-summary');
    await expect(summary).toBeVisible({ timeout: 30_000 });
    await expect(summary.getByTestId('matrix-map-source-entry')).toHaveCount(1);
    // No release-controlled source in scope: attribution only, no release vocabulary.
    await expect(summary).toContainText('Shared Synthetic Title');
    expect(await summary.innerText()).not.toMatch(/release|on hold|excluded from statistics|caveat/i);
    const workbenchText = await page.getByTestId('matrix-map-measurement-table-scroll').innerText();
    expect(workbenchText).not.toMatch(/On hold|Excluded from statistics|Release-controlled/);
    await expect(page.getByText('Synthetic caveat for the browser fixture.')).toHaveCount(0);
    await expect(page.getByTestId('matrix-map-stats-s3-exclusion')).toHaveCount(0);
    expect(stub.unknownRpcs).toEqual([]);
  });
});
