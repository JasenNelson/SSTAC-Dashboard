// S8 admin staging: release-controlled DRAs (S3 statistics exclusion + compact row release cues),
// "No location" for a confirmed unlocated sample, and silent degradation when the new RPCs are missing.
// Synthetic fixtures only. Plain ASCII only.

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, renderHook, screen, waitFor, within } from '@testing-library/react';
import type { MatrixMapData } from '@/app/(dashboard)/matrix-map/types';
import { useMatrixMapFilterStore } from '@/stores/matrix-map/filterStore';
import { useMatrixMapSelectionStore } from '@/stores/matrix-map/selectionStore';
import { useMatrixMapMeasurementStore } from '@/stores/matrix-map/measurementStore';
import { useMatrixMapReleaseControlStore } from '@/stores/matrix-map/releaseControlStore';
import { MatrixMapRightPanel } from '../MatrixMapRightPanel';
import { MatrixMapStatsShell } from '../MatrixMapStatsShell';
import { useS8ReleaseData } from '../useS8ReleaseData';
import { buildSampleLocationLookup, EMPTY_LOCATION_ACCUMULATOR, type SampleLocationLookup } from '../sampleLocation';

const rpcMock = vi.fn();

vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({ schema: () => ({ rpc: rpcMock }) }),
}));
let mockUserId: string | null = 'user-a';
vi.mock('@/contexts/AuthContext', () => ({
  useOptionalAuthUserId: () => mockUserId,
}));
vi.mock('@/lib/admin-utils', () => ({
  checkCurrentUserAdminStatus: vi.fn(() => new Promise<boolean>(() => {})),
}));

const EMPTY_LOCATION_ACCUMULATOR_FOR_TEST = { ...EMPTY_LOCATION_ACCUMULATOR, snapshot: 'test' };

const EXCLUDED_REASON =
  'Excluded from statistics: release statistics mode S3 (not authorized for statistics).';

const MAP_DATA: MatrixMapData = {
  visible_samples: [],
  hidden_sample_count: 0,
  hidden_dra_count: 0,
  hidden_dra_ids: [],
  data_snapshot_version: 'test',
};

function wireRow(over: Record<string, unknown> = {}) {
  return {
    sample_id: 'sample-a',
    sample_station_id: 'STA-1',
    sample_event_id: 'event-a',
    event_date: '2026-01-02',
    measurement_id: 'm-1',
    medium: 'sediment',
    substance_id: '11111111-1111-4111-8111-111111111111',
    substance_key: 'copper',
    substance_display_name: 'Copper',
    value: 5,
    unit: 'mg/kg',
    detection_limit: null,
    qualifier: null,
    censored: false,
    coordinate_quality_tier: 'high',
    classification: 'reference',
    source_dra_id: 'dra-plain',
    source_dra_title: 'Plain DRA',
    ...over,
  };
}

const ROWS = [
  wireRow({ measurement_id: 'm-1', value: 5 }),
  wireRow({ measurement_id: 'm-2', value: 6 }),
  wireRow({ measurement_id: 'm-3', value: 7 }),
  wireRow({
    measurement_id: 'm-4',
    value: 900,
    source_dra_id: 'dra-s3',
    source_dra_title: 'Controlled DRA',
    sample_id: 'sample-nl',
    sample_station_id: 'NL-1',
    coordinate_quality_tier: null,
  }),
];

function resetStores() {
  useMatrixMapSelectionStore.setState({
    selectedSampleId: null,
    selectedSampleIds: ['sample-a', 'sample-nl'],
    panRequestedSampleId: null,
    panRequestSeq: 0,
  });
  useMatrixMapMeasurementStore.getState().clear();
  useMatrixMapFilterStore.getState().resetFilters();
  useMatrixMapReleaseControlStore.getState().reset();
  mockUserId = 'user-a';
}

function renderRight(locationLookup: SampleLocationLookup | null = null) {
  return render(
    <MatrixMapRightPanel
      initialMapData={MAP_DATA}
      substanceKey="copper"
      isFocused={false}
      onToggleFocus={vi.fn()}
      locationLookup={locationLookup}
    />,
  );
}

