import { expect, test, type Page, type Route } from '@playwright/test';
import { clickUntilVisible, gotoMatrixOptionsOrSkip } from './fixtures/matrix-options-nav';
import {
  counts, lessThanPosition, naPosition, wirePayload, wirePosition,
} from '../src/lib/matrix-map/__tests__/coverage-fixtures';

// N1 coverage: fixture-mode smoke for the Matrix Map Coverage view. Every Supabase RPC the panel
// uses is answered by a browser-side stub (page.route); any RPC not listed is fulfilled with a clear
// stub error (and recorded in Stub.unknownRpcs) so no unexpected RPC reaches a real database. Auth
// and other non-RPC traffic use the configured e2e Supabase, as in the other fixture specs.
// Authenticated-only (chromium-auth); the unauthenticated
// projects bounce to /login and skip. The file name ends in "matrix-options.spec.ts" so the
// existing chromium-auth testMatch picks it up without a config change.

const SAMPLE_ID = 'sample-a';
const MEASURED = 'Measured';
const NA_STATUS = 'Not analyzed (source NA)';
const LT_STATUS = 'Printed less-than (detection-limit meaning not established)';

interface Stub { coverageAbsent: boolean; coverageCalls: Array<Record<string, unknown>>; unknownRpcs: string[] }

// One synthetic measurement for the selected sample, so the statistics panel is non-empty (n = 1).
const MEASUREMENT_ROW = {
  sample_id: SAMPLE_ID, sample_station_id: 'STA-A', sample_event_id: 'event-a', event_date: '2026-01-03',
  measurement_id: 'm-1', medium: 'sediment', substance_id: '11111111-1111-4111-8111-111111111111',
  substance_key: 'synthetic', substance_display_name: 'Synthetic Substance', value: 5, unit: 'mg/kg',
  detection_limit: null, qualifier: null, censored: false, coordinate_quality_tier: 'high',
  classification: 'unknown', source_dra_id: 'dra-plain', source_dra_title: 'Plain DRA',
};

function reply(route: Route, status: number, body: unknown) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
}

async function stubRpcs(page: Page, stub: Stub) {
  await page.route('**/rest/v1/rpc/*', async (route) => {
    const fn = new URL(route.request().url()).pathname.split('/').pop();
    const args = (route.request().postDataJSON() ?? {}) as Record<string, unknown>;
    switch (fn) {
      case 'fetch_unlocated_samples':
        return reply(route, 200, {
          unlocated_samples: [{ id: SAMPLE_ID, station_id: 'STA-A', display_name: 'Synthetic Station A', classification: 'unknown' }],
          total_unlocated: 1, returned_count: 1, truncated: false,
        });
      case 'fetch_release_controlled_dras':
        return reply(route, 200, []);
      case 'fetch_measurements_with_release_state':
        return reply(route, 200, { rows: [MEASUREMENT_ROW], release_controlled_dras: [] });
      case 'fetch_measurements_for_samples':
        return reply(route, 200, [MEASUREMENT_ROW]);
      case 'fetch_coverage_with_release_state_v2': {
        stub.coverageCalls.push(args);
        if (stub.coverageAbsent) {
          return reply(route, 404, { code: 'PGRST202', message: 'Could not find the function matrix_map.fetch_coverage_with_release_state_v2 in the schema cache' });
        }
        const kinds = (args.p_kinds as string[] | undefined) ?? [];
        const all = [wirePosition(), naPosition(), lessThanPosition()];
        const positions = kinds.length === 0 ? all : all.filter((p) => kinds.includes(p.position_kind as string));
        return reply(route, 200, wirePayload({
          positions,
          filtered_total: positions.length,
          counts_by_kind: {
            filtered: counts(
              positions.filter((p) => p.position_kind === 'MEASURED').length,
              positions.filter((p) => p.position_kind === 'NOT_ANALYZED').length,
              positions.filter((p) => p.position_kind === 'PRINTED_LESS_THAN').length,
            ),
            unfiltered: counts(1, 1, 1),
          },
        }));
      }
      default:
        stub.unknownRpcs.push(String(fn));
        return reply(route, 500, { code: 'STUB', message: 'unstubbed RPC in fixture-mode e2e: ' + String(fn) });
    }
  });
}

