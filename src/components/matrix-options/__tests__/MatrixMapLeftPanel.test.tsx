// PR-MAP-10 tests: live identify-tool list in the matrix-options
// left "Selection Stats" panel. Locks the empty-state-vs-live swap
// behavior and the store wiring so future cleanup passes do not
// silently regress identify routing back to map-popup-only.
//
// REGRESSION discipline (per cross_project_never_delete_regression_tests_during_cleanup):
// do NOT remove these without explicit deletion of the corresponding feature.
//
// Phase 0 redesign (panel-redesign-2026-06-05):
//   - Substance card and medium radio card REMOVED from the left panel (both
//     features moved to the right panel). The tests that asserted on
//     matrix-map-left-panel-substance and the sediment/water/toxicity radio
//     buttons are removed here because the FEATURES themselves are deleted --
//     this is the permitted exception under the regression discipline.
//   - substanceKey prop dropped from renderPanel() helper.
//   - MatrixMapStatsShell placeholder assertions added.

import React from 'react';
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import type { IdentifiedFeature } from '@/lib/maps/wms-identify';
import type { MatrixMapData, MatrixSample, UnlocatedSample } from '@/app/(dashboard)/matrix-map/types';
import { useMatrixMapIdentifyStore } from '@/stores/matrix-map/identifyStore';
import { useMatrixMapSelectionStore } from '@/stores/matrix-map/selectionStore';
import { useMatrixMapMeasurementStore } from '@/stores/matrix-map/measurementStore';
import type { MatrixMapMeasurementRow } from '@/stores/matrix-map/measurementStore';
import { useMatrixMapReleaseControlStore } from '@/stores/matrix-map/releaseControlStore';
import {
  MatrixMapLeftPanel,
  UNCLASSIFIED_ELIGIBILITY_TEXT,
  UNCLASSIFIED_INCLUDED_TEXT,
  UNCLASSIFIED_PENDING_TEXT,
  unclassifiedNoteText,
} from '../MatrixMapLeftPanel';

vi.mock('@/lib/admin-utils', () => ({
  checkCurrentUserAdminStatus: vi.fn(() => new Promise<boolean>(() => {})),
}));

function makeFeature(over: Partial<IdentifiedFeature> = {}): IdentifiedFeature {
  return {
    source: 'wms',
    layerKey: 'test-layer',
    layerLabel: 'Test Layer',
    properties: { name: 'Sample A', value: 42 },
    coordinates: { lat: 49.0, lng: -123.0 },
    capturedAt: 1737000000000,
    ...over,
  };
}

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
    makeSample({ id: 'ref-1', classification: 'reference' }),
    makeSample({ id: 'imp-1', classification: 'impacted', station_id: 'STA-2' }),
    makeSample({ id: 'unk-1', classification: 'unknown', station_id: 'STA-3' }),
  ],
  hidden_sample_count: 0,
  hidden_dra_count: 0,
  hidden_dra_ids: [],
  data_snapshot_version: 'test',
};

// Phase 0: substanceKey prop removed from the left panel; renderPanel
// no longer accepts or passes it.
function renderPanel() {
  return render(
    <MatrixMapLeftPanel
      initialMapData={MAP_DATA}
    />,
  );
}