describe('S8 table: compact release cues and No location', () => {
  beforeEach(() => {
    rpcMock.mockReset();
    resetStores();
  });

  it('has no Release notes column; in a mixed selection only the release-controlled row carries a cue', async () => {
    useMatrixMapReleaseControlStore.getState().setReleaseControl({});
    // Rows are classified by the release map returned WITH them (one snapshot), not the store's map.
    rpcMock.mockImplementation(async (fn: string) =>
      fn === 'fetch_measurements_with_release_state'
        ? {
            data: {
              rows: ROWS,
              release_controlled_dras: [
                { dra_id: 'dra-s3', statistics_mode: 'S3', release_caveat: 'Synthetic caveat', on_hold: true },
              ],
            },
            error: null,
          }
        : { data: null, error: { code: 'XX000', message: 'unexpected call' } },
    );
    renderRight();
    const table = await screen.findByRole('table');
    const headers = within(table).getAllByRole('columnheader').map((h) => h.textContent);
    // One medium across the filtered rows -> no Medium column; two sources -> a Source column.
    expect(headers).toEqual(['Sample', 'Date', 'Substance', 'Result', 'Unit', 'Coordinates', 'Source', 'Details']);
    // The row keeps the approved hold / exclusion wording; the caveat text is in the source
    // summary and the row's details (once per source), never in the table.
    const cues = within(table).getAllByTestId('matrix-map-row-release-cue');
    expect(cues.map((n) => n.textContent)).toEqual(['On hold; Excluded from statistics']);
    expect(cues[0].closest('tr')).toHaveTextContent('NL-1');
    expect(within(table).queryByText(/Synthetic caveat/)).not.toBeInTheDocument();
    expect(within(table).getAllByTestId('matrix-map-row-details')).toHaveLength(ROWS.length);
    const summary = screen.getByTestId('matrix-map-measurement-source-summary');
    expect(within(summary).getAllByTestId('matrix-map-source-caveat').map((n) => n.textContent)).toContain('Synthetic caveat');
  });

  it('shows "No location" (not "Manual") only for a confirmed unlocated sample', async () => {
    rpcMock.mockResolvedValue({ data: ROWS, error: null });
    const confirmed = buildSampleLocationLookup(EMPTY_LOCATION_ACCUMULATOR_FOR_TEST, 'test', {
      ids: ['sample-nl'],
      confirmedForSnapshot: 'test',
    });
    renderRight(confirmed);
    const table = await screen.findByRole('table');
    expect(within(table).getByText('No location')).toBeInTheDocument();
    expect(within(table).queryByText(/Manual/)).not.toBeInTheDocument();
  });

  it('a null tier that is not confirmed unlocated reads Location unavailable, never No location', async () => {
    rpcMock.mockResolvedValue({ data: ROWS, error: null });
    renderRight(buildSampleLocationLookup(EMPTY_LOCATION_ACCUMULATOR_FOR_TEST, 'test', null));
    const table = await screen.findByRole('table');
    expect(within(table).queryByText('No location')).not.toBeInTheDocument();
    expect(within(table).getAllByText('Location unavailable')).toHaveLength(ROWS.length);
  });

  it('baseline (both RPCs missing): Release notes cells are empty and no marker appears', async () => {
    useMatrixMapReleaseControlStore.setState({ status: 'missing', draStatus: 'missing', unlocatedStatus: 'missing' });
    // Pre-S8 deployment: the combined RPC is missing too, so the existing RPC's rows are baseline.
    rpcMock.mockImplementation(async (fn: string) =>
      fn === 'fetch_measurements_with_release_state'
        ? { data: null, error: { code: 'PGRST202', message: 'Could not find the function' } }
        : { data: ROWS, error: null },
    );
    renderRight();
    const table = await screen.findByRole('table');
    expect(within(table).queryAllByTestId('matrix-map-row-release-cue')).toHaveLength(0);
    const firstRowCells = within(table).getAllByRole('row')[1].querySelectorAll('td');
    // Only the row's Details button: no release wording in a deployment without release control.
    expect(firstRowCells[firstRowCells.length - 1].textContent).toBe('Details');
  });

  it('store says missing but the combined RPC answers: rows use its release map, never baseline (luna M8 P2-2)', async () => {
    useMatrixMapReleaseControlStore.setState({ status: 'missing', draStatus: 'missing', unlocatedStatus: 'missing' });
    rpcMock.mockImplementation(async (fn: string) =>
      fn === 'fetch_measurements_with_release_state'
        ? {
            data: {
              rows: ROWS,
              release_controlled_dras: [
                { dra_id: 'dra-s3', statistics_mode: 'S3', release_caveat: null, on_hold: true },
              ],
            },
            error: null,
          }
        : { data: ROWS, error: null },
    );
    renderRight();
    const table = await screen.findByRole('table');
    expect(within(table).getAllByTestId('matrix-map-row-release-cue')).toHaveLength(1);
    expect(useMatrixMapMeasurementStore.getState().rowsRelease.status).toBe('ok');
  });

  it('rows already shown say "Checking release state" while the release state reloads (luna M8 P2-1)', async () => {
    useMatrixMapReleaseControlStore.getState().setReleaseControl({});
    rpcMock.mockImplementation(async (fn: string) =>
      fn === 'fetch_measurements_with_release_state'
        ? {
            data: {
              rows: ROWS,
              release_controlled_dras: [
                { dra_id: 'dra-s3', statistics_mode: 'S3', release_caveat: null, on_hold: true },
              ],
            },
            error: null,
          }
        : { data: null, error: { code: 'XX000', message: 'unexpected call' } },
    );
    renderRight();
    // Wait for the fetch flow to settle on the LIVE table (a node captured earlier can be replaced
    // by a later render and would then never update: the cause of a load-dependent flake).
    await waitFor(() => {
      expect(within(screen.getByRole('table')).getAllByTestId('matrix-map-row-release-cue')).toHaveLength(1);
    });
    // A newer snapshot starts a release reload: the old labels are no longer trusted.
    act(() => {
      useMatrixMapReleaseControlStore.setState({ status: 'loading' });
    });
    await waitFor(() => {
      const table = screen.getByRole('table');
      // The old hold / exclusion label is no longer trusted: every row says it is being checked.
      const cues = within(table).getAllByTestId('matrix-map-row-release-cue').map((n) => n.textContent);
      expect(cues).toEqual(ROWS.map(() => 'Checking release state'));
    });
  });

  it('a measurement refetch invalidates the previous release classification (luna M8 P2-1)', () => {
    useMatrixMapMeasurementStore.setState({ rowsRelease: { status: 'ok', byDraId: {} } });
    useMatrixMapMeasurementStore.getState().setLoading('sample-a|sample-nl');
    expect(useMatrixMapMeasurementStore.getState().rowsRelease.status).toBe('pending');
  });

  it('clear() and setError() drop the previous release map (Leg 1a M10 P3-3)', () => {
    useMatrixMapMeasurementStore.setState({ rowsRelease: { status: 'ok', byDraId: {} } });
    useMatrixMapMeasurementStore.getState().clear();
    expect(useMatrixMapMeasurementStore.getState().rowsRelease.status).toBe('pending');
    useMatrixMapMeasurementStore.setState({ rowsRelease: { status: 'ok', byDraId: {} } });
    useMatrixMapMeasurementStore.getState().setError('sample-a', 'failed');
    expect(useMatrixMapMeasurementStore.getState().rowsRelease.status).toBe('pending');
  });

  it('release state error (sol final P2): every row says the release state is unknown', async () => {
    useMatrixMapReleaseControlStore.setState({ status: 'error', draStatus: 'error', unlocatedStatus: 'ok', byDraId: {} });
    // Half-applied deployment: the combined RPC is missing while release control exists -> fail closed.
    rpcMock.mockImplementation(async (fn: string) =>
      fn === 'fetch_measurements_with_release_state'
        ? { data: null, error: { code: 'PGRST202', message: 'Could not find the function' } }
        : { data: ROWS, error: null },
    );
    renderRight();
    const table = await screen.findByRole('table');
    const unknown = within(table).getAllByTestId('matrix-map-row-release-cue');
    expect(unknown).toHaveLength(ROWS.length);
    expect(unknown[0].textContent).toBe('Release state unknown');
  });

  it('release state not loaded yet: rows say it is being checked, never blank', async () => {
    rpcMock.mockResolvedValue({ data: ROWS, error: null });
    renderRight();
    const table = await screen.findByRole('table');
    const unknown = within(table).getAllByTestId('matrix-map-row-release-cue');
    expect(unknown).toHaveLength(ROWS.length);
    expect(unknown[0].textContent).toBe('Checking release state');
  });
});

