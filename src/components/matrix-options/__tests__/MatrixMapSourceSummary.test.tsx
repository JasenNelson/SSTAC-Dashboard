// DB clarity: once-per-source release disclosure, review-width table, scoped summaries and the
// classification / eligibility split. Synthetic fixtures only (no real sources, ids or caveats).
// Plain ASCII only.

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { MatrixMapData } from '@/app/(dashboard)/matrix-map/types';
import { useMatrixMapFilterStore } from '@/stores/matrix-map/filterStore';
import { useMatrixMapSelectionStore } from '@/stores/matrix-map/selectionStore';
import { useMatrixMapMeasurementStore } from '@/stores/matrix-map/measurementStore';
import { useMatrixMapReleaseControlStore } from '@/stores/matrix-map/releaseControlStore';
import { MatrixMapRightPanel } from '../MatrixMapRightPanel';
import { MatrixMapStatsShell } from '../MatrixMapStatsShell';
import {
  MatrixMapSourceSummary,
  NO_RELEASE_CONTROL_LABEL,
  NO_SOURCE_LABEL,
  RELEASE_PENDING_LABEL,
  RELEASE_UNKNOWN_LABEL,
  buildSourceIndex,
  sourceReleaseOf,
} from '../MatrixMapSourceSummary';
import { recordButtonId, recordRegionId } from '../MatrixMapRecordDetail';
import { coverageSourceItems, COVERAGE_TITLE_NOT_ON_PAGE } from '../MatrixMapCoverageView';

const rpcMock = vi.fn();

vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({ schema: () => ({ rpc: rpcMock }) }),
}));
vi.mock('@/contexts/AuthContext', () => ({
  useOptionalAuthUserId: () => 'user-a',
}));
vi.mock('@/lib/admin-utils', () => ({
  checkCurrentUserAdminStatus: vi.fn(() => new Promise<boolean>(() => {})),
}));

const MAP_DATA: MatrixMapData = {
  visible_samples: [],
  hidden_sample_count: 0,
  hidden_dra_count: 0,
  hidden_dra_ids: [],
  data_snapshot_version: 'test',
};

// Multi-line, padded caveat: must be shown complete and unaltered.
const CAVEAT = '  Synthetic caveat line one.\nSynthetic caveat line two.  ';
const HELD_S3 = { dra_id: 'dra-held', statistics_mode: 'S3', release_caveat: CAVEAT, on_hold: true };

let seq = 0;
function wireRow(over: Record<string, unknown> = {}) {
  seq += 1;
  return {
    sample_id: 'sample-a',
    sample_station_id: 'STA-1',
    sample_event_id: 'event-a',
    event_date: '2026-01-02',
    measurement_id: `m-${seq}`,
    medium: 'sediment',
    substance_id: '11111111-1111-4111-8111-111111111111',
    substance_key: 'copper',
    substance_display_name: 'Copper',
    value: 5,
    unit: 'mg/kg',
    detection_limit: null,
    qualifier: null,
    censored: false,
    coordinate_quality_tier: 'medium',
    classification: 'unknown',
    source_dra_id: 'dra-held',
    source_dra_title: 'Shared Title',
    source_dra_citation: 'Synthetic citation A',
    ...over,
  };
}

function resetStores(sampleIds: string[] = ['sample-a', 'sample-b']) {
  seq = 0;
  useMatrixMapSelectionStore.setState({
    selectedSampleId: null,
    selectedSampleIds: sampleIds,
    panRequestedSampleId: null,
    panRequestSeq: 0,
  });
  useMatrixMapMeasurementStore.getState().clear();
  useMatrixMapFilterStore.getState().resetFilters();
  useMatrixMapReleaseControlStore.getState().reset();
}

function answerWithRelease(rows: unknown[], dras: unknown[]) {
  useMatrixMapReleaseControlStore.getState().setReleaseControl({});
  rpcMock.mockImplementation(async (fn: string) =>
    fn === 'fetch_measurements_with_release_state'
      ? { data: { rows, release_controlled_dras: dras }, error: null }
      : { data: null, error: { code: 'XX000', message: 'unexpected call' } },
  );
}

function renderRight() {
  return render(
    <MatrixMapRightPanel initialMapData={MAP_DATA} substanceKey="copper" isFocused={false} onToggleFocus={vi.fn()} />,
  );
}

