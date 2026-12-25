import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { MatrixMapData, MatrixSample } from '@/app/(dashboard)/matrix-map/types';
import { useMatrixMapFilterStore } from '@/stores/matrix-map/filterStore';
import { useMatrixMapSelectionStore } from '@/stores/matrix-map/selectionStore';
import { MatrixMapRightPanel } from '../MatrixMapRightPanel';
import {
  EMPTY_LOCATION_ACCUMULATOR,
  accumulateLocations,
  buildSampleLocationLookup,
} from '../sampleLocation';

const rpcMock = vi.fn();

vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({
    schema: () => ({
      rpc: rpcMock,
    }),
  }),
}));

vi.mock('@/lib/admin-utils', () => ({
  checkCurrentUserAdminStatus: vi.fn(() => new Promise<boolean>(() => {})),
}));

const COPPER_ID = '11111111-1111-4111-8111-111111111111';
const LEAD_ID = '22222222-2222-4222-8222-222222222222';

function makeSample(over: Partial<MatrixSample> = {}): MatrixSample {
  return {
    id: 'sample-a',
    bnrrm_station_id: 1,
    station_id: 'STA-1',
    display_name: 'Station 1',
    geometry: { type: 'Point', coordinates: [-123, 49] },
    coordinate_quality_tier: 'high',
    coordinate_source: 'surveyed',
    classification: 'reference',
    classification_source: 'station_type',
    classification_rationale: null,
    classification_confidence: 'high',
    source_dra_id: 'dra-1',
    public: false,
    bc_region: 'Region',
    waterbody: 'Waterbody',
    waterbody_type: null,
    ...over,
  };
}

const MAP_DATA: MatrixMapData = {
  visible_samples: [
    makeSample({ id: 'sample-a', station_id: 'STA-1' }),
    makeSample({ id: 'sample-b', station_id: 'STA-2', classification: 'unknown' }),
  ],
  hidden_sample_count: 0,
  hidden_dra_count: 0,
  hidden_dra_ids: [],
  data_snapshot_version: 'test',
};

/** Location lookup for MAP_DATA's snapshot (as MatrixDashboard builds it). */
function lookupFor(data: MatrixMapData = MAP_DATA, unlocatedIds: string[] | null = null) {
  return buildSampleLocationLookup(
    accumulateLocations(EMPTY_LOCATION_ACCUMULATOR, data),
    data.data_snapshot_version,
    unlocatedIds === null ? null : { ids: unlocatedIds, confirmedForSnapshot: data.data_snapshot_version },
  );
}

function measurementRows() {
  return [
    {
      sample_id: 'sample-a',
      sample_station_id: 'STA-1',
      sample_event_id: 'event-a',
      event_date: '2026-01-02',
      measurement_id: 'measurement-a',
      medium: 'sediment',
      substance_id: COPPER_ID,
      substance_key: 'copper',
      substance_display_name: 'Copper',
      value: 12.5,
      unit: 'mg/kg',
      detection_limit: null,
      qualifier: null,
      censored: false,
      coordinate_quality_tier: 'high',
      classification: 'reference',
      source_dra_id: 'dra-1',
      source_dra_title: 'Source DRA',
    },
    {
      sample_id: 'sample-b',
      sample_station_id: 'STA-2',
      sample_event_id: 'event-b',
      event_date: '2026-01-03',
      measurement_id: 'measurement-b',
      medium: 'water',
      substance_id: LEAD_ID,
      substance_key: 'lead',
      substance_display_name: 'Lead',
      value: 4,
      unit: 'ug/L',
      detection_limit: null,
      qualifier: null,
      censored: false,
      coordinate_quality_tier: 'medium',
      classification: 'unknown',
      source_dra_id: 'dra-1',
      source_dra_title: 'Source DRA',
    },
  ];
}

function renderPanel(over: Partial<React.ComponentProps<typeof MatrixMapRightPanel>> = {}) {
  return render(
    <MatrixMapRightPanel
      initialMapData={MAP_DATA}
      substanceKey="copper"
      isFocused={false}
      onToggleFocus={vi.fn()}
      {...over}
    />,
  );
}