describe('S8: rows are refetched after a release reload drops a DRA (Leg 1a M5 P2-1)', () => {
  beforeEach(() => {
    rpcMock.mockReset();
    resetStores();
  });

  it('a soft-deleted controlled DRA disappears instead of rendering as ordinary', async () => {
    let draRows: unknown = {
      data: [{ dra_id: 'dra-s3', statistics_mode: 'S3', release_caveat: 'Synthetic caveat', on_hold: true }],
      error: null,
    };
    let measurementRows: unknown[] = ROWS;
    rpcMock.mockImplementation(async (fn: string) => {
      if (fn === 'fetch_release_controlled_dras') return draRows;
      if (fn === 'fetch_unlocated_samples') {
        return { data: { unlocated_samples: [], total_unlocated: 0, returned_count: 0, truncated: false }, error: null };
      }
      if (fn === 'fetch_measurements_with_release_state') {
        return { data: { rows: measurementRows, release_controlled_dras: (draRows as { data: unknown }).data }, error: null };
      }
      return { data: null, error: { code: 'XX000', message: 'unexpected call' } };
    });
    const client = { schema: () => ({ rpc: rpcMock }) } as never;
    await act(async () => {
      await useMatrixMapReleaseControlStore.getState().ensureLoaded(client, 'user-a');
    });
    renderRight();
    await waitFor(() =>
      expect(within(screen.getByRole('table')).getAllByTestId('matrix-map-row-release-cue')).toHaveLength(1),
    );
    const measurementCalls = () =>
      rpcMock.mock.calls.filter((c) => c[0] === 'fetch_measurements_with_release_state').length;
    const before = measurementCalls();
    // The DRA is soft-deleted: the release RPC no longer returns it and the measurements RPC drops its rows.
    draRows = { data: [], error: null };
    measurementRows = ROWS.filter((r) => r.source_dra_id !== 'dra-s3');
    await act(async () => {
      await useMatrixMapReleaseControlStore.getState().refresh(client, 'user-a');
    });
    await waitFor(() => expect(measurementCalls()).toBe(before + 1));
    const table = await screen.findByRole('table');
    await waitFor(() => expect(within(table).queryByText('NL-1')).not.toBeInTheDocument());
    expect(within(table).queryAllByTestId('matrix-map-row-release-cue')).toHaveLength(0);
  });

  it('rows whose release classification is pending keep statistics withheld', () => {
    useMatrixMapReleaseControlStore.getState().setReleaseControl({});
    useMatrixMapMeasurementStore.getState().setRows(
      'sample-a|sample-nl',
      ROWS.map((r) => ({ ...r, sample_display_name: String(r.sample_station_id), date_precision: 'exact', source_dra_citation: null })) as never,
      { status: 'pending' },
    );
    render(<MatrixMapStatsShell />);
    expect(screen.getByTestId('matrix-map-stats-release-pending')).toBeInTheDocument();
    expect(screen.queryByTestId('matrix-map-stats-s3-exclusion')).not.toBeInTheDocument();
  });
});