describe('source index and release kinds (pure helpers)', () => {
  it('keys by source id, never by title: two sources with one title stay separate', () => {
    const index = buildSourceIndex([
      { source_dra_id: 'dra-1', source_dra_title: 'Same' },
      { source_dra_id: 'dra-2', source_dra_title: 'Same' },
      { source_dra_id: 'dra-1', source_dra_title: 'Same' },
    ]);
    expect(Array.from(index.values()).map((e) => [e.ordinal, e.title, e.rowCount])).toEqual([
      [1, 'Same', 2],
      [2, 'Same', 1],
    ]);
  });

  it('labels missing metadata explicitly and never with an id', () => {
    const index = buildSourceIndex([
      { source_dra_id: 'dra-untitled', source_dra_title: null },
      { source_dra_id: null, source_dra_title: null },
    ]);
    render(
      <MatrixMapSourceSummary
        scope="measurements"
        testId="summary"
        heading="Sources in this view"
        scopeText="scope"
        items={Array.from(index.values())}
        release={{ status: 'ok', byDraId: {} }}
      />,
    );
    const summary = screen.getByTestId('summary');
    // A source without a title gets the local label "Source N" and says why; never its id.
    const names = within(summary).getAllByTestId('matrix-map-source-name').map((n) => n.textContent);
    expect(names).toEqual(['Source 1', NO_SOURCE_LABEL]);
    expect(summary).toHaveTextContent('title not provided in this response');
    expect(summary.textContent).not.toContain('dra-untitled');
  });

  it('distinguishes pending, unknown, no source and no release control', () => {
    const map = { 'dra-held': HELD_S3 as never };
    expect(sourceReleaseOf('dra-held', { status: 'pending' }).kind).toBe('pending');
    expect(sourceReleaseOf('dra-held', { status: 'unknown' }).kind).toBe('unknown');
    expect(sourceReleaseOf(null, { status: 'ok', byDraId: map }).kind).toBe('none');
    expect(sourceReleaseOf('dra-other', { status: 'ok', byDraId: map }).kind).toBe('none');
    expect(sourceReleaseOf('dra-other', { status: 'baseline' }).kind).toBe('none');
    expect(sourceReleaseOf('dra-held', { status: 'ok', byDraId: map }).kind).toBe('controlled');
  });

  it('record button ids are collision-free and DOM-safe; each table has one details region', () => {
    expect(recordButtonId('measurements', 'a:b')).not.toBe(recordButtonId('measurements', 'a.b'));
    expect(recordButtonId('measurements', 'a_b')).not.toBe(recordButtonId('measurements', 'a b'));
    expect(recordButtonId('measurements', 'k1')).not.toBe(recordButtonId('coverage', 'k1'));
    expect(recordButtonId('coverage', 'x-1:2#0')).toMatch(/^[A-Za-z0-9_-]+$/);
    expect(recordRegionId('measurements')).not.toBe(recordRegionId('coverage'));
  });

  it('coverage: source list from the whole response, titles labelled page-only', () => {
    const items = coverageSourceItems(
      [{ source_dra_id: 'dra-1' }, { source_dra_id: 'dra-2' }],
      [{ source_dra_id: 'dra-1', source_dra_title: 'On this page' }],
    );
    expect(items.map((i) => [i.ordinal, i.title, i.titleNote])).toEqual([
      [1, 'On this page', undefined],
      [2, null, COVERAGE_TITLE_NOT_ON_PAGE],
    ]);
  });
});

