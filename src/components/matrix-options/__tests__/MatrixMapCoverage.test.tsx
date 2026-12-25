// N1 coverage: Measurements/Coverage switch, Coverage view strings and states, filters isolation,
// freshness, hint, stats guard. Synthetic fixtures only. Plain ASCII only.

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { MatrixMapData } from '@/app/(dashboard)/matrix-map/types';
import { useMatrixMapFilterStore, DEFAULT_MATRIX_MAP_FILTER_STATE } from '@/stores/matrix-map/filterStore';
import { useMatrixMapSelectionStore } from '@/stores/matrix-map/selectionStore';
import { useMatrixMapMeasurementStore } from '@/stores/matrix-map/measurementStore';
import { useMatrixMapReleaseControlStore } from '@/stores/matrix-map/releaseControlStore';
import { useMatrixMapCoverageStore } from '@/stores/matrix-map/coverageStore';
import { MatrixMapRightPanel } from '../MatrixMapRightPanel';
import { MatrixMapStatsShell } from '../MatrixMapStatsShell';
import { MatrixMapSelectionStats } from '../MatrixMapSelectionStats';
import { COVERAGE_EXPORT_CAP_TEXT, COVERAGE_EXPORT_NOTE, printedStoredText } from '../MatrixMapCoverageView';
import { normalizeSourcePositionRow } from '@/lib/matrix-map/coverage';
import {
  TABLE_A, counts, lessThanPosition, naPosition, wirePayload, wirePosition,
} from '@/lib/matrix-map/__tests__/coverage-fixtures';

const rpcMock = vi.fn();
vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({ schema: () => ({ rpc: rpcMock }) }),
}));
let mockUserId: string | null = 'user-a';
vi.mock('@/contexts/AuthContext', () => ({
  useOptionalAuthUserId: () => mockUserId,
}));
let mockAdmin = false;
vi.mock('@/lib/admin-utils', () => ({
  checkCurrentUserAdminStatus: vi.fn(() => Promise.resolve(mockAdmin)),
}));

const MAP_DATA: MatrixMapData = {
  visible_samples: [], hidden_sample_count: 0, hidden_dra_count: 0, hidden_dra_ids: [], data_snapshot_version: 'test',
};
const MEASURED_STATUS = 'Measured';
const NA_STATUS = 'Not analyzed (source NA)';
const LT_STATUS = 'Printed less-than (detection-limit meaning not established)';

function measurementRow(over: Record<string, unknown> = {}) {
  return {
    sample_id: 'sample-b', sample_station_id: 'STA-B', sample_event_id: 'event-b', event_date: '2026-01-03',
    measurement_id: 'm-1', medium: 'sediment', substance_id: '11111111-1111-4111-8111-111111111111',
    substance_key: 'k', substance_display_name: 'Synthetic Substance', value: 5, unit: 'mg/kg',
    detection_limit: null, qualifier: null, censored: false, coordinate_quality_tier: 'high',
    classification: 'reference', source_dra_id: 'dra-plain', source_dra_title: 'Plain DRA', ...over,
  };
}

let coverageReply: (args: Record<string, unknown>) => unknown;
let coverageCalls: Array<Record<string, unknown>>;

function wireRpc(measurements: unknown[] = [measurementRow()]) {
  rpcMock.mockImplementation(async (fn: string, args: Record<string, unknown>) => {
    if (fn === 'fetch_coverage_with_release_state_v2') {
      coverageCalls.push(args);
      return coverageReply(args);
    }
    if (fn === 'fetch_measurements_with_release_state') {
      return { data: { rows: measurements, release_controlled_dras: [] }, error: null };
    }
    return { data: measurements, error: null };
  });
}

function renderPanel() {
  return render(
    <MatrixMapRightPanel initialMapData={MAP_DATA} substanceKey="copper" isFocused={false} onToggleFocus={vi.fn()} />,
  );
}

function select(ids: string[]) {
  act(() => {
    useMatrixMapSelectionStore.setState({
      selectedSampleId: ids[0] ?? null, selectedSampleIds: ids, panRequestedSampleId: null, panRequestSeq: 0,
    });
  });
}

async function openCoverage() {
  const button = await screen.findByRole('button', { name: 'Coverage' });
  fireEvent.click(button);
  return screen.findByTestId('matrix-map-coverage-view');
}

/** Coverage filters start collapsed (one toolbar row); open them before using a chip or facet. */
function openCoverageFilters(view: HTMLElement) {
  const toggle = within(view).getByTestId('matrix-map-coverage-filters-toggle');
  if (toggle.getAttribute('aria-expanded') !== 'true') fireEvent.click(toggle);
}