describe('S8: rows are classified by the release map read with them (Leg 1a M6 P2-1)', () => {
  beforeEach(() => {
    rpcMock.mockReset();
    resetStores();
  });

  it('a restored held DRA missing from the stale store map is still labelled and excluded', async () => {
    // The store's map predates the restore (no controlled DRA); the combined read returns it.
    useMatrixMapReleaseControlStore.getState().setReleaseControl({});
    rpcMock.mockImplementation(async (fn: string) =>
      fn === 'fetch_measurements_with_release_state'
        ? {
            data: {
              rows: ROWS,
              release_controlled_dras: [{ dra_id: 'dra-s3', statistics_mode: 'S3', release_caveat: null, on_hold: true }],
            },
            error: null,
          }
        : { data: null, error: { code: 'XX000', message: 'unexpected call' } },
    );
    render(
      <>
        <MatrixMapStatsShell />
        <MatrixMapRightPanel initialMapData={MAP_DATA} substanceKey="copper" isFocused={false} onToggleFocus={vi.fn()} />
      </>,
    );
    const table = await screen.findByRole('table');
    expect(within(table).getAllByTestId('matrix-map-row-release-cue')).toHaveLength(1);
    expect(within(table).getByText('On hold; Excluded from statistics')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId('matrix-map-stats-s3-exclusion')).toBeInTheDocument());
  });

  it('half-applied deployment: rows classified unknown keep statistics withheld (Leg 1a M7 P3-8)', () => {
    // The store map loaded fine, but these rows came without a consistent release map.
    useMatrixMapReleaseControlStore.getState().setReleaseControl({});
    useMatrixMapMeasurementStore.getState().setRows(
      'sample-a|sample-nl',
      ROWS.map((r) => ({ ...r, sample_display_name: String(r.sample_station_id), date_precision: 'exact', source_dra_citation: null })) as never,
      { status: 'unknown' },
    );
    render(<MatrixMapStatsShell />);
    expect(screen.getByTestId('matrix-map-stats-release-unknown')).toBeInTheDocument();
    expect(screen.queryByTestId('matrix-map-stats-buckets')).not.toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/900/);
  });

  it('a malformed combined payload fails closed (no rows, stats not computed)', async () => {
    useMatrixMapReleaseControlStore.getState().setReleaseControl({});
    rpcMock.mockImplementation(async (fn: string) =>
      fn === 'fetch_measurements_with_release_state'
        ? { data: { rows: ROWS, release_controlled_dras: [{ dra_id: 'x', statistics_mode: 'S9' }] }, error: null }
        : { data: null, error: { code: 'XX000', message: 'unexpected call' } },
    );
    renderRight();
    await waitFor(() => expect(screen.queryByRole('table')).not.toBeInTheDocument());
    expect(screen.getByText(/could not be loaded/)).toBeInTheDocument();
  });
});

describe('S8 statistics: S3 exclusion disclosure', () => {
  beforeEach(() => {
    resetStores();
  });

  function seed() {
    const key = 'sample-a|sample-nl';
    useMatrixMapSelectionStore.setState({ selectedSampleIds: ['sample-a', 'sample-nl'] });
    useMatrixMapMeasurementStore.getState().setRows(
      key,
      ROWS.map((r) => ({
        ...(r as Record<string, unknown>),
        sample_display_name: String(r.sample_station_id),
        date_precision: 'exact',
        source_dra_citation: null,
      })) as never,
    );
  }

  it('discloses displayed/eligible/excluded counts and the exact reason when K > 0', () => {
    useMatrixMapReleaseControlStore.getState().setReleaseControl({
      'dra-s3': { dra_id: 'dra-s3', statistics_mode: 'S3', release_caveat: null, on_hold: false },
    });
    seed();
    render(<MatrixMapStatsShell />);
    const notice = screen.getByTestId('matrix-map-stats-s3-exclusion');
    expect(notice.textContent).toContain('Displayed rows: 4. Eligible rows: 3. Excluded rows: 1.');
    expect(notice.textContent).toContain(EXCLUDED_REASON);
  });

  it('shows nothing new when no DRA is S3 (degrade-silently baseline)', () => {
    useMatrixMapReleaseControlStore.getState().setReleaseControl({
      'dra-s3': { dra_id: 'dra-s3', statistics_mode: 'S1', release_caveat: null, on_hold: false },
    });
    seed();
    render(<MatrixMapStatsShell />);
    expect(screen.queryByTestId('matrix-map-stats-s3-exclusion')).not.toBeInTheDocument();
    act(() => {
      useMatrixMapReleaseControlStore.getState().reset();
    });
    expect(screen.queryByTestId('matrix-map-stats-s3-exclusion')).not.toBeInTheDocument();
  });
});