describe('MatrixMapLeftPanel -- PR-MAP-10 identify list wiring', () => {
  beforeEach(() => {
    useMatrixMapIdentifyStore.setState({
      identifiedFeatures: [],
      primaryFeatureIndex: null,
    });
    useMatrixMapSelectionStore.setState({
      selectedSampleId: null,
      selectedSampleIds: [],
      panRequestedSampleId: null,
      panRequestSeq: 0,
    });
    useMatrixMapMeasurementStore.getState().clear();
  });

  it('renders the Selection Stats heading when no samples are selected', () => {
    renderPanel();
    expect(screen.getByText(/Selection & Stats/)).toBeInTheDocument();
  });

  it('renders the no-selection empty state when identifiedFeatures is empty', () => {
    renderPanel();
    expect(
      screen.getByTestId('matrix-map-left-panel-empty-state'),
    ).toBeInTheDocument();
    expect(screen.getByText(/No sample selected/i)).toBeInTheDocument();
  });

  it('replaces the empty state with IdentifiedFeaturesList when a single feature lands', () => {
    useMatrixMapIdentifyStore.setState({
      identifiedFeatures: [makeFeature({ layerLabel: 'Aquifers' })],
      primaryFeatureIndex: 0,
    });
    renderPanel();
    expect(
      screen.queryByTestId('matrix-map-left-panel-empty-state'),
    ).not.toBeInTheDocument();
    expect(screen.getByText('Aquifers')).toBeInTheDocument();
  });

  it('renders multi-hit IdentifiedFeaturesList with the count header and a Primary badge', () => {
    useMatrixMapIdentifyStore.setState({
      identifiedFeatures: [
        makeFeature({ layerLabel: 'Aquifers' }),
        makeFeature({ layerLabel: 'Watershed Groups' }),
      ],
      primaryFeatureIndex: 0,
    });
    renderPanel();
    expect(screen.getByText(/Identified Features \(2\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Primary/i)).toBeInTheDocument();
  });

  it('wires the clear callback to clearIdentifiedFeatures store mutation', () => {
    useMatrixMapIdentifyStore.setState({
      identifiedFeatures: [makeFeature()],
      primaryFeatureIndex: 0,
    });
    renderPanel();
    const clearButton = screen.getByLabelText(/clear identified/i);
    fireEvent.click(clearButton);
    expect(useMatrixMapIdentifyStore.getState().identifiedFeatures).toEqual([]);
    expect(useMatrixMapIdentifyStore.getState().primaryFeatureIndex).toBeNull();
  });

  // SPLIT from the original mixed test at ~144-159:
  //   - KEPT: composition-summary assertion (~153-155)
  //   - DROPPED: sediment-radio assertion (~156-158) -- the medium radio card
  //     was removed from the left panel in Phase 0 (moved to right panel chips).
  it('renders selected-sample composition counts', () => {
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: ['ref-1', 'imp-1', 'unk-1'],
      selectedSampleId: null,
    });
    useMatrixMapMeasurementStore.getState().setRows('ref-1|imp-1|unk-1', [
      makeMeasurementRow({ sample_id: 'ref-1', medium: 'sediment' }),
    ]);
    renderPanel();
    expect(screen.getByTestId('matrix-map-left-panel-selection-stats')).toBeInTheDocument();
    expect(screen.getByText('3 selected (1 reference, 1 impacted, 1 unknown)')).toBeInTheDocument();
    expect(screen.getByText(/1 selected station has unclassified status/)).toBeInTheDocument();
  });

  // S8 item C: the old text claimed unknown stations were EXCLUDED from UTL computation and
  // pointed at a non-interactive "Override ... here" span. stats.ts never excludes by
  // classification, so the claim was false. DB clarity: the follow-up text then said unclassified
  // stations ARE included, which is false whenever a release exclusion (S3) applies. The note now
  // separates classification from eligibility and points at the computed counts.
  it('separates classification from statistical eligibility (no EXCLUDED or included claim)', () => {
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: ['ref-1', 'unk-1'],
      selectedSampleId: null,
    });
    renderPanel();
    // No rows loaded yet: release state pending -> neither an inclusion nor an exclusion claim.
    expect(screen.getByTestId('matrix-map-left-panel-unclassified-note')).toHaveTextContent(UNCLASSIFIED_PENDING_TEXT);
    expect(screen.queryByText(/are included in the statistics/)).not.toBeInTheDocument();
    expect(screen.queryByText(/EXCLUDED/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Override their classification/)).not.toBeInTheDocument();
  });

  it('unclassified note follows the release state read with the rows', () => {
    const plain = [{ source_dra_id: 'dra-plain' }];
    const controlled = [{ source_dra_id: 'dra-held' }, { source_dra_id: 'dra-plain' }];
    const held = { dra_id: 'dra-held', statistics_mode: 'S3' as const, release_caveat: null, on_hold: true };
    // Deployment without release control, or no controlled row: the classification filter is the only lever.
    expect(unclassifiedNoteText(plain, { status: 'baseline' })).toBe(UNCLASSIFIED_INCLUDED_TEXT);
    expect(unclassifiedNoteText(plain, { status: 'ok', byDraId: { 'dra-held': held } })).toBe(UNCLASSIFIED_INCLUDED_TEXT);
    // Controlled rows: eligibility follows release state, never equated with classification.
    expect(unclassifiedNoteText(controlled, { status: 'ok', byDraId: { 'dra-held': held } })).toBe(UNCLASSIFIED_ELIGIBILITY_TEXT);
    expect(UNCLASSIFIED_ELIGIBILITY_TEXT).toContain('Classification does not decide statistical eligibility.');
    // Pending / unknown: no claim either way.
    expect(unclassifiedNoteText(controlled, { status: 'pending' })).toBe(UNCLASSIFIED_PENDING_TEXT);
    expect(unclassifiedNoteText(controlled, { status: 'unknown' })).toBe(UNCLASSIFIED_PENDING_TEXT);
    expect(unclassifiedNoteText(controlled, null)).toBe(UNCLASSIFIED_PENDING_TEXT);
  });

  it('deployment without release control: the classification sentence even after a fetch error', () => {
    useMatrixMapReleaseControlStore.getState().reset();
    useMatrixMapReleaseControlStore.setState({ status: 'missing' });
    useMatrixMapSelectionStore.setState({ selectedSampleIds: ['unk-1'], selectedSampleId: null });
    useMatrixMapMeasurementStore.getState().setError('unk-1', 'Synthetic fetch failure');
    renderPanel();
    expect(screen.getByTestId('matrix-map-left-panel-unclassified-note')).toHaveTextContent(UNCLASSIFIED_INCLUDED_TEXT);
    expect(screen.getByTestId('matrix-map-left-panel-unclassified-note').textContent).not.toMatch(/release/i);
    useMatrixMapReleaseControlStore.getState().reset();
  });

  it('controlled rows read with the selection win even when the store says release control is missing', () => {
    useMatrixMapReleaseControlStore.getState().reset();
    useMatrixMapReleaseControlStore.setState({ status: 'missing', draStatus: 'missing' });
    const held = { dra_id: 'dra-held', statistics_mode: 'S3' as const, release_caveat: null, on_hold: true };
    useMatrixMapSelectionStore.setState({ selectedSampleIds: ['unk-1'], selectedSampleId: null });
    useMatrixMapMeasurementStore.getState().setRows(
      'unk-1',
      [makeMeasurementRow({ sample_id: 'unk-1', source_dra_id: 'dra-held' } as never)],
      { status: 'ok', byDraId: { 'dra-held': held } },
    );
    renderPanel();
    expect(screen.getByTestId('matrix-map-left-panel-unclassified-note')).toHaveTextContent(UNCLASSIFIED_ELIGIBILITY_TEXT);
    useMatrixMapReleaseControlStore.getState().reset();
  });

  it('release store error or reload: no inclusion claim while Statistics are withheld or pending', () => {
    useMatrixMapReleaseControlStore.getState().reset();
    useMatrixMapSelectionStore.setState({ selectedSampleIds: ['unk-1'], selectedSampleId: null });
    useMatrixMapMeasurementStore.getState().setRows(
      'unk-1',
      [makeMeasurementRow({ sample_id: 'unk-1', source_dra_id: 'dra-plain' } as never)],
      { status: 'ok', byDraId: {} },
    );
    useMatrixMapReleaseControlStore.setState({ status: 'ready', draStatus: 'error' });
    renderPanel();
    const note = () => screen.getByTestId('matrix-map-left-panel-unclassified-note');
    expect(note()).toHaveTextContent(UNCLASSIFIED_PENDING_TEXT);
    act(() => useMatrixMapReleaseControlStore.setState({ status: 'loading', draStatus: 'ok' }));
    expect(note()).toHaveTextContent(UNCLASSIFIED_PENDING_TEXT);
    act(() => useMatrixMapReleaseControlStore.setState({ status: 'ready', draStatus: 'ok' }));
    expect(note()).toHaveTextContent(UNCLASSIFIED_INCLUDED_TEXT);
    useMatrixMapReleaseControlStore.getState().reset();
  });

  it('controlled rows during a release reload or DRA error: pending, never a promise of counts', () => {
    useMatrixMapReleaseControlStore.getState().reset();
    const held = { dra_id: 'dra-held', statistics_mode: 'S3' as const, release_caveat: null, on_hold: true };
    useMatrixMapSelectionStore.setState({ selectedSampleIds: ['unk-1'], selectedSampleId: null });
    useMatrixMapMeasurementStore.getState().setRows(
      'unk-1',
      [makeMeasurementRow({ sample_id: 'unk-1', source_dra_id: 'dra-held' } as never)],
      { status: 'ok', byDraId: { 'dra-held': held } },
    );
    useMatrixMapReleaseControlStore.setState({ status: 'loading', draStatus: 'ok' });
    renderPanel();
    const note = () => screen.getByTestId('matrix-map-left-panel-unclassified-note');
    expect(note()).toHaveTextContent(UNCLASSIFIED_PENDING_TEXT);
    act(() => useMatrixMapReleaseControlStore.setState({ status: 'ready', draStatus: 'error' }));
    expect(note()).toHaveTextContent(UNCLASSIFIED_PENDING_TEXT);
    act(() => useMatrixMapReleaseControlStore.setState({ status: 'ready', draStatus: 'ok' }));
    expect(note()).toHaveTextContent(UNCLASSIFIED_ELIGIBILITY_TEXT);
    useMatrixMapReleaseControlStore.getState().reset();
  });

  it('rows of a previous selection never drive the note for the current one', () => {
    useMatrixMapReleaseControlStore.getState().reset();
    // Release store settled, so only the selection key decides (idle would itself mean pending).
    useMatrixMapReleaseControlStore.setState({ status: 'ready', draStatus: 'ok' });
    const held = { dra_id: 'dra-held', statistics_mode: 'S3' as const, release_caveat: null, on_hold: true };
    useMatrixMapSelectionStore.setState({ selectedSampleIds: ['ref-1', 'unk-1'], selectedSampleId: null });
    // Store still holds the rows of the earlier selection 'ref-1' (key mismatch).
    useMatrixMapMeasurementStore.getState().setRows(
      'ref-1',
      [makeMeasurementRow({ sample_id: 'ref-1', source_dra_id: 'dra-plain' } as never)],
      { status: 'ok', byDraId: { 'dra-held': held } },
    );
    renderPanel();
    expect(screen.getByTestId('matrix-map-left-panel-unclassified-note')).toHaveTextContent(UNCLASSIFIED_PENDING_TEXT);
    // Rows for the current selection arrive: the note now follows them.
    act(() => {
      useMatrixMapMeasurementStore.getState().setRows(
        'ref-1|unk-1',
        [makeMeasurementRow({ sample_id: 'unk-1', source_dra_id: 'dra-held' } as never)],
        { status: 'ok', byDraId: { 'dra-held': held } },
      );
    });
    expect(screen.getByTestId('matrix-map-left-panel-unclassified-note')).toHaveTextContent(UNCLASSIFIED_ELIGIBILITY_TEXT);
  });

  // Phase 1: the stats-shell mounts MatrixMapSelectionStats.
  // When the measurement store has not fetched yet (selectedIdKey=''),
  // ready=false so the shell shows the loading state.
  it('renders the stats-shell when a selection is active (Phase 1: shows stats UI)', () => {
    // Release state resolved (migration absent); idle would show the release-pending notice instead.
    useMatrixMapReleaseControlStore.setState({ status: 'missing' });
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: ['ref-1'],
      selectedSampleId: 'ref-1',
    });
    renderPanel();
    expect(
      screen.getByTestId('matrix-map-left-panel-stats-shell'),
    ).toBeInTheDocument();
    // Phase 1: placeholder copy is gone; the shell renders MatrixMapSelectionStats.
    // With no fetch yet (selectedIdKey=''), ready=false -> loading state shown.
    expect(
      screen.queryByText('Detailed selection statistics will appear here.'),
    ).not.toBeInTheDocument();
    expect(
      screen.getByTestId('matrix-map-stats-loading'),
    ).toBeInTheDocument();
  });

  it('does not render the stats-shell when the empty state is shown', () => {
    renderPanel();
    expect(
      screen.queryByTestId('matrix-map-left-panel-stats-shell'),
    ).not.toBeInTheDocument();
  });
});

