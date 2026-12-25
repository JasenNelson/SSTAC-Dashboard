// Retained-cohort generalization in the Coverage view: the printed-token kind (label, chip, summary, per-DRA line,
// total) and row-axis facets. Two-sided: S8-only payloads (printed tokens 0) render exactly as before. Synthetic
// fixtures only. Plain ASCII only.

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { MatrixMapData } from '@/app/(dashboard)/matrix-map/types';
import { useMatrixMapFilterStore } from '@/stores/matrix-map/filterStore';
import { useMatrixMapSelectionStore } from '@/stores/matrix-map/selectionStore';
import { useMatrixMapMeasurementStore } from '@/stores/matrix-map/measurementStore';
import { useMatrixMapReleaseControlStore } from '@/stores/matrix-map/releaseControlStore';
import { useMatrixMapCoverageStore } from '@/stores/matrix-map/coverageStore';
import { MatrixMapRightPanel } from '../MatrixMapRightPanel';
import { analyteFacetHeading, coverageScopeText, coverageTotal, coverageWarnings, printedStoredText } from '../MatrixMapCoverageView';
import { normalizeSourcePositionRow } from '@/lib/matrix-map/coverage';
import {
  TABLE_R, counts, counts4, uninterpretedPosition, wirePayload, wirePayloadV2,
} from '@/lib/matrix-map/__tests__/coverage-fixtures';

const rpcMock = vi.fn();
vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({ schema: () => ({ rpc: rpcMock }) }),
}));
vi.mock('@/contexts/AuthContext', () => ({
  useOptionalAuthUserId: () => 'user-a',
}));
vi.mock('@/lib/admin-utils', () => ({
  checkCurrentUserAdminStatus: vi.fn(() => Promise.resolve(false)),
}));

const MAP_DATA: MatrixMapData = {
  visible_samples: [], hidden_sample_count: 0, hidden_dra_count: 0, hidden_dra_ids: [], data_snapshot_version: 'test',
};
const PU_STATUS = 'Printed token, meaning not established';
const NA_STATUS = 'Not analyzed (source NA)';
const S8_SUMMARY_TAIL = ' Only sources whose table positions were recorded appear here; for other sources a missing analyte is unknown. Source positions not yet loaded (pending or deferred) are not shown.';

let coverageReply: (args: Record<string, unknown>) => unknown;
let coverageCalls: Array<Record<string, unknown>>;