const DRA_ROWS = { data: [{ dra_id: 'dra-s3', statistics_mode: 'S3', release_caveat: null, on_hold: false }], error: null };
const UNLOC_PAYLOAD = {
  data: {
    unlocated_samples: [{ id: 'nl-1', station_id: 'NL-1', display_name: 'Synthetic NL 1', classification: 'unknown' }],
    total_unlocated: 1,
    returned_count: 1,
    truncated: false,
  },
  error: null,
};
function okRpc(fn: string) {
  return Promise.resolve(fn === 'fetch_unlocated_samples' ? UNLOC_PAYLOAD : DRA_ROWS);
}

describe('useS8ReleaseData (store-level single flight)', () => {
  beforeEach(() => {
    rpcMock.mockReset();
    resetStores();
  });

  it('both RPCs missing while the samples snapshot shows S8 is a stale cache: fail closed (luna M7 P2)', async () => {
    vi.spyOn(console, 'debug').mockImplementation(() => {});
    rpcMock.mockResolvedValue({ data: null, error: { code: 'PGRST202', message: 'Could not find the function' } });
    renderHook(() => useS8ReleaseData(true, '2026-12-09 00:00:00+00|rc:0123456789abcdef0123456789abcdef'));
    await waitFor(() => expect(useMatrixMapReleaseControlStore.getState().status).toBe('error'));
    expect(useMatrixMapReleaseControlStore.getState().draStatus).toBe('error');
  });

  it("a failed samples refresh ('unavailable') never erases the S8 marker evidence (Leg 1a M9 P3-1)", async () => {
    vi.spyOn(console, 'debug').mockImplementation(() => {});
    const marker = '2026-12-09 00:00:00+00|rc:0123456789abcdef0123456789abcdef';
    rpcMock.mockImplementation(okRpc);
    const { rerender } = renderHook(({ v }) => useS8ReleaseData(true, v), { initialProps: { v: marker } });
    await waitFor(() => expect(useMatrixMapReleaseControlStore.getState().status).toBe('ready'));
    // Stale schema cache from here on, and the next samples refresh fails (page fallback value).
    rpcMock.mockResolvedValue({ data: null, error: { code: 'PGRST202', message: 'Could not find the function' } });
    rerender({ v: 'unavailable' });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    const s = useMatrixMapReleaseControlStore.getState();
    expect(s.latestSnapshot).toBe(marker);
    expect(s.status).not.toBe('missing');
  });

  it('degrades silently when both RPCs are missing', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
    const consoleDebug = vi.spyOn(console, 'debug').mockImplementation(() => {});
    rpcMock.mockResolvedValue({ data: null, error: { code: 'PGRST202', message: 'Could not find the function' } });
    const { result } = renderHook(() => useS8ReleaseData(true));
    await waitFor(() => expect(useMatrixMapReleaseControlStore.getState().status).toBe('missing'));
    expect(rpcMock).toHaveBeenCalledTimes(2);
    expect(result.current).toEqual([]);
    expect(useMatrixMapReleaseControlStore.getState().byDraId).toEqual({});
    expect(consoleError).not.toHaveBeenCalled();
    expect(consoleDebug).not.toHaveBeenCalled();
    consoleError.mockRestore();
    consoleDebug.mockRestore();
  });

  it('does not fetch while disabled and fetches exactly once when enabled', async () => {
    rpcMock.mockImplementation(okRpc);
    const { result, rerender } = renderHook(({ on }) => useS8ReleaseData(on), { initialProps: { on: false } });
    expect(rpcMock).not.toHaveBeenCalled();
    rerender({ on: true });
    await waitFor(() => expect(result.current).toHaveLength(1));
    rerender({ on: false });
    rerender({ on: true });
    expect(rpcMock).toHaveBeenCalledTimes(2);
    expect(useMatrixMapReleaseControlStore.getState().byDraId['dra-s3'].statistics_mode).toBe('S3');
    expect(useMatrixMapReleaseControlStore.getState().status).toBe('ready');
  });

  it('StrictMode double-mount loads exactly once and ends ready with data (F1)', async () => {
    rpcMock.mockImplementation(okRpc);
    const { result } = renderHook(() => useS8ReleaseData(true), {
      wrapper: ({ children }) => <React.StrictMode>{children}</React.StrictMode>,
    });
    await waitFor(() => expect(useMatrixMapReleaseControlStore.getState().status).toBe('ready'));
    expect(rpcMock).toHaveBeenCalledTimes(2); // one load = two RPCs
    expect(result.current).toHaveLength(1);
    expect(useMatrixMapReleaseControlStore.getState().byDraId['dra-s3']).toBeDefined();
  });

  it('unmount before settle then remount still ends ready with data (F1)', async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    rpcMock.mockImplementation(async (fn: string) => {
      await gate;
      return okRpc(fn);
    });
    const first = renderHook(() => useS8ReleaseData(true));
    expect(useMatrixMapReleaseControlStore.getState().status).toBe('loading');
    first.unmount();
    const second = renderHook(() => useS8ReleaseData(true));
    await act(async () => {
      release();
    });
    await waitFor(() => expect(useMatrixMapReleaseControlStore.getState().status).toBe('ready'));
    expect(second.result.current).toHaveLength(1);
    expect(rpcMock).toHaveBeenCalledTimes(2);
  });

  it('a newer samples snapshot reloads release state and is pending meanwhile (Leg 1a M3 P2-1)', async () => {
    // First load: no release-controlled DRA exists yet.
    let draRows: unknown = { data: [], error: null };
    const releasers: Array<() => void> = [];
    let gated = false;
    rpcMock.mockImplementation(async (fn: string) => {
      if (gated) {
        await new Promise<void>((resolve) => {
          releasers.push(resolve);
        });
      }
      return fn === 'fetch_unlocated_samples' ? UNLOC_PAYLOAD : draRows;
    });
    const { rerender } = renderHook(({ v }) => useS8ReleaseData(true, v), { initialProps: { v: 'snap-1' } });
    await waitFor(() => expect(useMatrixMapReleaseControlStore.getState().status).toBe('ready'));
    expect(rpcMock).toHaveBeenCalledTimes(2);
    expect(useMatrixMapReleaseControlStore.getState().byDraId).toEqual({});
    // Same snapshot again: no reload.
    rerender({ v: 'snap-1' });
    expect(rpcMock).toHaveBeenCalledTimes(2);
    // A held S3 cohort is loaded mid-session; a viewport refetch brings a newer snapshot.
    draRows = DRA_ROWS;
    gated = true;
    rerender({ v: 'snap-2' });
    await waitFor(() => expect(rpcMock).toHaveBeenCalledTimes(4));
    // While the reload is pending, the stale map is not trusted and the stale unlocated list is withdrawn.
    expect(useMatrixMapReleaseControlStore.getState().draStatus).toBe('idle');
    expect(useMatrixMapReleaseControlStore.getState().unlocated).toEqual([]);
    expect(useMatrixMapReleaseControlStore.getState().status).toBe('loading');
    await act(async () => {
      releasers.forEach((r) => r());
    });
    await waitFor(() => expect(useMatrixMapReleaseControlStore.getState().status).toBe('ready'));
    expect(useMatrixMapReleaseControlStore.getState().byDraId['dra-s3'].statistics_mode).toBe('S3');
    expect(useMatrixMapReleaseControlStore.getState().loadSnapshot).toBe('snap-2');
  });

  it('refresh() forces a new fetch; reset() returns to idle/empty', async () => {
    rpcMock.mockImplementation(okRpc);
    renderHook(() => useS8ReleaseData(true));
    await waitFor(() => expect(useMatrixMapReleaseControlStore.getState().status).toBe('ready'));
    await act(async () => {
      await useMatrixMapReleaseControlStore.getState().refresh({ schema: () => ({ rpc: rpcMock }) } as never, 'user-a');
    });
    expect(rpcMock).toHaveBeenCalledTimes(4);
    act(() => useMatrixMapReleaseControlStore.getState().reset());
    const st = useMatrixMapReleaseControlStore.getState();
    expect(st.status).toBe('idle');
    expect(st.byDraId).toEqual({});
    expect(st.unlocated).toEqual([]);
  });

  it('one RPC missing while the other is present is an inconsistent state: fail closed', async () => {
    rpcMock.mockImplementation(async (name: string) =>
      name === 'fetch_release_controlled_dras'
        ? { data: null, error: { code: 'PGRST202', message: 'Could not find the function' } }
        : { data: { unlocated_samples: [] }, error: null });
    renderHook(() => useS8ReleaseData(true));
    await waitFor(() => expect(useMatrixMapReleaseControlStore.getState().status).toBe('error'));
    expect(useMatrixMapReleaseControlStore.getState().draStatus).toBe('error');
  });

  it('a non-missing error is recorded as error, not silently empty (F2)', async () => {
    const debug = vi.spyOn(console, 'debug').mockImplementation(() => {});
    rpcMock.mockResolvedValue({ data: null, error: { code: '500', message: 'boom' } });
    renderHook(() => useS8ReleaseData(true));
    await waitFor(() => expect(useMatrixMapReleaseControlStore.getState().status).toBe('error'));
    const st = useMatrixMapReleaseControlStore.getState();
    expect(st.draStatus).toBe('error');
    expect(st.unlocatedStatus).toBe('error');
    debug.mockRestore();
  });
});