describe('Measurements: once-per-source disclosure (admin view of a held S3 source)', () => {
  beforeEach(() => {
    rpcMock.mockReset();
    resetStores();
  });

  it('shows hold and exclusion once per source, the complete caveat in details, one shared statement for uniform rows', async () => {
    answerWithRelease(
      [wireRow(), wireRow({ value: 6 }), wireRow({ sample_id: 'sample-b', sample_station_id: 'STA-2' })],
      [HELD_S3],
    );
    renderRight();
    const table = await screen.findByRole('table');
    const summary = screen.getByTestId('matrix-map-measurement-source-summary');
    expect(within(summary).getByRole('heading', { name: 'What to know about these results' })).toBeInTheDocument();
    expect(within(summary).getAllByTestId('matrix-map-source-entry')).toHaveLength(1);
    // Each restriction is its own badge element (never read from concatenated text).
    expect(within(summary).getAllByTestId('matrix-map-source-badge').map((b) => b.textContent)).toEqual([
      'Release-controlled', 'On hold', 'Excluded from statistics', 'Caveat applies',
    ]);
    expect(summary).toHaveTextContent('For the 3 filtered measurement rows across all pages. Medium: sediment (same for every row).');
    // Uniform restriction: stated once in the notes, not repeated on rows.
    expect(screen.getByTestId('matrix-map-measurement-source-summary-notes')).toHaveTextContent('All 3 rows: On hold; Excluded from statistics.');
    // Complete, unaltered caveat and the attribution under technical details, in a closed <details>.
    const details = within(summary).getByTestId('matrix-map-source-details') as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(within(details).getByTestId('matrix-map-source-caveat').textContent).toBe(CAVEAT);
    expect(details).toHaveTextContent('Synthetic citation A');
    expect(details).toHaveTextContent('Technical details');
    const rows = within(table).getAllByRole('row').slice(1);
    expect(rows).toHaveLength(3);
    for (const row of rows) {
      expect(within(row).queryByTestId('matrix-map-row-release-cue')).not.toBeInTheDocument();
      expect(within(row).getByTestId('matrix-map-row-details')).toBeInTheDocument();
      expect(row.textContent).not.toContain('Synthetic caveat');
    }
    expect(within(table).queryByRole('columnheader', { name: 'Medium' })).not.toBeInTheDocument();
    expect(within(table).queryByRole('columnheader', { name: 'Source' })).not.toBeInTheDocument();
  });

  it('a row Details control opens one record details region with the complete caveat (one action), and closes it again', async () => {
    const others = ['dra-a', 'dra-b', 'dra-c', 'dra-d'].map((id) =>
      wireRow({ source_dra_id: id, source_dra_title: `Title ${id}`, sample_id: 'sample-b' }),
    );
    answerWithRelease([...others, wireRow(), wireRow({ value: 9 })], [HELD_S3]);
    renderRight();
    const table = await screen.findByRole('table');
    const button = within(table).getByRole('button', { name: /^Details for row 5: / });
    const second = within(table).getByRole('button', { name: /^Details for row 6: / });
    expect(button).toHaveAttribute('aria-expanded', 'false');
    // aria-controls always names the (hidden) details region, a valid unique element.
    const region = document.getElementById(button.getAttribute('aria-controls')!)!;
    expect(region).not.toBeNull();
    expect(region).not.toBeVisible();
    const panSeq = useMatrixMapSelectionStore.getState().panRequestSeq;
    button.focus();
    fireEvent.click(button);
    expect(button).toHaveAttribute('aria-expanded', 'true');
    expect(region).toBeVisible();
    // Focus moves to the start of the details (no scrolling API).
    expect(document.activeElement?.id).toBe(`${recordRegionId('measurements')}-heading`);
    expect(within(region).getByTestId('matrix-map-record-caveat-text').textContent).toBe(CAVEAT);
    expect(region).toHaveTextContent('Synthetic citation A');
    expect(region).toHaveTextContent('Shared Title');
    expect(second).toHaveAttribute('aria-expanded', 'false');
    // Reading never pans the map.
    expect(useMatrixMapSelectionStore.getState().panRequestSeq).toBe(panSeq);
    fireEvent.click(button);
    expect(button).toHaveAttribute('aria-expanded', 'false');
    expect(region).not.toBeVisible();
    expect(document.activeElement).toBe(button);
  });

  it('Result shows "<limit" only for a consistent non-detect; the received fields are in the record details', async () => {
    answerWithRelease(
      [
        wireRow({ censored: true, qualifier: '<', detection_limit: 0.05, value: 0.05 }),
        wireRow({ censored: true, qualifier: null, detection_limit: 0.2, value: 0.2 }),
        wireRow({ value: 3, detection_limit: '  ' }),
      ],
      [],
    );
    renderRight();
    const table = await screen.findByRole('table');
    const results = within(table).getAllByTestId('matrix-map-row-result').map((n) => n.textContent);
    expect(results).toEqual(['<0.05', 'Check result', '3']);
    fireEvent.click(within(table).getByRole('button', { name: /^Details for row 1: / }));
    const region = screen.getByTestId('matrix-map-measurements-record-detail');
    expect(within(region).getByTestId('matrix-map-record-detection-limit')).toHaveTextContent('0.05');
    expect(within(region).getByTestId('matrix-map-record-value')).toHaveTextContent('0.05');
    expect(region).toHaveTextContent('Censored (below the detection limit)');
  });

  it('mixed selection: same-title sources stay separate and each affected row keeps its own source and cue', async () => {
    answerWithRelease(
      [
        wireRow(),
        wireRow({ sample_id: 'sample-b', source_dra_id: 'dra-open', source_dra_title: 'Shared Title', source_dra_citation: 'Synthetic citation B', medium: 'water' }),
      ],
      [HELD_S3],
    );
    renderRight();
    const table = await screen.findByRole('table');
    const summary = screen.getByTestId('matrix-map-measurement-source-summary');
    const entries = within(summary).getAllByTestId('matrix-map-source-entry');
    expect(entries).toHaveLength(2);
    expect(within(entries[0]).getAllByTestId('matrix-map-source-badge').map((b) => b.textContent)).toContain('On hold');
    expect(within(entries[1]).getAllByTestId('matrix-map-source-badge').map((b) => b.textContent)).toEqual([NO_RELEASE_CONTROL_LABEL]);
    expect(entries[1]).toHaveTextContent('same title as Source 1; a different source');
    // Medium and Source vary -> explicit columns, and no "same for every row" claim.
    expect(within(table).getByRole('columnheader', { name: 'Medium' })).toBeInTheDocument();
    expect(within(table).getByRole('columnheader', { name: 'Source' })).toBeInTheDocument();
    expect(summary.textContent).not.toContain('same for every row');
    const [held, open] = within(table).getAllByRole('row').slice(1);
    expect(within(held).getByText('Source 1: Shared Title')).toBeInTheDocument();
    expect(within(open).getByText('Source 2: Shared Title')).toBeInTheDocument();
    expect(within(held).getByTestId('matrix-map-row-release-cue')).toHaveTextContent('On hold; Excluded from statistics');
    expect(within(open).queryByTestId('matrix-map-row-release-cue')).not.toBeInTheDocument();
  });

  it('member view of the same selection (no release-controlled source visible): attribution only', async () => {
    answerWithRelease([wireRow({ source_dra_id: 'dra-public', source_dra_title: 'Public Title' })], []);
    renderRight();
    const table = await screen.findByRole('table');
    expect(within(table).queryByTestId('matrix-map-row-release-cue')).not.toBeInTheDocument();
    const summary = screen.getByTestId('matrix-map-measurement-source-summary');
    expect(summary).toHaveTextContent('Public Title');
    expect(summary.textContent).not.toMatch(/release|held|excluded from statistics|caveat/i);
  });

  it('deployment without release control (baseline): summary carries attribution only', async () => {
    useMatrixMapReleaseControlStore.setState({ status: 'missing', draStatus: 'missing', unlocatedStatus: 'missing' });
    rpcMock.mockImplementation(async (fn: string) =>
      fn === 'fetch_measurements_with_release_state'
        ? { data: null, error: { code: 'PGRST202', message: 'Could not find the function' } }
        : { data: [wireRow({ source_dra_id: 'dra-plain', source_dra_title: 'Plain Title' }), wireRow({ source_dra_id: null, source_dra_title: null })], error: null },
    );
    renderRight();
    await screen.findByRole('table');
    const summary = screen.getByTestId('matrix-map-measurement-source-summary');
    expect(within(summary).getAllByTestId('matrix-map-source-entry')).toHaveLength(2);
    expect(summary).toHaveTextContent('Plain Title');
    expect(summary).toHaveTextContent(NO_SOURCE_LABEL);
    expect(summary.textContent).not.toMatch(/release|held|excluded from statistics|caveat|not known/i);
    expect(within(summary).queryByTestId('matrix-map-source-caveat')).not.toBeInTheDocument();
  });

  it('coverage: a source on this page without a title says so, not "not shown on this page"', () => {
    const items = coverageSourceItems(
      [{ source_dra_id: 'dra-1' }],
      [{ source_dra_id: 'dra-1', source_dra_title: null }],
    );
    expect(items[0].titleNote).toBeUndefined();
    render(
      <MatrixMapSourceSummary scope="coverage" testId="cov1" heading="Sources in this view" scopeText="s" items={items} release={{ status: 'ok', byDraId: {} }} />,
    );
    const entry = within(screen.getByTestId('cov1')).getByTestId('matrix-map-source-entry');
    expect(within(entry).getByTestId('matrix-map-source-name')).toHaveTextContent('Source 1');
    expect(entry).toHaveTextContent('title not provided in this response');
    expect(entry.textContent).not.toContain(COVERAGE_TITLE_NOT_ON_PAGE);
  });

  it('coverage summary: a source whose title is only off-page reads "Source N", never "Untitled"', () => {
    const items = coverageSourceItems(
      [{ source_dra_id: 'dra-1' }, { source_dra_id: 'dra-2' }],
      [{ source_dra_id: 'dra-1', source_dra_title: 'On this page' }],
    );
    render(
      <MatrixMapSourceSummary scope="coverage" testId="cov" heading="Sources in this view" scopeText="s" items={items} release={{ status: 'ok', byDraId: {} }} />,
    );
    const entries = within(screen.getByTestId('cov')).getAllByTestId('matrix-map-source-entry');
    expect(entries[1]).toHaveTextContent('Source 2');
    expect(entries[1]).toHaveTextContent(COVERAGE_TITLE_NOT_ON_PAGE);
    expect(entries[1].textContent).not.toContain('Untitled');
    expect(entries[1].textContent).not.toContain('dra-2');
  });

  it('release state unknown: summary and rows say unknown, never "no release control"', async () => {
    useMatrixMapReleaseControlStore.getState().setReleaseControl({});
    rpcMock.mockImplementation(async (fn: string) =>
      fn === 'fetch_measurements_with_release_state'
        ? { data: null, error: { code: 'PGRST202', message: 'Could not find the function' } }
        : { data: [wireRow()], error: null },
    );
    renderRight();
    const table = await screen.findByRole('table');
    const summary = screen.getByTestId('matrix-map-measurement-source-summary');
    expect(within(summary).getAllByText(RELEASE_UNKNOWN_LABEL).length).toBeGreaterThan(0);
    expect(within(summary).queryByText(NO_RELEASE_CONTROL_LABEL)).not.toBeInTheDocument();
    expect(within(table).getByTestId('matrix-map-row-release-cue').textContent).toBe('Release state unknown');
  });

  it('release state pending: summary says checking, not unrestricted', async () => {
    rpcMock.mockImplementation(async (fn: string) =>
      fn === 'fetch_measurements_for_samples'
        ? { data: [wireRow()], error: null }
        : { data: null, error: { code: 'XX000', message: 'unexpected call' } },
    );
    renderRight();
    await screen.findByRole('table');
    const summary = screen.getByTestId('matrix-map-measurement-source-summary');
    expect(within(summary).getAllByText(RELEASE_PENDING_LABEL).length).toBeGreaterThan(0);
    expect(within(summary).queryByText(NO_RELEASE_CONTROL_LABEL)).not.toBeInTheDocument();
  });

  it('no matching rows: no source summary and the existing empty message', async () => {
    answerWithRelease([wireRow()], [HELD_S3]);
    renderRight();
    await screen.findByRole('table');
    act(() => {
      useMatrixMapFilterStore.getState().setFilterState({ substance_ids: ['22222222-2222-4222-8222-222222222222'] });
    });
    expect(screen.getByText('No measurements match the current filters.')).toBeInTheDocument();
    expect(screen.queryByTestId('matrix-map-measurement-source-summary')).not.toBeInTheDocument();
  });

  it('summary counts all filtered rows before pagination; badges are stable across pages and refresh on filter change', async () => {
    const rows = [
      ...Array.from({ length: 150 }, (_, i) => wireRow({ value: i + 1 })),
      ...Array.from({ length: 10 }, (_, i) => wireRow({ sample_id: 'sample-b', source_dra_id: 'dra-open', source_dra_title: 'Other Title', substance_id: '33333333-3333-4333-8333-333333333333', substance_display_name: 'Zinc', value: i + 1 })),
    ];
    answerWithRelease(rows, [HELD_S3]);
    renderRight();
    await screen.findByRole('table');
    const summary = () => screen.getByTestId('matrix-map-measurement-source-summary');
    expect(summary()).toHaveTextContent('For the 160 filtered measurement rows across all pages.');
    expect(within(summary()).getAllByTestId('matrix-map-source-entry')).toHaveLength(2);
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument();
    // Page 2 holds rows of both sources; the summary is unchanged and the ordinals keep their meaning.
    expect(summary()).toHaveTextContent('For the 160 filtered measurement rows across all pages.');
    expect(within(screen.getByRole('table')).getAllByText('Source 2: Other Title')).toHaveLength(10);
    act(() => {
      useMatrixMapFilterStore.getState().setFilterState({ substance_ids: ['33333333-3333-4333-8333-333333333333'] });
    });
    await waitFor(() => expect(summary()).toHaveTextContent('For the 10 filtered measurement rows across all pages.'));
    const entries = within(summary()).getAllByTestId('matrix-map-source-entry');
    expect(entries).toHaveLength(1);
    expect(entries[0]).toHaveTextContent('Other Title');
  });
});