function wireRpc() {
  rpcMock.mockImplementation(async (fn: string, args: Record<string, unknown>) => {
    if (fn === 'fetch_coverage_with_release_state_v2') {
      coverageCalls.push(args);
      return coverageReply(args);
    }
    if (fn === 'fetch_measurements_with_release_state') {
      return { data: { rows: [], release_controlled_dras: [] }, error: null };
    }
    return { data: [], error: null };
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

describe('Coverage view: printed tokens and row-axis analytes', () => {
  beforeEach(() => {
    rpcMock.mockReset();
    coverageCalls = [];
    coverageReply = () => ({ data: wirePayloadV2(), error: null });
    useMatrixMapSelectionStore.setState({ selectedSampleId: null, selectedSampleIds: [], panRequestedSampleId: null, panRequestSeq: 0 });
    useMatrixMapFilterStore.getState().resetFilters();
    useMatrixMapMeasurementStore.getState().clear();
    useMatrixMapCoverageStore.getState().clear();
    useMatrixMapReleaseControlStore.getState().reset();
    useMatrixMapReleaseControlStore.setState({ status: 'ready', settledSeq: 1, draStatus: 'ok' });
    wireRpc();
  });

  it('renders a printed token with its own status and printed text, never as not analyzed', async () => {
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    const rows = within(view).getAllByRole('row').slice(1);
    expect(rows).toHaveLength(4);
    const pu = rows[3];
    expect(within(pu).getByText(PU_STATUS)).toBeInTheDocument();
    expect(within(pu).getByText('-- (printed; meaning not established)')).toBeInTheDocument();
    expect(within(pu).queryByText(NA_STATUS)).toBeNull();
    expect(within(rows[1]).getByText(NA_STATUS)).toBeInTheDocument();   // the source NA row is still NA
  });

  it('status chip filters by the new kind', async () => {
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    openCoverageFilters(view);
    fireEvent.click(within(view).getByRole('button', { name: 'Printed token' }));
    await waitFor(() => expect(coverageCalls.at(-1)).toMatchObject({ p_kinds: ['PRINTED_UNINTERPRETED'] }));
  });

  it('summary and per-DRA lines name printed tokens only when present', async () => {
    coverageReply = () => ({
      data: wirePayloadV2({ counts_by_kind: { filtered: counts4(1, 1, 1, 1), unfiltered: counts4(4, 5, 6, 2) } }),
      error: null,
    });
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    expect(within(view).getByTestId('matrix-map-coverage-summary')).toHaveTextContent(
      'Selection: 17 recorded source positions (4 measured, 5 not analyzed, 6 printed less-than, 2 printed tokens (meaning not established)).',
    );
    // The limits of coverage stay visible; the full explanation is in the expanded notes.
    expect(within(view).getByTestId('matrix-map-coverage-source-summary-warnings')).toHaveTextContent(
      'Printed less-than values and printed tokens are shown as printed: not as detection limits, and tokens have no established meaning.',
    );
    expect(within(view).getByTestId('matrix-map-coverage-source-summary-notes')).toHaveTextContent(S8_SUMMARY_TAIL.trim());
    const perDra = within(view).getByTestId('matrix-map-coverage-per-dra');
    expect(within(perDra).getByText(/Synthetic Retained DRA: 0 measured, 0 not analyzed, 0 printed less-than, 1 printed token \(meaning not established\)/)).toBeInTheDocument();
    expect(within(perDra).getByText(/^Synthetic DRA One: 1 measured, 1 not analyzed, 1 printed less-than$/)).toBeInTheDocument();
  });

  it('S8-only payload (printed tokens 0): summary, heading and chips render exactly as before', async () => {
    coverageReply = () => ({
      data: wirePayload({ counts_by_kind: { filtered: counts(1, 1, 1), unfiltered: counts(4, 5, 6) } }),
      error: null,
    });
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    expect(within(view).getByTestId('matrix-map-coverage-summary')).toHaveTextContent(
      'Selection: 15 recorded source positions (4 measured, 5 not analyzed, 6 printed less-than).',
    );
    expect(within(view).getByTestId('matrix-map-coverage-source-summary-warnings')).toHaveTextContent(
      'Printed less-than values are shown as printed, not as detection limits.',
    );
    openCoverageFilters(view);
    expect(within(view).getByText('Analyte column')).toBeInTheDocument();
    expect(within(view).queryByText('Analyte column or row')).toBeNull();
    // the facet group's accessible name is axis-neutral in both cases
    expect(within(view).getByRole('group', { name: 'Analytes' })).toBeInTheDocument();
    expect(within(view).getByRole('button', { name: 'Printed token' })).toBeInTheDocument();
  });

  it('row-axis facet: heading names rows, the facet filters by its row key', async () => {
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    openCoverageFilters(view);
    expect(within(view).getByText('Analyte column or row')).toBeInTheDocument();
    const list = within(within(view).getByRole('group', { name: 'Analytes' }));
    fireEvent.click(list.getByLabelText('Analyte Four'));
    await waitFor(() => expect(coverageCalls.at(-1)).toMatchObject({ p_columns: [`${TABLE_R}|row:8`] }));
  });

  it('a selection holding only printed tokens is not the empty state', async () => {
    coverageReply = () => ({
      data: wirePayloadV2({
        positions: [uninterpretedPosition()], filtered_total: 1,
        counts_by_kind: { filtered: counts4(0, 0, 0, 1), unfiltered: counts4(0, 0, 0, 1) },
        counts_by_dra: [{ source_dra_id: 'dra-syn-r', ...counts4(0, 0, 0, 1) }],
      }),
      error: null,
    });
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    expect(within(view).queryByTestId('matrix-map-coverage-empty')).toBeNull();
    expect(within(view).getByTestId('matrix-map-coverage-summary')).toHaveTextContent('1 printed token (meaning not established)');
  });

  it('a V2 payload with zero positions is still the empty state', async () => {
    coverageReply = () => ({
      data: wirePayloadV2({
        positions: [], filtered_total: 0, counts_by_kind: { filtered: counts4(), unfiltered: counts4() },
        counts_by_dra: [], column_facets: [], samples_with_positions: [],
      }),
      error: null,
    });
    renderPanel();
    select(['sample-a']);
    const view = await openCoverage();
    expect(within(view).getByTestId('matrix-map-coverage-empty')).toBeInTheDocument();
    // The empty result still states the coverage limit (no summary is shown without positions).
    expect(within(view).getByTestId('matrix-map-coverage-empty-limit')).toHaveTextContent(
      'Coverage may be incomplete; a missing result is not proof the analyte is absent.',
    );
    expect(within(view).getByTestId('matrix-map-coverage-empty-limit')).toBeVisible();
  });
});

describe('Coverage view helpers', () => {
  it('printedStoredText for a printed token, with and without a unit', () => {
    expect(printedStoredText(normalizeSourcePositionRow(uninterpretedPosition()))).toBe('-- (printed; meaning not established)');
    expect(printedStoredText(normalizeSourcePositionRow(uninterpretedPosition({ printed_text: '<0,50', printed_unit: 'ug/g' }))))
      .toBe('<0,50 ug/g (printed; meaning not established)');
  });

  it('coverageTotal counts every kind; coverageScopeText names printed tokens only when present', () => {
    expect(coverageTotal(counts4(1, 2, 3, 4))).toBe(10);
    expect(coverageTotal(counts4(0, 0, 0, 1))).toBe(1);
    expect(coverageScopeText(counts4(1, 2, 3, 0), 6, false)).not.toContain('printed token');
    expect(coverageScopeText(counts4(1, 2, 3, 1), 7, false)).toContain(', 1 printed token (meaning not established)).');
    // The filtered count is a separate statement, only while coverage filters are active.
    expect(coverageScopeText(counts4(1, 2, 3, 0), 2, true)).toBe(
      'Selection: 6 recorded source positions (1 measured, 2 not analyzed, 3 printed less-than). 2 match the current coverage filters.',
    );
  });

  it('coverageWarnings: printed bounds and tokens stated by kind; incomplete coverage always; mixed restrictions', () => {
    const text = (c: ReturnType<typeof counts4>, cue: string | null) => coverageWarnings(c, cue).map((w) => w.text);
    expect(text(counts4(1, 0, 0, 0), '')).toEqual(['Coverage may be incomplete; a missing result is not proof the analyte is absent.']);
    expect(text(counts4(0, 0, 2, 0), '')[0]).toBe('Printed less-than values are shown as printed, not as detection limits.');
    expect(text(counts4(0, 0, 0, 2), '')[0]).toBe('Printed tokens are shown as printed; their meaning is not established.');
    expect(text(counts4(0, 0, 1, 1), '')[0]).toContain('not as detection limits, and tokens have no established meaning');
    expect(text(counts4(1, 0, 0, 0), null)).toContain('Release restrictions differ between sources; each affected record is marked in its Details column.');
  });

  it('analyteFacetHeading', () => {
    expect(analyteFacetHeading(['s8:col:3', 's8:col:4'])).toBe('Analyte column');
    expect(analyteFacetHeading(['s8:col:3', 'row:8'])).toBe('Analyte column or row');
    expect(analyteFacetHeading([])).toBe('Analyte column');
  });
});