describe('F2/F3 UI: release state unknown, whitespace caveat badge', () => {
  beforeEach(() => {
    rpcMock.mockReset();
    resetStores();
  });

  it('stats panel shows the visible warning only on error, not on missing or ok', () => {
    const key = 'sample-a|sample-nl';
    useMatrixMapMeasurementStore.getState().setRows(
      key,
      ROWS.map((r) => ({
        ...(r as Record<string, unknown>),
        sample_display_name: String(r.sample_station_id),
        date_precision: 'exact',
        source_dra_citation: null,
      })) as never,
    );
    const warning = 'Release-control state could not be loaded. Statistics are withheld until it loads.';
    const reseed = () =>
      useMatrixMapMeasurementStore.getState().setRows(key, useMatrixMapMeasurementStore.getState().rows);
    useMatrixMapReleaseControlStore.setState({ status: 'missing', draStatus: 'missing' });
    reseed(); // rows refetched once the release load settled: baseline
    const { unmount } = render(<MatrixMapStatsShell />);
    expect(screen.queryByTestId('matrix-map-stats-release-unknown')).not.toBeInTheDocument();
    expect(screen.getByTestId('matrix-map-stats-buckets')).toBeInTheDocument();
    act(() => {
      useMatrixMapReleaseControlStore.setState({ status: 'error', draStatus: 'error' });
      reseed();
    });
    expect(screen.getByTestId('matrix-map-stats-release-unknown').textContent).toBe(warning);
    // fail closed: no statistics are computed or shown without the release-control map
    expect(screen.queryByTestId('matrix-map-stats-buckets')).not.toBeInTheDocument();
    act(() => {
      useMatrixMapReleaseControlStore.setState({ status: 'ready', draStatus: 'ok' });
      reseed();
    });
    expect(screen.queryByTestId('matrix-map-stats-release-unknown')).not.toBeInTheDocument();
    expect(screen.getByTestId('matrix-map-stats-buckets')).toBeInTheDocument();
    unmount();
  });

  it('badge renders for a release-controlled S1 non-held DRA with a whitespace-only caveat', async () => {
    useMatrixMapReleaseControlStore.getState().setReleaseControl({});
    rpcMock.mockImplementation(async (fn: string) =>
      fn === 'fetch_measurements_with_release_state'
        ? {
            data: {
              rows: ROWS,
              release_controlled_dras: [{ dra_id: 'dra-plain', statistics_mode: 'S1', release_caveat: '   ', on_hold: false }],
            },
            error: null,
          }
        : { data: null, error: { code: 'XX000', message: 'unexpected call' } },
    );
    renderRight();
    const table = await screen.findByRole('table');
    expect(within(table).getAllByTestId('matrix-map-row-release-cue')).toHaveLength(3);
  });
});