describe('MatrixMapRightPanel', () => {
  beforeEach(() => {
    rpcMock.mockReset();
    useMatrixMapSelectionStore.setState({
      selectedSampleId: null,
      selectedSampleIds: [],
      panRequestedSampleId: null,
      panRequestSeq: 0,
    });
    useMatrixMapFilterStore.getState().resetFilters();
  });

  it('renders the empty state without calling the RPC when no samples are selected', () => {
    renderPanel();
    expect(screen.getByTestId('matrix-map-right-panel-empty')).toBeInTheDocument();
    
    // Disclosure button should be present even when empty
    const filterBtn = screen.getByRole('button', { name: /Map & Data Filters/i });
    expect(filterBtn).toBeInTheDocument();
    expect(filterBtn).toHaveAttribute('aria-expanded', 'false');
    
    expect(rpcMock).not.toHaveBeenCalled();
  });

  it('toggles filter controls visibility and aria-expanded state', () => {
    renderPanel();
    
    const filterBtn = screen.getByRole('button', { name: /Map & Data Filters/i });
    expect(filterBtn).toHaveAttribute('aria-expanded', 'false');
    // Ensure the panel is present in the DOM but hidden
    const panel = document.getElementById('filter-controls-panel');
    expect(panel).toBeInTheDocument();
    expect(panel).toHaveAttribute('hidden');
    expect(screen.queryByRole('button', { name: /All substances/i })).not.toBeInTheDocument();
    
    fireEvent.click(filterBtn);
    expect(filterBtn).toHaveAttribute('aria-expanded', 'true');
    expect(filterBtn).toHaveAttribute('aria-controls', 'filter-controls-panel');
    expect(panel).not.toHaveAttribute('hidden');
    expect(screen.getByRole('button', { name: /All substances/i })).toBeInTheDocument();
    
    fireEvent.click(filterBtn);
    expect(filterBtn).toHaveAttribute('aria-expanded', 'false');
    expect(panel).toHaveAttribute('hidden');
    expect(screen.queryByRole('button', { name: /All substances/i })).not.toBeInTheDocument();
  });

  it('fetches measurements for selected samples and does not auto-filter to Calculator substance', async () => {
    rpcMock.mockResolvedValue({ data: measurementRows(), error: null });
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: ['sample-a', 'sample-b'],
      selectedSampleId: 'sample-a',
    });

    renderPanel({ substanceKey: 'copper' });

    await waitFor(() => {
      expect(screen.getByText('Copper')).toBeInTheDocument();
      expect(screen.getByText('Lead')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: /Map & Data Filters/i }));
    expect(rpcMock).toHaveBeenCalledWith('fetch_measurements_for_samples', {
      p_sample_ids: ['sample-a', 'sample-b'],
    });
  });

  it('shows latitude, longitude and the location quality next to them in the Coordinates column', async () => {
    rpcMock.mockResolvedValue({ data: measurementRows(), error: null });
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: ['sample-a', 'sample-b'],
      selectedSampleId: null,
    });
    const data: MatrixMapData = {
      ...MAP_DATA,
      visible_samples: [
        makeSample({ id: 'sample-a', station_id: 'STA-1', geometry: { type: 'Point', coordinates: [-123.1234567, 49.7654321] } }),
        makeSample({ id: 'sample-b', station_id: 'STA-2', coordinate_quality_tier: 'medium', geometry: { type: 'Point', coordinates: [-122.5, 48.25] } }),
      ],
    };

    renderPanel({ locationLookup: lookupFor(data) });

    await screen.findByText('Copper');
    const scrollRegion = screen.getByTestId('matrix-map-measurement-table-scroll');
    expect(within(scrollRegion).getByRole('columnheader', { name: 'Coordinates' })).toBeInTheDocument();
    const cells = within(scrollRegion).getAllByTestId('matrix-map-row-location');
    // Latitude first, from GeoJSON [longitude, latitude]; up to 5 decimals in the cell.
    expect(cells[0]).toHaveTextContent('49.76543, -123.12346');
    expect(cells[0]).toHaveTextContent('Surveyed');
    expect(cells[1]).toHaveTextContent('48.25, -122.5');
    expect(cells[1]).toHaveTextContent('Approximate site centroid');
  });

  it('without a current location lookup every row reads Location unavailable (fail closed)', async () => {
    rpcMock.mockResolvedValue({ data: measurementRows(), error: null });
    useMatrixMapSelectionStore.setState({ selectedSampleIds: ['sample-a', 'sample-b'], selectedSampleId: null });

    renderPanel();

    await screen.findByText('Copper');
    const cells = within(screen.getByTestId('matrix-map-measurement-table-scroll')).getAllByTestId('matrix-map-row-location');
    expect(cells.map((c) => c.getAttribute('data-location-state'))).toEqual(['unavailable', 'unavailable']);
    expect(cells[0]).toHaveTextContent('Location unavailable');
    expect(screen.getByTestId('matrix-map-measurement-source-summary-warnings')).toHaveTextContent('Coordinates unavailable for 2 rows');
  });

  it('searches, selects, chips, and clears substance filters', async () => {
    rpcMock.mockResolvedValue({ data: measurementRows(), error: null });
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: ['sample-a', 'sample-b'],
      selectedSampleId: null,
    });

    renderPanel();

    await screen.findByText('Copper');
    fireEvent.click(screen.getByRole('button', { name: /Map & Data Filters/i }));
    fireEvent.click(screen.getByRole('button', { name: /All substances/i }));
    fireEvent.change(screen.getByLabelText(/Search substances/i), {
      target: { value: 'lead' },
    });
    fireEvent.click(screen.getByLabelText('Lead'));

    expect(screen.getByText('1 selected')).toBeInTheDocument();
    expect(within(screen.getByTestId('matrix-map-measurement-table-scroll')).queryByText('Copper')).not.toBeInTheDocument();
    expect(within(screen.getByTestId('matrix-map-measurement-table-scroll')).getByText('Lead')).toBeInTheDocument();
    expect(useMatrixMapFilterStore.getState().filterState.substance_ids).toEqual([LEAD_ID]);

    fireEvent.click(screen.getByRole('button', { name: /^Clear$/i }));
    const table = screen.getByTestId('matrix-map-measurement-table-scroll');
    await waitFor(() => {
      expect(within(table).getByText('Copper')).toBeInTheDocument();
      expect(within(table).getByText('Lead')).toBeInTheDocument();
    });
  });

  it('filters to the Calculator substance only when the shortcut is clicked', async () => {
    rpcMock.mockResolvedValue({ data: measurementRows(), error: null });
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: ['sample-a', 'sample-b'],
      selectedSampleId: null,
    });

    renderPanel({ substanceKey: 'copper' });

    await screen.findByText('Lead');
    fireEvent.click(screen.getByRole('button', { name: /Map & Data Filters/i }));
    fireEvent.click(screen.getByRole('button', { name: /All substances/i }));
    fireEvent.click(screen.getByRole('button', { name: /Filter to Calculator substance/i }));

    const table = screen.getByTestId('matrix-map-measurement-table-scroll');
    expect(within(table).getByText('Copper')).toBeInTheDocument();
    expect(within(table).queryByText('Lead')).not.toBeInTheDocument();
    expect(useMatrixMapFilterStore.getState().filterState.substance_ids).toEqual([COPPER_ID]);
  });

  it('uses a dedicated scroll container with sticky table headers', async () => {
    rpcMock.mockResolvedValue({ data: measurementRows(), error: null });
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: ['sample-a', 'sample-b'],
      selectedSampleId: null,
    });

    renderPanel();

    await screen.findByText('Copper');
    fireEvent.click(screen.getByRole('button', { name: /Map & Data Filters/i }));
    const scrollRegion = screen.getByTestId('matrix-map-measurement-table-scroll');
    expect(scrollRegion.className).toContain('overflow-auto');
    expect(screen.getByRole('columnheader', { name: 'Sample' }).className).toContain('sticky');
  });

  it('focus toggle preserves filter state, active row, and multi-sample selection across rerender', async () => {
    const onToggleFocus = vi.fn();
    rpcMock.mockResolvedValue({ data: measurementRows(), error: null });
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: ['sample-a', 'sample-b'],
      selectedSampleId: null,
    });

    const { rerender } = renderPanel({ isFocused: false, onToggleFocus });

    await screen.findByText('Copper');
    fireEvent.click(screen.getByRole('button', { name: /Map & Data Filters/i }));
    fireEvent.click(screen.getByRole('button', { name: /All substances/i }));
    fireEvent.click(screen.getByLabelText('Copper'));
    await act(async () => {
      fireEvent.click(screen.getByText('STA-1'));
    });
    fireEvent.click(screen.getByRole('button', { name: /Focus measurement workbench/i }));

    expect(onToggleFocus).toHaveBeenCalledTimes(1);
    rerender(
      <MatrixMapRightPanel
        initialMapData={MAP_DATA}
        substanceKey="copper"
        isFocused
        onToggleFocus={onToggleFocus}
      />,
    );

    expect(within(screen.getByTestId('matrix-map-measurement-table-scroll')).getByText('Copper')).toBeInTheDocument();
    expect(useMatrixMapFilterStore.getState().filterState.substance_ids).toEqual([COPPER_ID]);
    expect(useMatrixMapSelectionStore.getState().selectedSampleIds).toEqual(['sample-a', 'sample-b']);
    expect(screen.getByText('STA-1').closest('tr')?.className).toContain('bg-blue');
  });

  it('warns without dropping selected samples hidden by filters', async () => {
    rpcMock.mockResolvedValue({ data: measurementRows(), error: null });
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: ['sample-a', 'sample-b'],
      selectedSampleId: null,
    });

    renderPanel();

    await screen.findByText('Copper');
    fireEvent.click(screen.getByRole('button', { name: /Map & Data Filters/i }));
    fireEvent.click(screen.getByRole('button', { name: /All substances/i }));
    fireEvent.click(screen.getByLabelText('Copper'));

    expect(screen.getByText(/1 selected sample is outside the active filters/)).toBeInTheDocument();
    expect(useMatrixMapSelectionStore.getState().selectedSampleIds).toEqual(['sample-a', 'sample-b']);
  });

  // Phase 0: disabled chips for media absent from rows.
  it('disables medium chips for media not present in any row', async () => {
    // fixture has sediment (sample-a) and water (sample-b) -- toxicity and
    // community have no rows, so those chips should be disabled.
    rpcMock.mockResolvedValue({ data: measurementRows(), error: null });
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: ['sample-a', 'sample-b'],
      selectedSampleId: null,
    });

    renderPanel();

    await screen.findByText('Copper');
    fireEvent.click(screen.getByRole('button', { name: /Map & Data Filters/i }));

    const sedimentChip = screen.getByRole('button', { name: /^sediment$/i });
    const waterChip = screen.getByRole('button', { name: /^water$/i });
    // toxicity, community, and soil have no rows -> disabled with (none) suffix
    const toxicityChip = screen.getByRole('button', { name: /toxicity/i });
    const communityChip = screen.getByRole('button', { name: /community/i });
    const soilChip = screen.getByRole('button', { name: /soil/i });

    expect(sedimentChip).not.toBeDisabled();
    expect(waterChip).not.toBeDisabled();
    expect(toxicityChip).toBeDisabled();
    expect(communityChip).toBeDisabled();
    expect(soilChip).toBeDisabled();
    // Disabled chips carry the (none) suffix text
    expect(toxicityChip).toHaveTextContent('(none)');
    expect(communityChip).toHaveTextContent('(none)');
    expect(soilChip).toHaveTextContent('(none)');
  });

  it('selecting one medium leaves other present media enabled', async () => {
    rpcMock.mockResolvedValue({ data: measurementRows(), error: null });
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: ['sample-a', 'sample-b'],
      selectedSampleId: null,
    });

    renderPanel();

    await screen.findByText('Copper');
    fireEvent.click(screen.getByRole('button', { name: /Map & Data Filters/i }));
    // Click sediment chip to select it
    fireEvent.click(screen.getByRole('button', { name: /^sediment$/i }));

    // water also has rows -- it must remain enabled even though sediment is selected
    const waterChip = screen.getByRole('button', { name: /^water$/i });
    expect(waterChip).not.toBeDisabled();
  });

  it('selected-but-unavailable chip stays enabled so user can deselect', async () => {
    // RPC returns only water rows.
    rpcMock.mockResolvedValue({
      data: [measurementRows()[1]], // water row only
      error: null,
    });
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: ['sample-b'],
      selectedSampleId: null,
    });

    renderPanel();

    // Wait for measurements to arrive -- look for the water substance.
    await waitFor(() => {
      expect(rpcMock).toHaveBeenCalled();
    });

    // Now select sediment in the filter -- this makes it selected-but-unavailable
    // (the RPC only has water rows). Chip must remain enabled for deselect.
    fireEvent.click(screen.getByRole('button', { name: /Map & Data Filters/i }));
    useMatrixMapFilterStore.getState().setFilterState({ mediums: ['sediment'] });

    // sediment has no rows in the dataset, but it IS in filterState.mediums.
    // The caller excludes selected values from disabledValues, so sediment
    // should not be in the disabled list -> chip enabled, no (none) suffix.
    await waitFor(() => {
      const sedimentChip = screen.getByRole('button', { name: /^sediment$/i });
      expect(sedimentChip).not.toBeDisabled();
      expect(sedimentChip).not.toHaveTextContent('(none)');
    });
  });

  it('disables all unselected chips while a new selection is refetching (no stale rows)', async () => {
    // codex 5.5 P2 regression lock: after a selection CHANGE, `rows` still
    // holds the previous selection's data until the new RPC resolves.
    // availableMedia must gate on isLoading so chips fall back to the
    // all-disabled loading state instead of reflecting stale rows.
    rpcMock.mockResolvedValueOnce({ data: measurementRows(), error: null });
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: ['sample-a', 'sample-b'],
      selectedSampleId: null,
    });

    renderPanel();
    await screen.findByText('Copper');
    fireEvent.click(screen.getByRole('button', { name: /Map & Data Filters/i }));
    expect(screen.getByRole('button', { name: /^sediment$/i })).not.toBeDisabled();

    // Change the selection; the new fetch never resolves -> loading window.
    rpcMock.mockReturnValueOnce(new Promise(() => {}));
    act(() => {
      useMatrixMapSelectionStore.setState({
        selectedSampleIds: ['sample-b'],
        selectedSampleId: null,
      });
    });

    // During the refetch, previously-available media must be disabled too.
    // NOTE: disabled chips gain the " (none)" suffix, which changes their
    // accessible name -- match by prefix, not exact name.
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^sediment/i })).toBeDisabled();
      expect(screen.getByRole('button', { name: /^water/i })).toBeDisabled();
    });
  });

  it('renders an error instead of staying loading when the RPC throws', async () => {
    rpcMock.mockRejectedValue(new Error('network down'));
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: ['sample-a'],
      selectedSampleId: 'sample-a',
    });

    renderPanel();

    await waitFor(() => {
      expect(screen.getByText(/Measurements for this selection could not be loaded/)).toBeInTheDocument();
    });
    expect(screen.queryByText(/Loading measurements/)).not.toBeInTheDocument();
  });

  // Regression set for censoring status: row.censored is boolean | null. A two-state
  // ternary rendered a null (unknown) status as the confident word "Detected", which is
  // an assertion the data does not support. The Result column now carries that status: a
  // censored row without a consistent "<" and limit, and a null status, are never shown as a
  // plain detected value. These tests are a set: null is the regression guard, the others prove
  // the known cases.
  async function resultCellFor(over: Record<string, unknown>) {
    rpcMock.mockResolvedValue({ data: [{ ...measurementRows()[0], ...over }], error: null });
    useMatrixMapSelectionStore.setState({ selectedSampleIds: ['sample-a'], selectedSampleId: null });
    renderPanel();
    await screen.findByText('Copper');
    return within(screen.getByTestId('matrix-map-measurement-table-scroll')).getByTestId('matrix-map-row-result');
  }

  it('censored true with a consistent "<" and limit reads "<limit", never the plain value', async () => {
    const cell = await resultCellFor({ censored: true, qualifier: '<', detection_limit: 0.5, value: 0.5 });
    expect(cell).toHaveTextContent('<0.5');
    expect(cell.getAttribute('data-result-kind')).toBe('less_than');
  });

  it('censored true without a qualifier or limit reads "Check result", not a detection', async () => {
    const cell = await resultCellFor({ censored: true });
    expect(cell).toHaveTextContent('Check result');
    expect(cell).not.toHaveTextContent('12.5');
  });

  it('censored false shows the received value once', async () => {
    const cell = await resultCellFor({ censored: false });
    expect(cell).toHaveTextContent(/^12\.5$/);
    expect(cell.getAttribute('data-result-kind')).toBe('measured');
  });

  it('censored null reads "Status unknown", not the value as a detection', async () => {
    const cell = await resultCellFor({ censored: null });
    expect(cell).toHaveTextContent('Status unknown');
    expect(cell).not.toHaveTextContent('12.5');
  });

  it('row click opens the record details and never pans or changes the selection; Show on map pans on request', async () => {
    rpcMock.mockResolvedValue({ data: [measurementRows()[0]], error: null });
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: ['sample-a'],
      selectedSampleId: null,
    });

    renderPanel({ locationLookup: lookupFor() });
    await screen.findByText('Copper');

    await act(async () => {
      fireEvent.click(screen.getByText('STA-1'));
    });
    const region = screen.getByTestId('matrix-map-measurements-record-detail');
    expect(region).toBeVisible();
    expect(within(region).getByTestId('matrix-map-measurements-record-title')).toHaveTextContent('Copper at STA-1, 2026-01-02');
    expect(useMatrixMapSelectionStore.getState().panRequestSeq).toBe(0);
    expect(useMatrixMapSelectionStore.getState().panRequestedSampleId).toBeNull();
    expect(useMatrixMapSelectionStore.getState().selectedSampleIds).toEqual(['sample-a']);

    await act(async () => {
      fireEvent.click(within(region).getByRole('button', { name: 'Show on map' }));
    });
    expect(useMatrixMapSelectionStore.getState().panRequestedSampleId).toBe('sample-a');
    expect(useMatrixMapSelectionStore.getState().panRequestSeq).toBe(1);
    expect(useMatrixMapSelectionStore.getState().selectedSampleIds).toEqual(['sample-a']);
  });

  it('an unlocated row opens its details, reads No location, and offers no Show on map action', async () => {
    rpcMock.mockResolvedValue({
      data: [{ ...measurementRows()[0], coordinate_quality_tier: null }],
      error: null,
    });
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: ['sample-a'],
      selectedSampleId: null,
    });

    renderPanel({ locationLookup: lookupFor({ ...MAP_DATA, visible_samples: [] }, ['sample-a']) });
    await screen.findByText('Copper');

    await act(async () => {
      fireEvent.click(screen.getByText('STA-1'));
    });
    const region = screen.getByTestId('matrix-map-measurements-record-detail');
    expect(within(region).getByTestId('matrix-map-measurements-record-location')).toHaveTextContent('No location');
    expect(within(region).queryByRole('button', { name: 'Show on map' })).toBeNull();
    expect(useMatrixMapSelectionStore.getState().panRequestedSampleId).toBeNull();
    expect(useMatrixMapSelectionStore.getState().panRequestSeq).toBe(0);
    expect(useMatrixMapSelectionStore.getState().selectedSampleIds).toEqual(['sample-a']);
  });

  it('clears rendered measurement rows when the selection becomes empty', async () => {
    rpcMock.mockResolvedValue({ data: [measurementRows()[0]], error: null });
    useMatrixMapSelectionStore.setState({ selectedSampleIds: ['sample-a'], selectedSampleId: null });

    renderPanel();
    await screen.findByText('Copper');
    act(() => {
      useMatrixMapSelectionStore.getState().clearSampleSelection();
    });
    await waitFor(() => expect(screen.queryByText('Copper')).not.toBeInTheDocument());
    expect(screen.getByTestId('matrix-map-right-panel-empty')).toBeInTheDocument();
  });

  // DELIBERATELY NO print-reset test here. An earlier revision of this branch added
  // `print:max-h-none print:overflow-visible` to the measurement-table scroll container and
  // guarded it with a test asserting those classes on the rendered element. The test was
  // falsified two-sided and passed -- and it was still worthless, because this panel renders
  // only under `case 'Interactive Map'`, whose tabpanel in MatrixDashboard.tsx carries
  // `print:hidden`. The container never reaches paper, so the classes changed nothing and the
  // test certified a no-op.
  //
  // The lesson is about the ASSERTION, not this component: a class-string assertion proves a
  // class is written down. It cannot see an ancestor that removes the element from print, and
  // jsdom has no layout engine to reveal that. Print behaviour is only demonstrable at runtime
  // (see the sweep in e2e/ssd-workbench.spec.ts, which measures real layout). Do not re-add a
  // class-level print assertion here believing it guards printing.
});