describe('N1 coverage in the right panel', () => {
  beforeEach(() => {
    rpcMock.mockReset();
    coverageCalls = [];
    coverageReply = () => ({ data: wirePayload(), error: null });
    mockUserId = 'user-a';
    mockAdmin = false;
    useMatrixMapSelectionStore.setState({ selectedSampleId: null, selectedSampleIds: [], panRequestedSampleId: null, panRequestSeq: 0 });
    useMatrixMapFilterStore.getState().resetFilters();
    useMatrixMapMeasurementStore.getState().clear();
    useMatrixMapCoverageStore.getState().clear();
    useMatrixMapReleaseControlStore.getState().reset();
    useMatrixMapReleaseControlStore.setState({ status: 'ready', settledSeq: 1, draStatus: 'ok' });
    wireRpc();
  });

  it('absent: the switch is not rendered and the panel behaves as today', async () => {
    coverageReply = () => ({ data: null, error: { code: 'PGRST202', message: 'Could not find the function' } });
    renderPanel();
    select(['sample-a']);
    await waitFor(() => expect(coverageCalls).toHaveLength(1));
    await screen.findByTestId('matrix-map-measurement-table-scroll');
    await waitFor(() => expect(useMatrixMapCoverageStore.getState().availability).toBe('absent'));
    expect(screen.queryByTestId('matrix-map-view-switch')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Coverage' })).toBeNull();
    expect(screen.queryByTestId('matrix-map-coverage-hint')).toBeNull();
    expect(screen.getByRole('button', { name: /Map & Data Filters/ })).toBeInTheDocument();
  });

  it('does not fetch coverage while the release store is idle or loading, and never with no selection', async () => {
    useMatrixMapReleaseControlStore.setState({ status: 'loading' });
    renderPanel();
    select(['sample-a']);
    await act(async () => { await Promise.resolve(); });
    expect(coverageCalls).toHaveLength(0);
    act(() => { useMatrixMapReleaseControlStore.setState({ status: 'idle' }); });
    expect(coverageCalls).toHaveLength(0);
    act(() => { useMatrixMapReleaseControlStore.setState({ status: 'ready', settledSeq: 2 }); });
    await waitFor(() => expect(coverageCalls).toHaveLength(1));
    select([]);
    await act(async () => { await Promise.resolve(); });
    expect(coverageCalls).toHaveLength(1);
  });

  it('shows the switch after a successful call; Coverage renders columns, statuses and Printed / stored text', async () => {
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    // One source in the response: no Source column; no Release notes column (stated once instead).
    expect(within(view).getAllByRole('columnheader').map((h) => h.textContent)).toEqual([
      'Sample', 'Date', 'Analyte (as printed)', 'Catalog substance', 'Status', 'Printed / stored', 'Details',
    ]);
    const rows = within(view).getAllByRole('row').slice(1);
    expect(rows).toHaveLength(3);
    expect(within(rows[0]).getByText(MEASURED_STATUS)).toBeInTheDocument();
    expect(within(rows[0]).getByText('0.14; stored 0.14 mg/kg')).toBeInTheDocument();
    expect(within(rows[0]).getByText('Analyte One (catalog)')).toBeInTheDocument();
    expect(within(rows[1]).getByText(NA_STATUS)).toBeInTheDocument();
    expect(within(rows[1]).getByText('NA')).toBeInTheDocument();
    expect(within(rows[1]).getByText('No catalog binding for this record')).toBeInTheDocument();
    expect(within(rows[2]).getByText(LT_STATUS)).toBeInTheDocument();
    expect(within(rows[2]).getByText('<0.050 mg/kg (printed)')).toBeInTheDocument();
    // Release state from the SAME snapshot (payload.release_controlled_dras). One source -> the
    // restriction is stated once for all records; rows carry no repeated cue and no caveat text.
    const summary = within(view).getByTestId('matrix-map-coverage-source-summary');
    expect(within(view).getByTestId('matrix-map-coverage-source-summary-notes')).toHaveTextContent(
      'All recorded positions in this selection: On hold; Excluded from statistics.',
    );
    expect(within(rows[0]).queryByTestId('matrix-map-coverage-row-release-cue')).toBeNull();
    expect(within(rows[0]).queryByText(/Synthetic caveat/)).not.toBeInTheDocument();
    expect(within(summary).getByTestId('matrix-map-source-caveat').textContent).toBe('Synthetic caveat');
  });

  it('summary uses the UNFILTERED counts with the exact wording; per-DRA counts only when more than one DRA', async () => {
    coverageReply = () => ({
      data: wirePayload({
        filtered_total: 1,
        counts_by_kind: { filtered: counts(1, 0, 0), unfiltered: counts(4, 5, 6) },
        counts_by_dra: [
          { source_dra_id: 'dra-syn-1', ...counts(1, 2, 3) },
          { source_dra_id: 'dra-syn-2', ...counts(3, 3, 3) },
        ],
      }),
      error: null,
    });
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    // Unfiltered selection totals by kind (filters inactive here, so no filtered-match statement).
    expect(within(view).getByTestId('matrix-map-coverage-summary')).toHaveTextContent(
      'Selection: 15 recorded source positions (4 measured, 5 not analyzed, 6 printed less-than).',
    );
    expect(within(view).getByTestId('matrix-map-coverage-source-summary-warnings')).toHaveTextContent(
      'Coverage may be incomplete; a missing result is not proof the analyte is absent.',
    );
    expect(within(view).getByTestId('matrix-map-coverage-source-summary-notes')).toHaveTextContent(
      'Only sources whose table positions were recorded appear here; for other sources a missing analyte is unknown. Source positions not yet loaded (pending or deferred) are not shown.',
    );
    expect(within(view).getByTestId('matrix-map-coverage-per-dra')).toBeInTheDocument();
    // A source whose title is not on the current page is labelled as such, never by its internal id.
    expect(within(view).getByText(/Source 2 \(title not shown on this page\): 3 measured/)).toBeInTheDocument();
    expect(within(view).queryByText(/dra-syn-2/)).not.toBeInTheDocument();
  });

  it('row Details opens the record details region: printed fields as printed and the complete caveat', async () => {
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    const rows = within(view).getAllByRole('row').slice(1);
    const button = within(rows[2]).getByTestId('matrix-map-coverage-row-details');
    expect(button).toHaveAttribute('aria-expanded', 'false');
    const region = document.getElementById(button.getAttribute('aria-controls')!)!;
    expect(region).not.toBeVisible();
    button.focus();
    fireEvent.click(button);
    expect(button).toHaveAttribute('aria-expanded', 'true');
    expect(region).toBeVisible();
    expect(document.activeElement?.id).toBe('matrix-map-coverage-record-detail-heading');
    // Controls painted under the open details are inert in Coverage too (including the view switch).
    expect(within(view).getByTestId('matrix-map-coverage-source-summary').hasAttribute('inert')).toBe(true);
    expect(screen.getByTestId('matrix-map-view-switch').hasAttribute('inert')).toBe(true);
    expect(screen.getByTestId('matrix-map-coverage-table-block').hasAttribute('inert')).toBe(true);
    // The printed less-than text is shown exactly as printed (not reformatted as a measurement).
    expect(within(region).getByTestId('matrix-map-coverage-record-printed').textContent).toBe('<0.050');
    expect(region).toHaveTextContent('0.050 (as printed; detection-limit meaning not established)');
    expect(within(region).getByTestId('matrix-map-coverage-record-caveat-text').textContent).toBe('Synthetic caveat');
    expect(region).toHaveTextContent('Citation: not included in coverage records.');
    fireEvent.click(within(region).getByRole('button', { name: 'Close record details' }));
    expect(region).not.toBeVisible();
    expect(document.activeElement).toBe(button);
  });

  it('open record details survive a release reload: focus stays, the area shows refreshing, then the current record', async () => {
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    const button = within(within(view).getAllByRole('row').slice(1)[2]).getByTestId('matrix-map-coverage-row-details');
    fireEvent.click(button);
    const heading = document.getElementById('matrix-map-coverage-record-detail-heading')!;
    expect(document.activeElement).toBe(heading);
    let release: (v: unknown) => void = () => {};
    coverageReply = () => new Promise((resolve) => { release = resolve; });
    act(() => { useMatrixMapReleaseControlStore.setState({ status: 'loading' }); });
    act(() => { useMatrixMapReleaseControlStore.setState({ status: 'ready', settledSeq: 5 }); });
    const region = screen.getByTestId('matrix-map-coverage-record-detail');
    await waitFor(() => expect(within(region).getByTestId('matrix-map-coverage-record-refreshing')).toBeInTheDocument());
    expect(region).toBeVisible();
    expect(document.activeElement).toBe(heading);
    await act(async () => release({ data: wirePayload(), error: null }));
    await waitFor(() => expect(within(region).getByTestId('matrix-map-coverage-record-printed').textContent).toBe('<0.050'));
    expect(document.activeElement).toBe(heading);
    // The region lives in the workbench body's first-child slot; closing removes inert everywhere.
    expect(screen.getByTestId('matrix-map-coverage-record-slot').contains(region)).toBe(true);
    fireEvent.click(within(region).getByRole('button', { name: 'Close record details' }));
    expect(within(screen.getByTestId('matrix-map-coverage-view')).getByTestId('matrix-map-coverage-source-summary').hasAttribute('inert')).toBe(false);
    expect(screen.getByTestId('matrix-map-view-switch').hasAttribute('inert')).toBe(false);
    expect(screen.getByTestId('matrix-map-coverage-table-block').hasAttribute('inert')).toBe(false);
  });

  it('a binding without a catalog name never shows the internal key (cell and details)', async () => {
    coverageReply = () => ({
      data: wirePayload({ positions: [wirePosition({ substance_display_name: null, substance_key: 'synthetic_key' }), naPosition(), lessThanPosition()] }),
      error: null,
    });
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    const row = within(view).getAllByRole('row').slice(1)[0];
    expect(within(row).getByText('Catalog name not provided')).toBeInTheDocument();
    expect(view.textContent).not.toContain('synthetic_key');
    fireEvent.click(within(row).getByTestId('matrix-map-coverage-row-details'));
    const region = screen.getByTestId('matrix-map-coverage-record-detail');
    expect(region).toHaveTextContent('Catalog name not provided');
    expect(region.textContent).not.toContain('synthetic_key');
  });

  it('a received blank title reaches the Coverage summary as a received blank', async () => {
    coverageReply = () => ({
      data: wirePayload({ positions: [wirePosition({ source_dra_title: '' }), naPosition({ source_dra_title: '' }), lessThanPosition({ source_dra_title: '' })] }),
      error: null,
    });
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    const summary = within(view).getByTestId('matrix-map-coverage-source-summary');
    expect(within(summary).getByTestId('matrix-map-source-name')).toHaveTextContent(/^Source 1$/);
    expect(within(summary).getByTestId('matrix-map-source-original-title')).toHaveTextContent('Blank (an empty title was received)');
    expect(summary).toHaveTextContent('the title received is blank');
  });

  it('a coverage refresh that drops the open record, then a later refresh that restores it, never reopens it', async () => {
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    fireEvent.click(within(within(view).getAllByRole('row').slice(1)[2]).getByTestId('matrix-map-coverage-row-details'));
    const region = screen.getByTestId('matrix-map-coverage-record-detail');
    expect(region).toBeVisible();
    coverageReply = () => ({ data: wirePayload({ positions: [wirePosition(), naPosition()], filtered_total: 2 }), error: null });
    act(() => { useMatrixMapReleaseControlStore.setState({ status: 'loading' }); });
    act(() => { useMatrixMapReleaseControlStore.setState({ status: 'ready', settledSeq: 7 }); });
    await waitFor(() => expect(within(screen.getByTestId('matrix-map-coverage-view')).getAllByRole('row').slice(1)).toHaveLength(2));
    expect(region).not.toBeVisible();
    coverageReply = () => ({ data: wirePayload(), error: null });
    act(() => { useMatrixMapReleaseControlStore.setState({ status: 'loading' }); });
    act(() => { useMatrixMapReleaseControlStore.setState({ status: 'ready', settledSeq: 8 }); });
    await waitFor(() => expect(within(screen.getByTestId('matrix-map-coverage-view')).getAllByRole('row').slice(1)).toHaveLength(3));
    expect(region).not.toBeVisible();
  });

  it('single DRA: no per-DRA list', async () => {
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    expect(within(view).queryByTestId('matrix-map-coverage-per-dra')).toBeNull();
  });

  it('empty state, error state and over-cap state', async () => {
    coverageReply = () => ({
      data: wirePayload({ positions: [], filtered_total: 0, counts_by_kind: { filtered: counts(), unfiltered: counts() }, counts_by_dra: [], column_facets: [], samples_with_positions: [] }),
      error: null,
    });
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    expect(within(view).getByText('No recorded source positions for this selection.')).toBeInTheDocument();
    expect(within(view).queryByText('Coverage records unavailable')).toBeNull();
  });

  it('error: "Coverage records unavailable", never "No recorded source positions"', async () => {
    renderPanel();
    select(['sample-a']);
    await openCoverage();
    coverageReply = () => ({ data: null, error: { code: '22023', message: 'bad' } });
    select(['sample-c']);
    expect(await screen.findByText('Coverage records unavailable')).toBeInTheDocument();
    expect(screen.queryByText('No recorded source positions for this selection.')).toBeNull();
  });

  it('over 5000 selected ids: client pre-check message, no call', async () => {
    renderPanel();
    select(['sample-a']);
    await openCoverage();
    const before = coverageCalls.length;
    const ids = Array.from({ length: 5001 }, (_, i) => `sample-${i}`);
    select(ids);
    expect(await screen.findByText('Coverage records unavailable for more than 5000 samples')).toBeInTheDocument();
    expect(coverageCalls.length).toBe(before);
    // availability is 'present' (an earlier call succeeded), so the switch stays
    expect(screen.getByTestId('matrix-map-view-switch')).toBeInTheDocument();
  });

  it('absent, then over 5000 selected ids: the switch never appears', async () => {
    coverageReply = () => ({ data: null, error: { code: 'PGRST202', message: 'Could not find the function' } });
    renderPanel();
    select(['sample-a']);
    await waitFor(() => expect(useMatrixMapCoverageStore.getState().availability).toBe('absent'));
    const before = coverageCalls.length;
    select(Array.from({ length: 5001 }, (_, i) => `sample-${i}`));
    await act(async () => { await Promise.resolve(); });
    expect(useMatrixMapCoverageStore.getState().status).not.toBe('overcap');
    expect(screen.queryByTestId('matrix-map-view-switch')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Coverage' })).toBeNull();
    expect(coverageCalls.length).toBe(before);
  });

  it('unknown availability + over 5000 selected ids: no call and no switch', async () => {
    renderPanel();
    select(Array.from({ length: 5001 }, (_, i) => `sample-${i}`));
    await waitFor(() => expect(useMatrixMapCoverageStore.getState().status).toBe('overcap'));
    expect(useMatrixMapCoverageStore.getState().availability).toBe('unknown');
    expect(screen.queryByTestId('matrix-map-view-switch')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Coverage' })).toBeNull();
    expect(coverageCalls).toHaveLength(0);
  });

  it('unavailable: Retry re-issues the request with a new generation and recovers', async () => {
    renderPanel();
    select(['sample-a']);
    await openCoverage();
    coverageReply = () => ({ data: null, error: { code: '22023', message: 'bad' } });
    select(['sample-c']);
    expect(await screen.findByText('Coverage records unavailable')).toBeInTheDocument();
    const callsBefore = coverageCalls.length;
    coverageReply = () => ({ data: wirePayload(), error: null });
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(coverageCalls.length).toBe(callsBefore + 1));
    expect(await screen.findByText('Analyte One (catalog)')).toBeInTheDocument();
    expect(screen.queryByText('Coverage records unavailable')).toBeNull();
  });

  it('a page past the end of the filtered records restarts at page 1 (never "Page N of M" over an empty table)', async () => {
    let shrunk = false;
    coverageReply = (args) => {
      if ((args.p_offset as number) >= 100) {
        shrunk = true;
        return { data: wirePayload({ positions: [], filtered_total: 50 }), error: null };
      }
      return { data: wirePayload({ filtered_total: shrunk ? 50 : 250 }), error: null };
    };
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    fireEvent.click(within(view).getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(coverageCalls.some((c) => c.p_offset === 100)).toBe(true));
    await waitFor(() => expect(useMatrixMapCoverageStore.getState().page).toBe(0));
    const page = await screen.findByTestId('matrix-map-coverage-page');
    expect(page).toHaveTextContent('Page 1 of 1');
    expect(screen.getAllByRole('row').length).toBeGreaterThan(1);
  });

  it('Retry on a deep page after the totals shrank restarts at page 1 (no same-scope baseline exists)', async () => {
    // Retry drops the held failure AND the baseline, so only the past-end rule can restart here.
    let mode: 'big' | 'fail' | 'small' = 'big';
    coverageReply = (args) => {
      if (mode === 'fail') return { data: null, error: { code: '22023', message: 'bad' } };
      if (mode === 'small') {
        return { data: wirePayload({ positions: (args.p_offset as number) >= 100 ? [] : [wirePosition()], filtered_total: 50 }), error: null };
      }
      return { data: wirePayload({ filtered_total: 250 }), error: null };
    };
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    mode = 'fail';
    fireEvent.click(within(view).getByRole('button', { name: 'Next' }));
    expect(await screen.findByText('Coverage records unavailable')).toBeInTheDocument();
    expect(useMatrixMapCoverageStore.getState().page).toBe(1);
    mode = 'small';
    const callsBefore = coverageCalls.length;
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(coverageCalls.slice(callsBefore).some((c) => c.p_offset === 100)).toBe(true));
    await waitFor(() => expect(coverageCalls.at(-1)).toMatchObject({ p_offset: 0 }));
    expect(useMatrixMapCoverageStore.getState().page).toBe(0);
    expect(await screen.findByTestId('matrix-map-coverage-page')).toHaveTextContent('Page 1 of 1');
    expect(screen.getAllByRole('row').length).toBeGreaterThan(1);
  });

  it('Coverage mode hides the measurement-filter "hidden selections" box', async () => {
    wireRpc([measurementRow({ sample_id: 'sample-b', classification: 'reference' })]);
    act(() => { useMatrixMapFilterStore.getState().setFilterState({ classification: 'impacted' }); });
    renderPanel();
    select(['sample-b']);
    expect(await screen.findByText(/outside the active filters/)).toBeInTheDocument();
    await openCoverage();
    expect(screen.queryByText(/outside the active filters/)).toBeNull();
    expect(screen.queryByRole('button', { name: /Clear hidden selections/ })).toBeNull();
  });

  it('export refused (409): shows the refusal reason to the admin', async () => {
    mockAdmin = true;
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ error: 'coverage_changed_during_export' }), { status: 409 }));
    vi.stubGlobal('fetch', fetchMock);
    try {
      renderPanel();
      select(['sample-a']);
      const view = await openCoverage();
      fireEvent.click(await within(view).findByRole('button', { name: 'Export coverage CSV' }));
      expect(await screen.findByText('Coverage export refused: the data changed while exporting; try again.')).toBeInTheDocument();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('Coverage mode hides measurement writers; matchingSampleIds stays live; coverage filters never touch the shared filter store', async () => {
    mockAdmin = true;
    renderPanel();
    select(['sample-a']);
    expect(await screen.findByRole('button', { name: 'Export current view as CSV' })).toBeInTheDocument();
    const view = await openCoverage();
    expect(screen.queryByRole('button', { name: /Map & Data Filters/ })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Export current view as CSV' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Export coverage CSV' })).toBeInTheDocument();

    const sharedBefore = JSON.stringify(useMatrixMapFilterStore.getState().filterState);
    openCoverageFilters(view);
    fireEvent.click(within(view).getByRole('button', { name: 'Not analyzed' }));
    await waitFor(() => expect(coverageCalls.at(-1)).toMatchObject({ p_kinds: ['NOT_ANALYZED'], p_offset: 0 }));
    const refreshed = await screen.findByTestId('matrix-map-coverage-view');
    // The filters stay open across the reload, with the active filter named on the toggle.
    expect(within(refreshed).getByTestId('matrix-map-coverage-filters-toggle')).toHaveAttribute('aria-expanded', 'true');
    expect(within(refreshed).getByTestId('matrix-map-coverage-filters-active')).toHaveTextContent('(Active: Not analyzed)');
    fireEvent.click(within(refreshed).getByRole('checkbox', { name: /Analyte One/ }));
    await waitFor(() => expect(coverageCalls.at(-1)).toMatchObject({ p_columns: [`${TABLE_A}|s8:col:3`] }));
    expect(JSON.stringify(useMatrixMapFilterStore.getState().filterState)).toBe(sharedBefore);
    expect(JSON.stringify(useMatrixMapFilterStore.getState().filterState)).toBe(JSON.stringify(DEFAULT_MATRIX_MAP_FILTER_STATE));

    // a selection change while in Coverage updates matchingSampleIds as today
    await waitFor(() => expect(useMatrixMapFilterStore.getState().matchingSampleIdsReady).toBe(true));
    expect(useMatrixMapFilterStore.getState().matchingSampleIds).toEqual(['sample-b']);
    select(['sample-a', 'sample-z']);
    await waitFor(() => expect(coverageCalls.at(-1)?.p_sample_ids).toEqual(['sample-a', 'sample-z']));
    await waitFor(() => expect(useMatrixMapFilterStore.getState().matchingSampleIdsReady).toBe(true));
    expect(useMatrixMapFilterStore.getState().matchingSampleIds).toEqual(['sample-b']);
  });

  it('Analyte column list: one entry per source column, printed label with "bound records" brackets', async () => {
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    openCoverageFilters(view);
    const boxes = within(view).getAllByRole('checkbox');
    expect(boxes).toHaveLength(2);
    const list = within(within(view).getByRole('group', { name: 'Analytes' }));
    expect(list.getByText('Analyte One [bound records: Analyte One (catalog)]')).toBeInTheDocument();
    expect(list.getByText('Analyte Two')).toBeInTheDocument();
    expect(within(view).queryByRole('listbox')).toBeNull();
  });

  it('Sources and notes: the reader choice survives a Coverage page reload; a view switch starts it collapsed', async () => {
    coverageReply = () => ({ data: wirePayload({ filtered_total: 250 }), error: null });
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    const toggle = () => screen.getByTestId('matrix-map-coverage-source-summary-toggle');
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(toggle());
    fireEvent.click(within(view).getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(within(screen.getByTestId('matrix-map-coverage-view')).getByTestId('matrix-map-coverage-page')).toHaveTextContent('Page 2 of 3'));
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Measurements' }));
    expect(await screen.findByTestId('matrix-map-measurement-source-summary-toggle')).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(screen.getByRole('button', { name: 'Coverage' }));
    await waitFor(() => expect(toggle()).toHaveAttribute('aria-expanded', 'false'));
  });

  it('Measurements admin export sits on the filters row; its error stays visible under that row', async () => {
    mockAdmin = true;
    const fetchMock = vi.fn(async () => new Response('{}', { status: 500 }));
    vi.stubGlobal('fetch', fetchMock);
    try {
      renderPanel();
      select(['sample-a']);
      const button = await screen.findByRole('button', { name: 'Export current view as CSV' });
      const filters = screen.getByRole('button', { name: /Map & Data Filters/ });
      // Same toggle row as the filters disclosure; the filter panel itself is outside that row.
      expect(button.parentElement).toBe(filters.parentElement);
      expect(button.parentElement!.contains(document.getElementById('filter-controls-panel'))).toBe(false);
      await waitFor(() => expect(button).toBeEnabled());
      fireEvent.click(button);
      await waitFor(() => expect(fetchMock).toHaveBeenCalled());
      const error = await screen.findByText(/export failed/i);
      expect(error).toBeVisible();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('admin export sits on the filters row: the export note is its description; the cap stays visible', async () => {
    mockAdmin = true;
    renderPanel();
    select(Array.from({ length: 1001 }, (_, i) => `sample-${i}`));
    const view = await openCoverage();
    const button = await within(view).findByRole('button', { name: 'Export coverage CSV' });
    expect(button).toBeDisabled();
    expect(within(view).getByTestId('matrix-map-coverage-export-cap')).toHaveTextContent(COVERAGE_EXPORT_CAP_TEXT);
    expect(within(view).getByTestId('matrix-map-coverage-export-cap')).toBeVisible();
    // Same toggle row as the coverage filters disclosure; the filter panel is outside that row.
    const toggle = within(view).getByTestId('matrix-map-coverage-filters-toggle');
    expect(button.parentElement).toBe(toggle.parentElement);
    expect(button.parentElement!.contains(document.getElementById(toggle.getAttribute('aria-controls')!))).toBe(false);
    // The export note is always the button's description, and is listed under Sources and notes.
    const description = document.getElementById(button.getAttribute('aria-describedby')!)!;
    expect(description).toHaveTextContent(COVERAGE_EXPORT_NOTE);
    const listed = within(view).getByTestId('matrix-map-coverage-export-note');
    expect(listed).not.toBeVisible();
    fireEvent.click(screen.getByTestId('matrix-map-coverage-source-summary-toggle'));
    expect(listed).toBeVisible();
    expect(listed).toHaveTextContent(COVERAGE_EXPORT_NOTE);
  });

  it('pager follows filtered_total (100 per page) and requests the right offset', async () => {
    coverageReply = () => ({ data: wirePayload({ filtered_total: 250 }), error: null });
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    expect(within(view).getByTestId('matrix-map-coverage-page')).toHaveTextContent('Page 1 of 3');
    fireEvent.click(within(view).getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(coverageCalls.at(-1)).toMatchObject({ p_offset: 100, p_limit: 100 }));
    await waitFor(() => expect(within(screen.getByTestId('matrix-map-coverage-view')).getByTestId('matrix-map-coverage-page')).toHaveTextContent('Page 2 of 3'));
  });

  it('user switch: the PREVIOUS user\'s late answer never renders', async () => {
    const { rerender } = renderPanel();
    select(['sample-a']);
    await openCoverage();
    // user-a asks for a new selection; that request stays pending
    let resolveA!: (v: unknown) => void;
    coverageReply = () => new Promise((resolve) => { resolveA = resolve; }) as never;
    select(['sample-c']);
    await waitFor(() => expect(coverageCalls.at(-1)?.p_sample_ids).toEqual(['sample-c']));
    // switch to user-b (own pending request)
    let resolveB!: (v: unknown) => void;
    coverageReply = () => new Promise((resolve) => { resolveB = resolve; }) as never;
    mockUserId = 'user-b';
    act(() => { useMatrixMapCoverageStore.getState().clear(); });
    rerender(<MatrixMapRightPanel initialMapData={MAP_DATA} substanceKey="copper" isFocused={false} onToggleFocus={vi.fn()} />);
    await waitFor(() => expect(useMatrixMapCoverageStore.getState().key).toContain('user-b'));
    expect(screen.queryByText('Analyte One (catalog)')).toBeNull();
    expect(useMatrixMapCoverageStore.getState().payload).toBeNull();
    // user-a's stale answer resolves now
    await act(async () => {
      resolveA({ data: wirePayload({ positions: [wirePosition({ printed_analyte: 'Late Answer A' })] }), error: null });
    });
    expect(screen.queryByText('Late Answer A')).toBeNull();
    expect(useMatrixMapCoverageStore.getState().payload).toBeNull();
    expect(useMatrixMapCoverageStore.getState().key).toContain('user-b');
    // user-b's own answer is shown, still without user-a's text
    await act(async () => {
      resolveB({ data: wirePayload({ positions: [wirePosition({ printed_analyte: 'Answer B' })] }), error: null });
    });
    expect(await screen.findByText('Answer B')).toBeInTheDocument();
    expect(screen.queryByText('Late Answer A')).toBeNull();
  });

  it('release reload drops coverage rows until the release state settles', async () => {
    renderPanel();
    select(['sample-a']);
    await openCoverage();
    act(() => { useMatrixMapReleaseControlStore.setState({ status: 'loading' }); });
    await waitFor(() => expect(useMatrixMapCoverageStore.getState().payload).toBeNull());
    expect(await screen.findByTestId('matrix-map-coverage-loading')).toBeInTheDocument();
    act(() => { useMatrixMapReleaseControlStore.setState({ status: 'ready', settledSeq: 2 }); });
    expect(await screen.findByText('Analyte One (catalog)')).toBeInTheDocument();
  });
});

describe('Measurements-view hint', () => {
  beforeEach(() => {
    rpcMock.mockReset();
    coverageCalls = [];
    mockUserId = 'user-a';
    mockAdmin = false;
    useMatrixMapSelectionStore.setState({ selectedSampleId: null, selectedSampleIds: [], panRequestedSampleId: null, panRequestSeq: 0 });
    useMatrixMapMeasurementStore.getState().clear();
    useMatrixMapCoverageStore.getState().clear();
    useMatrixMapReleaseControlStore.getState().reset();
    useMatrixMapReleaseControlStore.setState({ status: 'ready', settledSeq: 1, draStatus: 'ok' });
  });

  it('appears only after a successful call, for a sample with positions and no measurements', async () => {
    coverageReply = () => ({ data: wirePayload({ samples_with_positions: ['sample-a'] }), error: null });
    wireRpc([]);
    renderPanel();
    select(['sample-a']);
    expect(await screen.findByTestId('matrix-map-coverage-hint')).toHaveTextContent(
      'This sample has recorded source positions but no measurements; see Coverage.',
    );
  });

  it('is absent when the sample has measurement rows', async () => {
    coverageReply = () => ({ data: wirePayload({ samples_with_positions: ['sample-b'] }), error: null });
    wireRpc([measurementRow({ sample_id: 'sample-b' })]);
    renderPanel();
    select(['sample-b']);
    await screen.findByRole('button', { name: 'Coverage' });
    expect(screen.queryByTestId('matrix-map-coverage-hint')).toBeNull();
  });

  it('is absent on a coverage error (no hint, no switch claim)', async () => {
    coverageReply = () => ({ data: null, error: { code: '500', message: 'boom' } });
    wireRpc([]);
    renderPanel();
    select(['sample-a']);
    await waitFor(() => expect(coverageCalls).toHaveLength(1));
    await waitFor(() => expect(useMatrixMapCoverageStore.getState().status).toBe('unavailable'));
    expect(screen.queryByTestId('matrix-map-coverage-hint')).toBeNull();
  });

  it('is absent while the call is still pending', async () => {
    coverageReply = () => new Promise(() => {}) as never;
    wireRpc([]);
    renderPanel();
    select(['sample-a']);
    await waitFor(() => expect(coverageCalls).toHaveLength(1));
    await screen.findByText('No measurements match the current filters.');
    expect(screen.queryByTestId('matrix-map-coverage-hint')).toBeNull();
  });
});

describe('printedStoredText', () => {
  it('renders qualifier and censoring for a measured position, and never a number for NOT_ANALYZED', () => {
    const measured = normalizeSourcePositionRow(wirePosition({ stored_measurement_qualifier: 'U', stored_measurement_censored: 'true' }));
    expect(printedStoredText(measured)).toBe('0.14; stored 0.14 mg/kg; qualifier U; censored');
    // realistic server shape: censored 'false' is not announced
    const plain = normalizeSourcePositionRow(wirePosition({ stored_measurement_censored: 'false' }));
    expect(printedStoredText(plain)).toBe('0.14; stored 0.14 mg/kg');
    expect(printedStoredText(plain)).not.toMatch(/censored/);
    const na = normalizeSourcePositionRow(naPosition());
    expect(printedStoredText(na)).toBe('NA');
    expect(printedStoredText(na)).not.toMatch(/stored|\d/);
    expect(printedStoredText(normalizeSourcePositionRow(lessThanPosition()))).toBe('<0.050 mg/kg (printed)');
  });
});

describe('statistics guard (two-sided)', () => {
  const measurement = {
    sample_id: 's1', sample_display_name: 'S', sample_station_id: 'S', sample_event_id: null, event_date: null,
    date_precision: 'undated', measurement_id: 'm1', medium: 'sediment', substance_id: 'sub', substance_key: 'k',
    substance_display_name: 'K', value: 1, unit: 'mg/kg', detection_limit: null, qualifier: null, censored: false,
    coordinate_quality_tier: 'high' as const, classification: 'reference' as const, source_dra_id: null,
    source_dra_title: null, source_dra_citation: null,
  };

  beforeEach(() => {
    useMatrixMapReleaseControlStore.getState().reset();
    useMatrixMapReleaseControlStore.setState({ status: 'missing' });
    useMatrixMapSelectionStore.setState({ selectedSampleId: 's1', selectedSampleIds: ['s1'] });
  });

  it('shell: a row carrying position_kind or stored_measurement_* shows "Statistics unavailable"', () => {
    act(() => {
      useMatrixMapMeasurementStore.setState({
        selectedIdKey: 's1', rows: [measurement, { ...measurement, position_kind: 'NOT_ANALYZED' } as never],
        isLoading: false, errorMessage: null, rowsRelease: { status: 'baseline' },
      });
    });
    render(<MatrixMapStatsShell />);
    expect(screen.getByTestId('matrix-map-stats-unavailable')).toHaveTextContent('Statistics unavailable');
    expect(screen.queryByTestId('matrix-map-stats-loading')).toBeNull();
    expect(screen.queryByTestId('matrix-map-stats-empty')).toBeNull();
  });

  it('shell: stored_measurement_value alone also trips the guard', () => {
    act(() => {
      useMatrixMapMeasurementStore.setState({
        selectedIdKey: 's1', rows: [{ ...measurement, stored_measurement_value: '1' } as never],
        isLoading: false, errorMessage: null, rowsRelease: { status: 'baseline' },
      });
    });
    render(<MatrixMapStatsShell />);
    expect(screen.getByTestId('matrix-map-stats-unavailable')).toBeInTheDocument();
  });

  it('shell: plain measurement rows do NOT show "Statistics unavailable" (control)', () => {
    act(() => {
      useMatrixMapMeasurementStore.setState({
        selectedIdKey: 's1', rows: [measurement], isLoading: false, errorMessage: null, rowsRelease: { status: 'baseline' },
      });
    });
    render(<MatrixMapStatsShell />);
    expect(screen.queryByTestId('matrix-map-stats-unavailable')).toBeNull();
  });

  it('MatrixMapSelectionStats: the thrown guard is caught and shows the same state', () => {
    render(
      <MatrixMapSelectionStats
        rows={[{ ...measurement, position_kind: 'PRINTED_LESS_THAN' } as never]}
        filterState={DEFAULT_MATRIX_MAP_FILTER_STATE}
        isLoading={false}
        errorMessage={null}
        ready
      />,
    );
    expect(screen.getByTestId('matrix-map-stats-unavailable')).toHaveTextContent('Statistics unavailable');
  });

  it('MatrixMapSelectionStats: an unrelated statistics error is NOT swallowed', () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      expect(() => render(
        <MatrixMapSelectionStats
          rows={[{ ...measurement, value: 1 }, null as never]}
          filterState={DEFAULT_MATRIX_MAP_FILTER_STATE}
          isLoading={false}
          errorMessage={null}
          ready
        />,
      )).toThrow();
    } finally {
      spy.mockRestore();
    }
    expect(screen.queryByTestId('matrix-map-stats-unavailable')).toBeNull();
  });

  it('MatrixMapSelectionStats: plain rows still compute (control)', () => {
    render(
      <MatrixMapSelectionStats
        rows={[measurement]}
        filterState={DEFAULT_MATRIX_MAP_FILTER_STATE}
        isLoading={false}
        errorMessage={null}
        ready
      />,
    );
    expect(screen.queryByTestId('matrix-map-stats-unavailable')).toBeNull();
  });
});