describe('G1: release state is bound to the authenticated user id', () => {
  beforeEach(() => {
    rpcMock.mockReset();
    resetStores();
  });

  const client = { schema: () => ({ rpc: rpcMock }) } as never;

  it('user A loads, switch to user B without SIGNED_OUT: B never sees A data and a fresh load runs', async () => {
    rpcMock.mockImplementation(okRpc);
    const { result, rerender } = renderHook(() => useS8ReleaseData(true));
    await waitFor(() => expect(result.current).toHaveLength(1));
    expect(useMatrixMapReleaseControlStore.getState().loadedForUserId).toBe('user-a');
    expect(rpcMock).toHaveBeenCalledTimes(2);

    // B's load returns nothing so any non-empty value would be A's leaked data.
    rpcMock.mockImplementation((fn: string) =>
      Promise.resolve(
        fn === 'fetch_unlocated_samples'
          ? { data: { unlocated_samples: [], total_unlocated: 0, returned_count: 0, truncated: false }, error: null }
          : { data: [], error: null },
      ),
    );
    mockUserId = 'user-b';
    rerender();
    // Synchronously after the switch B must not be served A's rows.
    expect(result.current).toEqual([]);
    expect(useMatrixMapReleaseControlStore.getState().byDraId['dra-s3']).toBeUndefined();
    await waitFor(() => expect(useMatrixMapReleaseControlStore.getState().status).toBe('ready'));
    expect(useMatrixMapReleaseControlStore.getState().loadedForUserId).toBe('user-b');
    expect(rpcMock).toHaveBeenCalledTimes(4); // fresh load for B
    expect(result.current).toEqual([]);
    expect(useMatrixMapReleaseControlStore.getState().byDraId).toEqual({});
  });

  it("A's in-flight request settling after the switch to B is discarded", async () => {
    let releaseA: () => void = () => {};
    const gateA = new Promise<void>((resolve) => {
      releaseA = resolve;
    });
    let calls = 0;
    rpcMock.mockImplementation(async (fn: string) => {
      calls += 1;
      if (calls <= 2) {
        await gateA; // user A's two RPCs stay pending
        return okRpc(fn);
      }
      return fn === 'fetch_unlocated_samples'
        ? { data: { unlocated_samples: [], total_unlocated: 0, returned_count: 0, truncated: false }, error: null }
        : { data: [], error: null };
    });
    const { rerender } = renderHook(() => useS8ReleaseData(true));
    expect(useMatrixMapReleaseControlStore.getState().status).toBe('loading');
    mockUserId = 'user-b';
    rerender();
    await waitFor(() => expect(useMatrixMapReleaseControlStore.getState().status).toBe('ready'));
    await act(async () => {
      releaseA();
      await gateA;
    });
    const st = useMatrixMapReleaseControlStore.getState();
    expect(st.loadedForUserId).toBe('user-b');
    expect(st.byDraId).toEqual({});
    expect(st.unlocated).toEqual([]);
  });

  it('null user id resets to idle/empty and does not fetch', async () => {
    rpcMock.mockImplementation(okRpc);
    const { result, rerender } = renderHook(() => useS8ReleaseData(true));
    await waitFor(() => expect(result.current).toHaveLength(1));
    rpcMock.mockClear();
    mockUserId = null;
    rerender();
    const st = useMatrixMapReleaseControlStore.getState();
    expect(st.status).toBe('idle');
    expect(st.loadedForUserId).toBeNull();
    expect(st.byDraId).toEqual({});
    expect(result.current).toEqual([]);
    expect(rpcMock).not.toHaveBeenCalled();
    await act(async () => {
      await st.ensureLoaded(client, null);
    });
    expect(rpcMock).not.toHaveBeenCalled();
  });

  it('resetUnlessUser keeps the same user and drops a different or null user', async () => {
    rpcMock.mockImplementation(okRpc);
    await act(async () => {
      await useMatrixMapReleaseControlStore.getState().ensureLoaded(client, 'user-a');
    });
    useMatrixMapReleaseControlStore.getState().resetUnlessUser('user-a');
    expect(useMatrixMapReleaseControlStore.getState().status).toBe('ready');
    useMatrixMapReleaseControlStore.getState().resetUnlessUser('user-b');
    expect(useMatrixMapReleaseControlStore.getState().status).toBe('idle');
    expect(useMatrixMapReleaseControlStore.getState().loadedForUserId).toBeNull();
  });
});