function makeMeasurementRow(over: Partial<MatrixMapMeasurementRow> = {}): MatrixMapMeasurementRow {
  return {
    sample_id: 'sample-a',
    sample_display_name: 'Station 1',
    sample_station_id: 'STA-1',
    sample_event_id: 'event-a',
    event_date: '2026-01-02',
    date_precision: 'exact',
    measurement_id: 'measurement-a',
    medium: 'sediment',
    substance_id: '11111111-1111-4111-8111-111111111111',
    substance_key: 'copper',
    substance_display_name: 'Copper',
    value: 12.5,
    unit: 'mg/kg',
    detection_limit: null,
    qualifier: null,
    censored: false,
    coordinate_quality_tier: 'high' as const,
    classification: 'reference' as const,
    source_dra_id: 'dra-1',
    source_dra_title: 'Source DRA',
    source_dra_citation: null,
    ...over,
  };
}


function makeUnlocated(over: Partial<UnlocatedSample> = {}): UnlocatedSample {
  return {
    id: 'unloc-1',
    bnrrm_station_id: null,
    station_id: 'NL-1',
    display_name: 'Synthetic No Location 1',
    geometry: null,
    coordinate_quality_tier: null,
    coordinate_state: 'unlocated',
    coordinate_source: 'none',
    classification: 'impacted',
    classification_source: 'steward',
    classification_rationale: null,
    classification_confidence: null,
    source_dra_id: 'dra-x',
    public: true,
    bc_region: null,
    waterbody: null,
    waterbody_type: null,
    ...over,
  };
}