describe('Statistics: classification and eligibility shown together, no new math', () => {
  beforeEach(() => {
    rpcMock.mockReset();
    resetStores();
  });

  function seed(rows: ReturnType<typeof wireRow>[], dras: Record<string, unknown>) {
    const key = 'sample-a|sample-b';
    useMatrixMapReleaseControlStore.getState().setReleaseControl(dras as never);
    useMatrixMapMeasurementStore.getState().setRows(
      key,
      rows.map((r) => ({ ...(r as Record<string, unknown>), sample_display_name: String(r.sample_station_id), date_precision: 'exact' })) as never,
      { status: 'ok', byDraId: dras as never },
    );
  }

  it('held S3 source with unclassified samples: every displayed row excluded, nothing computed', () => {
    seed(Array.from({ length: 12 }, (_, i) => wireRow({ value: i + 1 })), { 'dra-held': HELD_S3 });
    render(<MatrixMapStatsShell />);
    expect(screen.getByTestId('matrix-map-stats-s3-exclusion')).toHaveTextContent('Displayed rows: 12. Eligible rows: 0. Excluded rows: 12.');
    expect(screen.queryByTestId('matrix-map-stats-buckets')).not.toBeInTheDocument();
    expect(screen.queryByTestId('matrix-map-stats-eligibility')).not.toBeInTheDocument();
  });

  it('mixed selection: eligible rows keep valid statistics next to the exclusion disclosure', () => {
    seed(
      [
        wireRow({ value: 1 }),
        wireRow({ source_dra_id: 'dra-open', value: 2 }),
        wireRow({ source_dra_id: 'dra-open', value: 3 }),
      ],
      { 'dra-held': HELD_S3 },
    );
    render(<MatrixMapStatsShell />);
    expect(screen.getByTestId('matrix-map-stats-s3-exclusion')).toHaveTextContent('Displayed rows: 3. Eligible rows: 2. Excluded rows: 1.');
    expect(screen.getByTestId('matrix-map-stats-buckets')).toBeInTheDocument();
    expect(screen.getByText('Sample size (n)').nextSibling?.textContent).toBe('2');
  });

  it('release-controlled but statistics-authorized (S1): counts are stated, nothing excluded', () => {
    seed([wireRow({ value: 1 }), wireRow({ value: 2 })], {
      'dra-held': { ...HELD_S3, statistics_mode: 'S1' },
    });
    render(<MatrixMapStatsShell />);
    expect(screen.getByTestId('matrix-map-stats-eligibility')).toHaveTextContent('Displayed rows: 2. Eligible rows: 2. Excluded rows: 0.');
    expect(screen.queryByTestId('matrix-map-stats-s3-exclusion')).not.toBeInTheDocument();
  });

  it('no release-controlled source: statistics panel unchanged (no eligibility line)', () => {
    seed([wireRow({ source_dra_id: 'dra-open', value: 1 }), wireRow({ source_dra_id: 'dra-open', value: 2 })], {});
    render(<MatrixMapStatsShell />);
    expect(screen.queryByTestId('matrix-map-stats-eligibility')).not.toBeInTheDocument();
    expect(screen.queryByTestId('matrix-map-stats-s3-exclusion')).not.toBeInTheDocument();
    expect(screen.getByTestId('matrix-map-stats-buckets')).toBeInTheDocument();
  });
});