describe('G2: stats wait for release state (store-driven)', () => {
  beforeEach(() => {
    rpcMock.mockReset();
    resetStores();
  });

  function seedRows() {
    useMatrixMapMeasurementStore.getState().setRows(
      'sample-a|sample-nl',
      ROWS.map((r) => ({
        ...(r as Record<string, unknown>),
        sample_display_name: String(r.sample_station_id),
        date_precision: 'exact',
        source_dra_citation: null,
      })) as never,
    );
  }

  it('pending -> no stats; ready with S3 -> excluded; missing -> baseline identical', () => {
    seedRows();
    render(<MatrixMapStatsShell />);
    // idle (nothing loaded yet): no statistics at all
    expect(screen.getByTestId('matrix-map-stats-release-pending')).toBeInTheDocument();
    expect(screen.queryByTestId('matrix-map-stats-s3-exclusion')).not.toBeInTheDocument();

    act(() => {
      useMatrixMapReleaseControlStore.setState({ status: 'loading' });
    });
    expect(screen.getByTestId('matrix-map-stats-release-pending')).toBeInTheDocument();

    act(() => {
      useMatrixMapReleaseControlStore.getState().setReleaseControl({
        'dra-s3': { dra_id: 'dra-s3', statistics_mode: 'S3', release_caveat: null, on_hold: false },
      });
    });
    // Rows fetched before the load settled keep their 'pending' classification until refetched.
    expect(screen.getByTestId('matrix-map-stats-release-pending')).toBeInTheDocument();
    act(() => seedRows()); // the refetch triggered by the settled load
    expect(screen.queryByTestId('matrix-map-stats-release-pending')).not.toBeInTheDocument();
    expect(screen.getByTestId('matrix-map-stats-s3-exclusion').textContent).toContain('Excluded rows: 1.');

    act(() => {
      useMatrixMapReleaseControlStore.getState().reset();
      useMatrixMapReleaseControlStore.setState({ status: 'missing', draStatus: 'missing' });
      seedRows();
    });
    expect(screen.queryByTestId('matrix-map-stats-release-pending')).not.toBeInTheDocument();
    expect(screen.queryByTestId('matrix-map-stats-s3-exclusion')).not.toBeInTheDocument();
  });
});
