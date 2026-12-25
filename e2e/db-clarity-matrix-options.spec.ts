import { expect, test, type Locator, type Page, type Route } from '@playwright/test';
import { clickUntilVisible, gotoMatrixOptionsOrSkip } from './fixtures/matrix-options-nav';
import {
  RD_SAMPLE_IDS,
  rdCoveragePayload,
  rdMeasurementRows,
  rdReleaseDras,
  rdSamplesPayload,
} from './fixtures/review-density';

// Database reviewer table: fixture-mode browser checks of the Measurement Workbench (Measurements
// and Coverage). Every browser-side Supabase RPC the panel uses is answered by a stub (page.route);
// any other browser RPC gets a stub error and is recorded. Auth, the server-side samples read and the
// admin-role read use the configured e2e environment as in the other fixture specs (the review-density
// tests also stub the browser samples refetch and the admin-role read, so the admin workbench with its
// export controls is measured); "admin" and "member" here simulate the release data each role would
// receive, not the sessions themselves.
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
function coveragePayload(offset: number, limit: number, kinds: string[] | null = null) {
  const all = Array.from({ length: COVERAGE_TOTAL }, (_, i) => coveragePosition(i));
  const countOf = (rows: ReturnType<typeof coveragePosition>[]) => {
    const lt = rows.filter((p) => p.position_kind === 'PRINTED_LESS_THAN').length;
    return { measured: 0, not_analyzed: rows.length - lt, printed_less_than: lt, printed_uninterpreted: 0 };
  };
  const counts = countOf(all);
  // The status filter is honoured, so filtered matches and unfiltered selection totals differ.
  const filtered = kinds ? all.filter((p) => kinds.includes(p.position_kind)) : all;
  return {
    positions: filtered.slice(offset, offset + limit), filtered_total: filtered.length,
    counts_by_kind: { filtered: countOf(filtered), unfiltered: counts },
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
        const args = (route.request().postDataJSON() ?? {}) as { p_offset?: number; p_limit?: number; p_kinds?: string[] | null };
        return reply(route, 200, coveragePayload(args.p_offset ?? 0, args.p_limit ?? 100, args.p_kinds ?? null));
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

/** The workbench body: the container the details region is docked in (it scrolls only when its content cannot fit). */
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

// ---- review-density fixture: real located samples, selected with the map's sample list ---------

/** Serves the frozen review-density fixture: samples refetch, release state, rows and coverage. */
async function stubReviewDensity(page: Page, unknownRpcs: string[]) {
  await page.route('**/api/matrix-map/samples**', (route) => reply(route, 200, rdSamplesPayload()));
  // The admin workbench (CSV export controls): the browser's admin-role read answers "admin". The
  // export itself is never invoked; the server keeps its own role check.
  await page.route('**/rest/v1/user_roles**', (route) => {
    const single = (route.request().headers()['accept'] ?? '').includes('vnd.pgrst.object');
    return reply(route, 200, single ? { role: 'admin' } : [{ role: 'admin' }]);
  });
  await page.route('**/rest/v1/rpc/*', async (route) => {
    const fn = new URL(route.request().url()).pathname.split('/').pop();
    switch (fn) {
      case 'fetch_unlocated_samples':
        return reply(route, 200, { unlocated_samples: [], total_unlocated: 0, returned_count: 0, truncated: false });
      case 'fetch_release_controlled_dras':
        return reply(route, 200, rdReleaseDras());
      case 'fetch_measurements_with_release_state':
        return reply(route, 200, { rows: rdMeasurementRows(), release_controlled_dras: rdReleaseDras() });
      case 'fetch_measurements_for_samples':
        return reply(route, 200, rdMeasurementRows());
      case 'fetch_coverage_with_release_state_v2':
        return reply(route, 200, rdCoveragePayload(route.request().postDataJSON() ?? {}));
      default:
        unknownRpcs.push(String(fn));
        return reply(route, 500, { code: 'STUB', message: 'unstubbed RPC in fixture-mode e2e: ' + String(fn) });
    }
  });
}

/**
 * Opens the Database tab, makes the map load the fixture's located samples (a viewport refetch after
 * zooming in) and selects all twelve with the map's sample list, as a reviewer would.
 */
async function openAndSelectReviewDensity(page: Page, testInfo: { project: { name: string } }) {
  test.skip(testInfo.project.name !== 'chromium-auth', 'Workbench fixture check needs the authenticated project');
  let refetches = 0;
  page.on('response', (res) => { if (res.url().includes('/api/matrix-map/samples')) refetches += 1; });
  await gotoMatrixOptionsOrSkip(page);
  await clickUntilVisible(page, 'Database', 'matrix-options-interactive-map-embed');
  const map = page.locator('.leaflet-container').first();
  await expect(map).toBeVisible({ timeout: 60_000 });
  for (let i = 0; i < 10 && refetches === 0; i += 1) {
    await page.getByRole('button', { name: 'Zoom in' }).click();
    await page.waitForTimeout(1200);
  }
  expect(refetches).toBeGreaterThan(0);
  // The map's own sample list: "All" selects every loaded sample (the twelve fixture stations).
  const list = page.getByRole('button', { name: 'Collapse sample list' }).locator('xpath=..');
  await expect(list.getByRole('button', { name: /^Review Density Station 12/ })).toBeVisible({ timeout: 30_000 });
  await list.getByRole('button', { name: 'All', exact: true }).click();
  await expect(page.getByText(`${RD_SAMPLE_IDS.length} selected (0 reference, 0 impacted, ${RD_SAMPLE_IDS.length} unknown)`)).toBeVisible({ timeout: 30_000 });
}

interface RowProbe {
  complete: number;
  domRows: number;
  firstIncomplete: number | null;
  /** Why the first incomplete row is not counted (vertical, blank, slice or the covering element). */
  firstReason: string | null;
  /** Probe points that hit the Next.js dev indicator (dev server only); not counted as covering. */
  devIndicatorHits: number;
  viewport: { w: number; h: number };
  panelTop: number;
  panelWidth: number;
  panelHeight: number;
  bodyTop: number;
  bodyHeight: number;
  table: { top: number; height: number; clientWidth: number; clientHeight: number; scrollWidth: number };
  headerHeight: number;
  tableScrollTop: number;
  tableScrollLeft: number;
  windowScrollY: number;
  bodyScrollTop: number;
  panelScrollTop: number;
  /** Every element above the table scrolled away from 0 (none expected before any reader scroll). */
  scrolledAncestors: string[];
  firstRowLeft: number;
  /** Pager bottom, workbench body bottom and how far the page itself can still scroll. */
  pager: { bottom: number; bodyBottom: number; pageScrollRoom: number };
  rowHeights: number[];
}

/**
 * Counts data rows a reviewer can actually see in full, before any scroll: each row's top and bottom
 * inside the viewport, the panel, the workbench body, every clipping ancestor and the table's client
 * area (scrollbars and the sticky header excluded), with points across the visible horizontal slice
 * hitting the row itself (not covered). Never counts the header, partial, covered or blank rows.
 */
async function probeRows(page: Page, scope: 'measurements' | 'coverage'): Promise<RowProbe> {
  return page.evaluate((s) => {
    const scrollId = s === 'measurements' ? 'matrix-map-measurement-table-scroll' : 'matrix-map-coverage-table-scroll';
    const rowId = s === 'measurements' ? 'matrix-map-measurement-row' : 'matrix-map-coverage-row';
    const sc = document.querySelector(`[data-testid="${scrollId}"]`) as HTMLElement;
    const panel = document.querySelector('[data-testid="matrix-map-right-panel-wrapper"]') as HTMLElement;
    const body = panel.querySelector('div.relative.flex-1') as HTMLElement;
    type Box = { top: number; left: number; bottom: number; right: number };
    const clientBox = (el: HTMLElement): Box => {
      const r = el.getBoundingClientRect();
      const top = r.top + el.clientTop;
      const left = r.left + el.clientLeft;
      return { top, left, bottom: top + el.clientHeight, right: left + el.clientWidth };
    };
    let clip: Box = clientBox(sc);
    const meet = (b: Box) => {
      clip = { top: Math.max(clip.top, b.top), left: Math.max(clip.left, b.left), bottom: Math.min(clip.bottom, b.bottom), right: Math.min(clip.right, b.right) };
    };
    meet({ top: 0, left: 0, bottom: document.documentElement.clientHeight, right: document.documentElement.clientWidth });
    for (let el = sc.parentElement; el && el !== document.documentElement; el = el.parentElement) {
      const cs = getComputedStyle(el);
      if (cs.overflowX !== 'visible' || cs.overflowY !== 'visible' || el === panel || el === body) {
        if (cs.display !== 'contents') meet(clientBox(el));
      }
    }
    const thead = sc.querySelector('thead');
    const headerBottom = thead ? thead.getBoundingClientRect().bottom : clip.top;
    clip.top = Math.max(clip.top, headerBottom);
    const rows = Array.from(sc.querySelectorAll(`tbody tr[data-testid="${rowId}"]`)) as HTMLElement[];
    let complete = 0;
    let firstIncomplete: number | null = null;
    let firstReason: string | null = null;
    let devIndicatorHits = 0;
    rows.forEach((row, i) => {
      const r = row.getBoundingClientRect();
      const blank = r.height < 1 || (row.textContent ?? '').trim() === '';
      const vertical = r.top >= clip.top - 0.5 && r.bottom <= clip.bottom + 0.5;
      const x0 = Math.max(clip.left, r.left);
      const x1 = Math.min(clip.right, r.right);
      let reason: string | null = blank ? 'blank' : !vertical ? 'vertical' : x1 - x0 < 4 ? 'slice' : null;
      if (reason === null) {
        for (const y of [r.top + 1, (r.top + r.bottom) / 2, r.bottom - 1]) {
          for (const x of [x0 + 2, (x0 + x1) / 2, x1 - 2]) {
            const hit = document.elementFromPoint(x, y);
            // The Next.js development indicator (dev server only, absent from production builds) is
            // recorded, not counted as covering the product.
            if (hit && hit.closest('nextjs-portal')) { devIndicatorHits += 1; continue; }
            if (reason === null && (!hit || !row.contains(hit))) {
              reason = `covered at ${Math.round(x)},${Math.round(y)} by ${hit ? `${hit.tagName.toLowerCase()}${hit.getAttribute('data-testid') ? '#' + hit.getAttribute('data-testid') : ''}` : 'nothing'}`;
            }
          }
        }
      }
      if (reason === null) complete += 1;
      else if (firstIncomplete === null) { firstIncomplete = i; firstReason = reason; }
    });
    const pr = panel.getBoundingClientRect();
    const br = body.getBoundingClientRect();
    const tr = sc.getBoundingClientRect();
    return {
      complete,
      domRows: rows.length,
      firstIncomplete,
      firstReason,
      devIndicatorHits,
      viewport: { w: window.innerWidth, h: window.innerHeight },
      panelTop: Math.round(pr.top),
      panelWidth: Math.round(pr.width * 100) / 100,
      panelHeight: Math.round(pr.height * 100) / 100,
      bodyTop: Math.round(br.top),
      bodyHeight: Math.round(br.height),
      table: { top: Math.round(tr.top), height: Math.round(tr.height), clientWidth: sc.clientWidth, clientHeight: sc.clientHeight, scrollWidth: sc.scrollWidth },
      headerHeight: thead ? Math.round(thead.getBoundingClientRect().height) : 0,
      tableScrollTop: sc.scrollTop,
      tableScrollLeft: sc.scrollLeft,
      windowScrollY: window.scrollY,
      bodyScrollTop: body.scrollTop,
      panelScrollTop: panel.scrollTop,
      scrolledAncestors: (() => {
        const out: string[] = [];
        for (let el: HTMLElement | null = sc.parentElement; el; el = el.parentElement) {
          if (el.scrollTop !== 0 || el.scrollLeft !== 0) {
            out.push(`${el.tagName.toLowerCase()}${el.id ? '#' + el.id : ''}${el.getAttribute('data-testid') ? '[' + el.getAttribute('data-testid') + ']' : ''} top=${el.scrollTop} left=${el.scrollLeft}`);
          }
        }
        return out;
      })(),
      firstRowLeft: rows.length > 0 ? Math.round(rows[0].getBoundingClientRect().left) : -1,
      pager: (() => {
        const next = Array.from(body.querySelectorAll('button')).find((b) => b.textContent?.trim() === 'Next');
        const se = document.scrollingElement as HTMLElement;
        return {
          bottom: next ? Math.round(next.getBoundingClientRect().bottom) : -1,
          bodyBottom: Math.round(br.bottom),
          pageScrollRoom: se.scrollHeight - se.clientHeight - se.scrollTop,
        };
      })(),
      rowHeights: rows.slice(0, 10).map((row) => Math.round(row.getBoundingClientRect().height)),
    };
  }, scope);
}

interface CueVisibility { text: string; inPanel: boolean; unclipped: boolean; onScreen: boolean }

/**
 * Every release cue and warning of a summary: inside the panel horizontally, never clipped by any
 * scroll or clip container between it and the workbench body (so never hidden inside the summary),
 * and whether it is fully on screen (inside the body's visible box and the viewport) right now.
 */
async function summaryCues(page: Page, summaryId: string): Promise<CueVisibility[]> {
  return page.evaluate((id) => {
    const panel = document.querySelector('[data-testid="matrix-map-right-panel-wrapper"]')!.getBoundingClientRect();
    const body = document.getElementById('matrix-map-workbench-body')!;
    const summary = document.querySelector(`[data-testid="${id}"]`) as HTMLElement;
    const clientBox = (el: HTMLElement) => {
      const r = el.getBoundingClientRect();
      const top = r.top + el.clientTop;
      const left = r.left + el.clientLeft;
      return { top, left, bottom: top + el.clientHeight, right: left + el.clientWidth };
    };
    const inside = (r: DOMRect, c: { top: number; left: number; bottom: number; right: number }) =>
      r.top >= c.top - 0.5 && r.bottom <= c.bottom + 0.5 && r.left >= c.left - 0.5 && r.right <= c.right + 0.5;
    const els = Array.from(summary.querySelectorAll('[data-testid="matrix-map-summary-cue"], [data-testid$="-warnings"] li')) as HTMLElement[];
    const bodyBox = clientBox(body);
    const viewport = { top: 0, left: 0, bottom: document.documentElement.clientHeight, right: document.documentElement.clientWidth };
    return els.map((el) => {
      const r = el.getBoundingClientRect();
      let unclipped = r.height > 0 && r.width > 0;
      for (let anc = el.parentElement; anc && anc !== body; anc = anc.parentElement) {
        const cs = getComputedStyle(anc);
        if ((cs.overflowX !== 'visible' || cs.overflowY !== 'visible') && cs.display !== 'contents' && !inside(r, clientBox(anc))) unclipped = false;
      }
      return {
        text: (el.textContent ?? '').trim(),
        inPanel: r.left >= panel.left - 0.5 && r.right <= panel.right + 0.5,
        unclipped,
        onScreen: inside(r, bodyBox) && inside(r, viewport),
      };
    });
  }, summaryId);
}

/**
 * No-loss check for the current view: the toolbar controls, the summary toggle, every release cue and
 * warning lie inside the panel and are never clipped inside the summary (the body scrolls instead),
 * the summary is not wider than its box, and the pager is inside the body (or reachable by the body's
 * own scroll) and on screen or within the page's scroll range. Returns the measurements.
 */
async function noLoss(page: Page, summaryId: string) {
  const cues = await summaryCues(page, summaryId);
  const out = await page.evaluate((id) => {
    const panel = document.querySelector('[data-testid="matrix-map-right-panel-wrapper"]')!.getBoundingClientRect();
    const body = document.getElementById('matrix-map-workbench-body')!;
    const br = body.getBoundingClientRect();
    const summary = document.querySelector(`[data-testid="${id}"]`) as HTMLElement;
    const controls = Array.from(body.querySelectorAll('button')).filter((b) => /^(Map & Data Filters|Coverage filters|Export|Measurements$|Coverage$|Sources and notes)/.test((b.textContent ?? '').trim()));
    const next = Array.from(body.querySelectorAll('button')).find((b) => b.textContent?.trim() === 'Next');
    const se = document.scrollingElement as HTMLElement;
    const nr = next?.getBoundingClientRect();
    return {
      panelWidth: Math.round(panel.width),
      controls: controls.map((b) => {
        const r = b.getBoundingClientRect();
        return [(b.textContent ?? '').trim().slice(0, 26), r.width > 0 && r.left >= panel.left - 0.5 && r.right <= panel.right + 0.5, Math.round(r.height)] as const;
      }),
      summaryOverflowX: summary.scrollWidth - summary.clientWidth,
      summaryHeight: Math.round(summary.getBoundingClientRect().height),
      pagerBottom: nr ? Math.round(nr.bottom) : -1,
      bodyBottom: Math.round(br.bottom),
      reachableBottom: window.innerHeight + (se.scrollHeight - se.clientHeight - se.scrollTop),
      tableHeight: Math.round((body.querySelector('[data-testid="matrix-map-measurement-table-scroll"], [data-testid="matrix-map-coverage-table-scroll"]') as HTMLElement | null)?.getBoundingClientRect().height ?? -1),
      bodyScrollable: body.scrollHeight > body.clientHeight + 1 && getComputedStyle(body).overflowY === 'auto',
    };
  }, summaryId);
  for (const [label, inside] of out.controls) expect.soft(inside, `control "${label}" inside the panel`).toBe(true);
  // Usable target sizes are kept: the Measurements filters toggle as before (40px), the CSV exports as
  // before (32px), the Coverage filters toggle like the export, the summary toggle at least 24px.
  const minimumHeight = (label: string) =>
    label.startsWith('Map & Data Filters') ? 40 : label.startsWith('Export') || label.startsWith('Coverage filters') ? 32 : 24;
  for (const [label, , h] of out.controls) expect.soft(h, `control "${label}" height`).toBeGreaterThanOrEqual(minimumHeight(label) - 0.5);
  expect.soft(out.controls.some(([label]) => label.startsWith('Export')), 'admin export control present').toBe(true);
  expect.soft(cues.length, 'cues and warnings present').toBeGreaterThan(0);
  for (const cue of cues) {
    expect.soft(cue.inPanel, `"${cue.text}" inside the panel`).toBe(true);
    expect.soft(cue.unclipped, `"${cue.text}" not clipped inside the summary`).toBe(true);
  }
  expect.soft(out.summaryOverflowX).toBeLessThanOrEqual(1);
  expect.soft(out.pagerBottom).toBeGreaterThan(0);
  // Inside the body, or the body itself scrolls to it; and the body's visible part is on screen or
  // within the page's own scroll range.
  expect.soft(out.pagerBottom <= out.bodyBottom + 0.5 || out.bodyScrollable, 'pager inside the body or reachable by its scroll').toBe(true);
  expect.soft(Math.min(out.pagerBottom, out.bodyBottom), 'pager reachable').toBeLessThanOrEqual(out.reachableBottom + 0.5);
  return { ...out, cues };
}

/**
 * Expanded filter panel: every input, checkbox and button inside the panel's box horizontally, and
 * no horizontal overflow (the panel opens below the toolbar row at full width).
 */
async function filtersFit(page: Page, panelId: string) {
  const out = await page.evaluate((id) => {
    const panel = document.getElementById(id)!;
    const box = panel.getBoundingClientRect();
    const controls = Array.from(panel.querySelectorAll('input, button, select')) as HTMLElement[];
    return {
      width: Math.round(box.width),
      overflowX: panel.scrollWidth - panel.clientWidth,
      outside: controls.filter((c) => { const r = c.getBoundingClientRect(); return r.width > 0 && (r.left < box.left - 0.5 || r.right > box.right + 0.5); }).length,
      controls: controls.length,
    };
  }, panelId);
  expect.soft(out.overflowX, `${panelId} horizontal overflow`).toBeLessThanOrEqual(1);
  expect.soft(out.outside, `${panelId} controls outside`).toBe(0);
  expect.soft(out.controls).toBeGreaterThan(0);
  return out;
}

/** Waits until the workbench panel has a stable width (optionally the expected one). */
async function panelWidthSettled(page: Page, expected?: number) {
  const wrapper = page.getByTestId('matrix-map-right-panel-wrapper');
  let last = -1;
  await expect.poll(async () => {
    const w = (await wrapper.boundingBox())!.width;
    const same = w === last && (expected === undefined || Math.abs(w - expected) < 0.5);
    last = w;
    return same;
  }, { intervals: [200, 200, 300, 300, 500, 800], timeout: 15_000 }).toBe(true);
}

/** The probe once layout has settled (two equal readings; panel width transitions finish first). */
async function settledProbe(page: Page, scope: 'measurements' | 'coverage'): Promise<RowProbe> {
  let last = '';
  let probe: RowProbe | null = null;
  await expect.poll(async () => {
    probe = await probeRows(page, scope);
    const sig = JSON.stringify([probe.complete, probe.panelWidth, probe.table, probe.bodyHeight]);
    const same = sig === last;
    last = sig;
    return same;
  }, { intervals: [400, 400, 400, 600, 800, 1000], timeout: 20_000 }).toBe(true);
  return probe!;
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
    // Collapsed by default: the count, each restriction once (naming the affected source, since the
    // sources differ) and every warning stay visible; the per-source list is hidden until opened.
    const toggle = summary.getByRole('button', { name: 'Sources and notes (5)' });
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await expect(summary.getByTestId('matrix-map-measurement-source-summary-scope')).toHaveText('170 filtered rows (all pages); medium: sediment.');
    const cues = (await summary.getByTestId('matrix-map-summary-cue').allTextContents()).map((t) => t.trim());
    expect(cues).toEqual(['On hold: Source 5', 'Excluded from statistics: Source 5', 'Caveat applies: Source 5']);
    for (const cue of await summary.getByTestId('matrix-map-summary-cue').all()) await expect(cue).toBeVisible();
    const warnings = summary.getByTestId('matrix-map-measurement-source-summary-warnings');
    await expect(warnings).toBeVisible();
    await expect(warnings).toContainText('Release restrictions differ between rows; each affected row is marked in its Details column.');
    await expect(warnings).toContainText('Incomplete or inconsistent results: 1 "Limit unavailable".');
    await expect(summary.getByTestId('matrix-map-source-entry').first()).toBeHidden();
    // Rendered text only (the collapsed part is hidden): no caveat text in the compact summary.
    expect(await summary.innerText()).not.toContain('Synthetic caveat');
    // One keyboard action opens it: every source, its restrictions and its details.
    await toggle.focus();
    await page.keyboard.press('Enter');
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await expect(summary.getByTestId('matrix-map-source-entry')).toHaveCount(5);
    await expect(summary.getByTestId('matrix-map-source-entry').nth(4)).toBeVisible();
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
    // The reader's choice is kept across pages; the scope still covers all filtered pages.
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await expect(summary.getByTestId('matrix-map-measurement-source-summary-scope')).toHaveText('170 filtered rows (all pages); medium: sediment.');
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

  test('1280x720, mixed sources and several warnings, collapsed: every cue and warning fully on screen in both views', async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 1280, height: 720 });
    const stub: Stub = { role: 'admin', unknownRpcs: [], coverage: true };
    await stubRpcs(page, stub);
    await openAndSelect(page, testInfo);
    await expect(page.getByTestId('matrix-map-measurement-source-summary')).toBeVisible({ timeout: 30_000 });
    const m = await summaryCues(page, 'matrix-map-measurement-source-summary');
    expect(m.map((c) => c.text)).toEqual([
      'On hold: Source 5', 'Excluded from statistics: Source 5', 'Caveat applies: Source 5',
      'Release restrictions differ between rows; each affected row is marked in its Details column.',
      'Incomplete or inconsistent results: 1 "Limit unavailable". They are not shown as detections; open a row to see the values received.',
    ]);
    for (const cue of m) expect.soft(cue.onScreen && cue.unclipped && cue.inPanel, `measurements "${cue.text}" fully visible`).toBe(true);
    await page.getByRole('button', { name: 'Coverage', exact: true }).click();
    await expect(page.getByTestId('matrix-map-coverage-source-summary')).toBeVisible({ timeout: 30_000 });
    const c = await summaryCues(page, 'matrix-map-coverage-source-summary');
    expect(c.map((x) => x.text)).toEqual([
      'On hold', 'Excluded from statistics', 'Caveat applies',
      'Printed less-than values are shown as printed, not as detection limits.',
      'Coverage may be incomplete; a missing result is not proof the analyte is absent.',
    ]);
    for (const cue of c) expect.soft(cue.onScreen && cue.unclipped && cue.inPanel, `coverage "${cue.text}" fully visible`).toBe(true);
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
    // Collapsed Coverage summary: selection totals by kind, each restriction once (one source: no
    // names), and the printed-bound and incomplete-coverage warnings, all visible.
    const csum = page.getByTestId('matrix-map-coverage-source-summary');
    const ctoggle = csum.getByTestId('matrix-map-coverage-source-summary-toggle');
    await expect(ctoggle).toHaveAttribute('aria-expanded', 'false');
    await expect(page.getByTestId('matrix-map-coverage-summary')).toHaveText(
      'Selection: 130 recorded source positions (0 measured, 86 not analyzed, 44 printed less-than).',
    );
    expect((await csum.getByTestId('matrix-map-summary-cue').allTextContents()).map((t) => t.trim()))
      .toEqual(['On hold', 'Excluded from statistics', 'Caveat applies']);
    const cwarn = csum.getByTestId('matrix-map-coverage-source-summary-warnings');
    await expect(cwarn).toBeVisible();
    await expect(cwarn).toContainText('Printed less-than values are shown as printed, not as detection limits.');
    await expect(cwarn).toContainText('Coverage may be incomplete; a missing result is not proof the analyte is absent.');
    // Coverage filters: collapsed, with the active filter named and the filtered count kept separate.
    const ftoggle = view.getByTestId('matrix-map-coverage-filters-toggle');
    await expect(ftoggle).toHaveAttribute('aria-expanded', 'false');
    await ftoggle.click();
    await view.getByRole('button', { name: 'Printed less-than', exact: true }).click();
    await expect(view.getByTestId('matrix-map-coverage-filters-active')).toHaveText('(Active: Printed less-than)');
    // Selection totals stay unfiltered; the filtered matches are a separate statement.
    await expect(page.getByTestId('matrix-map-coverage-summary')).toHaveText(
      'Selection: 130 recorded source positions (0 measured, 86 not analyzed, 44 printed less-than). 44 match the current coverage filters.',
    );
    await view.getByRole('button', { name: 'Clear coverage filters' }).click();
    await ftoggle.click();
    await expect(ftoggle).toHaveAttribute('aria-expanded', 'false');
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
    // workbench body has been scrolled far. In the shortest window the open coverage filters make the
    // body content more than twice the visible body height, and reaching the last record scrolls the
    // body by more than its own height (where an anchor not docked in the body would be left behind).
    for (const height of [720, 560, 420]) {
      await page.keyboard.press('Escape');
      await page.setViewportSize({ width: 1280, height });
      if (height === 420) await ftoggle.click();
      await last.getByTestId('matrix-map-coverage-row-details').click();
      if (height === 420) {
        const scroll = await workbenchBody(page).evaluate((el) => ({ top: el.scrollTop, sh: el.scrollHeight, ch: el.clientHeight }));
        expect(scroll.sh).toBeGreaterThan(2 * scroll.ch);
        expect(scroll.top).toBeGreaterThan(scroll.ch);
      }
      await expectDetailsStartVisible(page, 'coverage');
    }
    await page.keyboard.press('Escape');
    await ftoggle.click();
    await expect(ftoggle).toHaveAttribute('aria-expanded', 'false');
    await page.setViewportSize({ width: 1600, height: 1000 });
    // Closed before paging (the pager is inert while details are open); the next page has no details.
    await last.getByTestId('matrix-map-coverage-row-details').click();
    await expect(page.getByTestId('matrix-map-coverage-table-block')).toHaveAttribute('inert', '');
    await page.keyboard.press('Escape');
    // The reader opens the summary; the choice survives the Coverage page reload.
    await ctoggle.click();
    await expect(ctoggle).toHaveAttribute('aria-expanded', 'true');
    await view.getByRole('button', { name: 'Next' }).click();
    await expect(view.getByTestId('matrix-map-coverage-page')).toContainText('Page 2 of 2');
    await expect(region).toBeHidden();
    await expect(ctoggle).toHaveAttribute('aria-expanded', 'true');
    await expect(csum.getByTestId('matrix-map-source-entry').first()).toBeVisible();
    // A new view starts collapsed (and so does Coverage when shown again).
    await page.getByRole('button', { name: 'Measurements', exact: true }).click();
    await expect(page.getByTestId('matrix-map-measurement-source-summary-toggle')).toHaveAttribute('aria-expanded', 'false');
    await page.getByRole('button', { name: 'Coverage', exact: true }).click();
    await expect(page.getByTestId('matrix-map-coverage-source-summary-toggle')).toHaveAttribute('aria-expanded', 'false', { timeout: 30_000 });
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

  test.describe('row density (review-density fixture)', () => {
    for (const [width, height, minimum] of [[1280, 720, 5], [1600, 1000, 8]] as const) {
      test(`${width}x${height}: at least ${minimum} complete rows in each view, normal and focused`, async ({ page }, testInfo) => {
        await page.setViewportSize({ width, height });
        const unknown: string[] = [];
        await stubReviewDensity(page, unknown);
        await openAndSelectReviewDensity(page, testInfo);
        const results: Record<string, RowProbe> = {};

        // Measurements, normal panel (default width), initial state: first page, default controls.
        await expect(page.getByTestId('matrix-map-measurement-row')).toHaveCount(100, { timeout: 30_000 });
        results.measurements_normal = await settledProbe(page, 'measurements');
        const cues: Record<string, CueVisibility[]> = {};
        cues.measurements_normal = await summaryCues(page, 'matrix-map-measurement-source-summary');
        // The admin workbench is what is measured: its CSV export control is present.
        await expect(page.getByRole('button', { name: 'Export current view as CSV' })).toBeVisible();
        // Measurements, focused at its actual expanded width.
        await page.getByRole('button', { name: 'Focus measurement workbench' }).click();
        results.measurements_focused = await settledProbe(page, 'measurements');
        cues.measurements_focused = await summaryCues(page, 'matrix-map-measurement-source-summary');
        await page.getByRole('button', { name: 'Collapse measurement workbench focus' }).click();
        // Coverage, normal then focused.
        // Let the panel finish its width transition before the next click (a click during the
        // transition would make the browser scroll the control into view and shift the layout).
        await panelWidthSettled(page, 480);
        await page.getByRole('button', { name: 'Coverage', exact: true }).click();
        await expect(page.getByTestId('matrix-map-coverage-row')).toHaveCount(100, { timeout: 30_000 });
        results.coverage_normal = await settledProbe(page, 'coverage');
        cues.coverage_normal = await summaryCues(page, 'matrix-map-coverage-source-summary');
        await expect(page.getByRole('button', { name: 'Export coverage CSV' })).toBeVisible();
        await page.getByRole('button', { name: 'Focus measurement workbench' }).click();
        results.coverage_focused = await settledProbe(page, 'coverage');
        cues.coverage_focused = await summaryCues(page, 'matrix-map-coverage-source-summary');

        console.log(`DENSITY ${width}x${height} ${JSON.stringify(results)}`);
        // Every release cue and warning is fully on screen, unclipped, in all eight states.
        for (const [name, list] of Object.entries(cues)) {
          expect.soft(list.length, `${name} cues present`).toBeGreaterThan(0);
          for (const cue of list) expect.soft(cue.onScreen && cue.unclipped && cue.inPanel, `${name} "${cue.text}" fully visible`).toBe(true);
        }
        for (const [name, probe] of Object.entries(results)) {
          expect.soft(probe.tableScrollTop, `${name} table scrollTop`).toBe(0);
          expect.soft(probe.tableScrollLeft, `${name} table scrollLeft`).toBe(0);
          expect.soft(probe.complete, `${name} complete rows`).toBeGreaterThanOrEqual(minimum);
          expect.soft(probe.scrolledAncestors, `${name} nothing scrolled`).toEqual([]);
          // Paging stays reachable: never clipped by the workbench body, and on screen or within the
          // page's own scroll range.
          expect.soft(probe.pager.bottom, `${name} pager present`).toBeGreaterThan(0);
          expect.soft(probe.pager.bottom, `${name} pager inside the body`).toBeLessThanOrEqual(probe.pager.bodyBottom + 0.5);
          expect.soft(probe.pager.bottom, `${name} pager reachable`).toBeLessThanOrEqual(probe.viewport.h + probe.pager.pageScrollRoom + 0.5);
        }
        // Normal mode is the default 480 CSS px panel; focus fills the dashboard minus its margins.
        expect.soft(results.measurements_normal.panelWidth).toBe(480);
        expect.soft(results.coverage_normal.panelWidth).toBe(480);
        expect.soft(results.measurements_focused.panelWidth).toBeGreaterThan(480);
        expect.soft(results.coverage_focused.panelWidth).toBe(results.measurements_focused.panelWidth);
        expect(unknown).toEqual([]);
      });
    }
  });

  test.describe('no-loss checks (review-density fixture, no row minimum)', () => {
    test.use({ hasTouch: true });
    for (const [width, height, label] of [[1280, 720, 'narrow 360px panel'], [800, 500, '200% zoom of 1600x1000']] as const) {
      test(`${label}: controls, cues, warnings and paging stay reachable; touch opens and closes the summary`, async ({ page }, testInfo) => {
        // Zoom: select at 1600x1000, then the CSS viewport of 200% zoom (as zooming in after selecting).
        await page.setViewportSize(label === 'narrow 360px panel' ? { width, height } : { width: 1600, height: 1000 });
        const unknown: string[] = [];
        await stubReviewDensity(page, unknown);
        await openAndSelectReviewDensity(page, testInfo);
        await expect(page.getByTestId('matrix-map-measurement-row')).toHaveCount(100, { timeout: 30_000 });
        await page.setViewportSize({ width, height });
        if (label === 'narrow 360px panel') {
          const handle = page.getByRole('separator', { name: 'Resize measurement workbench' });
          await handle.focus();
          for (let i = 0; i < 40; i += 1) await page.keyboard.press('ArrowRight');
        }
        if (label === 'narrow 360px panel') await panelWidthSettled(page, 360);
        else await panelWidthSettled(page);
        const report: Record<string, unknown> = {
          panelWidth: (await page.getByTestId('matrix-map-right-panel-wrapper').boundingBox())!.width,
        };
        for (const scope of ['measurements', 'coverage'] as const) {
          if (scope === 'coverage') {
            await page.getByRole('button', { name: 'Coverage', exact: true }).click();
            await expect(page.getByTestId('matrix-map-coverage-row')).toHaveCount(100, { timeout: 30_000 });
          }
          const summaryId = scope === 'measurements' ? 'matrix-map-measurement-source-summary' : 'matrix-map-coverage-source-summary';
          const summary = page.getByTestId(summaryId);
          const toggle = summary.getByTestId(`${summaryId}-toggle`);
          await expect(toggle).toHaveAttribute('aria-expanded', 'false');
          report[`${scope}_collapsed`] = await noLoss(page, summaryId);
          // Expanded filters keep the full panel width (the export stays on the toggle row).
          const filterToggle = scope === 'measurements'
            ? page.getByRole('button', { name: /Map & Data Filters/ })
            : page.getByTestId('matrix-map-coverage-filters-toggle');
          await filterToggle.tap();
          await expect(filterToggle).toHaveAttribute('aria-expanded', 'true');
          report[`${scope}_filters`] = await filtersFit(page, scope === 'measurements' ? 'filter-controls-panel' : 'matrix-map-coverage-filters-panel');
          await filterToggle.tap();
          await expect(filterToggle).toHaveAttribute('aria-expanded', 'false');
          // Touch: a tap opens the summary; its content scrolls inside it and paging stays reachable.
          await toggle.tap();
          await expect(toggle).toHaveAttribute('aria-expanded', 'true');
          await expect(summary.getByTestId('matrix-map-source-entry').first()).toBeVisible();
          report[`${scope}_expanded`] = await noLoss(page, summaryId);
          const name = summary.getByTestId('matrix-map-source-name').first();
          expect(await name.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
          await toggle.tap();
          await expect(toggle).toHaveAttribute('aria-expanded', 'false');
          await expect(summary.getByTestId('matrix-map-source-entry').first()).toBeHidden();
        }
        console.log(`NOLOSS ${label} ${JSON.stringify(report)}`);
        expect(unknown).toEqual([]);
      });
    }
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