describe('MatrixMapLeftPanel -- S8 No location group', () => {
  beforeEach(() => {
    useMatrixMapSelectionStore.setState({
      selectedSampleId: null,
      selectedSampleIds: [],
      panRequestedSampleId: null,
      panRequestSeq: 0,
    });
    useMatrixMapMeasurementStore.getState().clear();
  });

  it('renders no group when there are no unlocated samples (baseline unchanged)', () => {
    renderPanel();
    expect(screen.queryByTestId('matrix-map-left-panel-no-location-group')).not.toBeInTheDocument();
    expect(screen.queryByText(/No verified location/)).not.toBeInTheDocument();
  });

  it('lists unlocated samples with the explanatory line and selects through the shared store', () => {
    render(
      <MatrixMapLeftPanel
        initialMapData={MAP_DATA}
        unlocatedSamples={[makeUnlocated(), makeUnlocated({ id: 'unloc-2', display_name: 'Synthetic No Location 2' })]}
      />,
    );
    expect(screen.getByTestId('matrix-map-left-panel-no-location-group')).toBeInTheDocument();
    expect(screen.getByText('No verified location. Not shown on the map.')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Synthetic No Location 1'));
    expect(useMatrixMapSelectionStore.getState().selectedSampleIds).toEqual(['unloc-1']);
    // Selection of an unlocated sample resolves into the Selection summary (composition).
    expect(screen.getByText('1 selected (0 reference, 1 impacted, 0 unknown)')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Select all without location'));
    expect(useMatrixMapSelectionStore.getState().selectedSampleIds).toEqual(['unloc-1', 'unloc-2']);
  });

  it('select-all is offered only while the result fits the export selection limit (luna M8 P2-3)', () => {
    // 999 already selected + 2 unlocated = 1001 > 1000: select-all would make the CSV export fail.
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: Array.from({ length: 999 }, (_, i) => `sel-${i}`),
    });
    const two = [makeUnlocated(), makeUnlocated({ id: 'unloc-2', display_name: 'Synthetic No Location 2' })];
    const { unmount } = render(<MatrixMapLeftPanel initialMapData={MAP_DATA} unlocatedSamples={two} />);
    expect(screen.queryByText('Select all without location')).not.toBeInTheDocument();
    expect(screen.getByTestId('matrix-map-no-location-select-all-limit').textContent).toContain('1000');
    unmount();
    // Exactly at the limit (998 + 2 = 1000): offered.
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: Array.from({ length: 998 }, (_, i) => `sel-${i}`),
    });
    render(<MatrixMapLeftPanel initialMapData={MAP_DATA} unlocatedSamples={two} />);
    expect(screen.getByText('Select all without location')).toBeInTheDocument();
    expect(screen.queryByTestId('matrix-map-no-location-select-all-limit')).not.toBeInTheDocument();
  });

  it('already-selected unlocated ids count once toward the limit (Leg 1a M10 P3-1/P3-2)', () => {
    const two = [makeUnlocated(), makeUnlocated({ id: 'unloc-2', display_name: 'Synthetic No Location 2' })];
    // 998 others + unloc-1 already selected = 999; union with both unlocated = 1000 (a plain sum is 1001).
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: [...Array.from({ length: 998 }, (_, i) => `sel-${i}`), 'unloc-1'],
    });
    const { unmount } = render(<MatrixMapLeftPanel initialMapData={MAP_DATA} unlocatedSamples={two} />);
    expect(screen.getByText('Select all without location')).toBeInTheDocument();
    unmount();
    // Over the limit but every unlocated sample is already selected: no button and no limit message.
    useMatrixMapSelectionStore.setState({
      selectedSampleIds: [...Array.from({ length: 1000 }, (_, i) => `sel-${i}`), 'unloc-1', 'unloc-2'],
    });
    render(<MatrixMapLeftPanel initialMapData={MAP_DATA} unlocatedSamples={two} />);
    expect(screen.queryByText('Select all without location')).not.toBeInTheDocument();
    expect(screen.queryByTestId('matrix-map-no-location-select-all-limit')).not.toBeInTheDocument();
  });
});

describe('MatrixMapLeftPanel -- S8 unlocated load error (F2)', () => {
  const MSG = 'Samples without location could not be loaded.';
  it('shows the failure message only when the unlocated RPC errored, not when missing', () => {
    useMatrixMapReleaseControlStore.getState().reset();
    useMatrixMapReleaseControlStore.setState({ unlocatedStatus: 'missing' });
    const { unmount } = render(<MatrixMapLeftPanel initialMapData={MAP_DATA} />);
    expect(screen.queryByText(MSG)).not.toBeInTheDocument();
    act(() => useMatrixMapReleaseControlStore.setState({ unlocatedStatus: 'error' }));
    expect(screen.getByText(MSG)).toBeInTheDocument();
    unmount();
    useMatrixMapReleaseControlStore.getState().reset();
  });
});