async function openMapAndSelect(page: Page, testInfo: { project: { name: string } }) {
  test.skip(testInfo.project.name !== 'chromium-auth', 'Coverage smoke needs the authenticated project');
  await gotoMatrixOptionsOrSkip(page);
  await clickUntilVisible(page, 'Database', 'matrix-options-interactive-map-embed');
  await page.getByRole('checkbox', { name: 'Synthetic Station A' }).check({ timeout: 30_000 });
}

test.describe('N1 coverage view (fixture mode)', () => {
  test('RPC absent: no Coverage switch, panel as before', async ({ page }, testInfo) => {
    const stub: Stub = { coverageAbsent: true, coverageCalls: [], unknownRpcs: [] };
    await stubRpcs(page, stub);
    await openMapAndSelect(page, testInfo);
    await expect.poll(() => stub.coverageCalls.length, { timeout: 30_000 }).toBeGreaterThan(0);
    await expect(page.getByTestId('matrix-map-view-switch')).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Coverage' })).toHaveCount(0);
  });

  test('RPC present: switch, three status strings, NA text without a number, filters, stats unaffected', async ({ page }, testInfo) => {
    const stub: Stub = { coverageAbsent: false, coverageCalls: [], unknownRpcs: [] };
    await stubRpcs(page, stub);
    await openMapAndSelect(page, testInfo);
    const statsPanel = page.getByTestId('matrix-map-left-panel-selection-stats');
    // Capture only a settled statistics panel (not the transient 'Computing selection statistics...' state).
    await expect(statsPanel).not.toContainText('Computing selection statistics', { timeout: 30_000 });
    await expect(statsPanel.getByTestId('matrix-map-stats-descriptive')).toBeVisible({ timeout: 30_000 });
    await expect(statsPanel.getByText('Sample size (n)')).toBeVisible();
    const statsBefore = await statsPanel.innerText();
    expect(statsBefore).toMatch(/Sample size \(n\)\s*1\b/);

    await page.getByRole('button', { name: 'Coverage' }).click({ timeout: 30_000 });
    const view = page.getByTestId('matrix-map-coverage-view');
    await expect(view).toBeVisible();
    // Status strings are asserted in table cells (the Status filter chips carry similar text).
    await expect(view.getByRole('cell', { name: MEASURED, exact: true }).first()).toBeVisible();
    await expect(view.getByRole('cell', { name: NA_STATUS, exact: true }).first()).toBeVisible();
    await expect(view.getByRole('cell', { name: LT_STATUS, exact: true }).first()).toBeVisible();

    // NA shows its printed text and never a number.
    const naRow = view.getByRole('row').filter({ hasText: NA_STATUS });
    await expect(naRow.getByRole('cell', { name: 'NA', exact: true })).toBeVisible();
    await expect(naRow).not.toContainText(/\bstored\b|\d\.\d/);

    // Filters change the rows.
    await expect(view.getByTestId('matrix-map-coverage-filters-toggle')).toHaveAttribute('aria-expanded', 'false');
    await view.getByTestId('matrix-map-coverage-filters-toggle').click();
    await view.getByRole('button', { name: 'Not analyzed', exact: true }).click();
    await expect(view.getByText(NA_STATUS)).toBeVisible();
    await expect(view.getByText(LT_STATUS)).toHaveCount(0);
    await expect.poll(() => stub.coverageCalls.at(-1)?.p_kinds).toEqual(['NOT_ANALYZED']);
    await view.getByRole('button', { name: 'All', exact: true }).click();
    await expect(view.getByText(LT_STATUS)).toBeVisible();

    // The statistics panel never changed.
    await expect(statsPanel).not.toContainText('Computing selection statistics', { timeout: 30_000 });
    await expect(statsPanel.getByTestId('matrix-map-stats-descriptive')).toBeVisible();
    expect(await statsPanel.innerText()).toBe(statsBefore);
    expect(stub.unknownRpcs).toEqual([]);
  });
});
