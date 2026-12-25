// Database reviewer table: result display, scoped sample locations, source labels and restrictions,
// and record details (disclosure, reset, focus, no implicit pan). Synthetic fixtures only (no real
// sources, sites, ids or caveats). Plain ASCII only.

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { MatrixMapData, MatrixSample, ReleaseControlledDra } from '@/app/(dashboard)/matrix-map/types';
import { useMatrixMapFilterStore } from '@/stores/matrix-map/filterStore';
import { useMatrixMapSelectionStore } from '@/stores/matrix-map/selectionStore';
import { useMatrixMapMeasurementStore } from '@/stores/matrix-map/measurementStore';
import { useMatrixMapReleaseControlStore } from '@/stores/matrix-map/releaseControlStore';
import { MatrixMapRightPanel } from '../MatrixMapRightPanel';
import {
  formatMeasurementResult,
  validLimitText,
  RESULT_CHECK,
  RESULT_LIMIT_UNAVAILABLE,
  RESULT_STATUS_UNKNOWN,
} from '../measurementResult';
import {
  EMPTY_LOCATION_ACCUMULATOR,
  accumulateLocations,
  buildSampleLocationLookup,
  formatLatLon,
  resolveSampleLocation,
} from '../sampleLocation';
import {
  MatrixMapSourceSummary,
  buildSourceIndex,
  isMachineStyleTitle,
  rowCueText,
  sharedRowCue,
  sourceLabel,
} from '../MatrixMapSourceSummary';
import { uniqueRowKeys } from '../MatrixMapRecordDetail';
import { coverageCatalogLabel, coverageLocationOf, coverageSourceItems } from '../MatrixMapCoverageView';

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

// ---------------------------------------------------------------------------------------------
// 1. Result display
// ---------------------------------------------------------------------------------------------

const r = (over: Partial<Parameters<typeof formatMeasurementResult>[0]>) =>
  formatMeasurementResult({ value: 1, detection_limit: null, qualifier: null, censored: false, ...over });

describe('Result display (formatMeasurementResult)', () => {
  it('ordinary detected values are shown once, as received; numeric zero is preserved', () => {
    expect(r({ value: 12.5 })).toMatchObject({ kind: 'measured', text: '12.5', qualifierNote: null });
    expect(r({ value: 0 })).toMatchObject({ kind: 'measured', text: '0' });
    expect(r({ value: '0.0' })).toMatchObject({ kind: 'measured', text: '0.0' });
    expect(r({ value: '1.20' })).toMatchObject({ kind: 'measured', text: '1.20' });
    expect(r({ value: -0.3 })).toMatchObject({ kind: 'measured', text: '-0.3' });
  });

  it('a limit alone never makes a confirmed detect a non-detect', () => {
    expect(r({ value: 3, detection_limit: 0.5 })).toMatchObject({ kind: 'measured', text: '3' });
    expect(r({ value: 0.5, detection_limit: 0.5 })).toMatchObject({ kind: 'measured', text: '0.5' });
  });

  it('a meaningful non-censor qualifier stays visible next to the value', () => {
    expect(r({ value: 4.2, qualifier: ' J ' })).toMatchObject({ kind: 'measured', text: '4.2', qualifierNote: 'J' });
  });

  it('left-censored: exact "<" + valid limit uses the limit and keeps its lexical digits', () => {
    expect(r({ censored: true, qualifier: '<', detection_limit: '0.050', value: null }).text).toBe('<0.050');
    expect(r({ censored: true, qualifier: ' < ', detection_limit: 0.05, value: 0.05 }).text).toBe('<0.05');
    // JSON already reduced 0.050 to 0.05: never reconstruct trailing zeros.
    expect(r({ censored: true, qualifier: '<', detection_limit: 0.05, value: '0.050' }).text).toBe('<0.05');
    expect(r({ censored: true, qualifier: '<', detection_limit: '1e-3', value: 0.001 }).text).toBe('<1e-3');
    expect(r({ censored: true, qualifier: '<', detection_limit: 0.05, value: null }).kind).toBe('less_than');
    // The helper default value (1) differs from the limit: a conflict, never formatted.
    expect(r({ censored: true, qualifier: '<', detection_limit: 0.05 }).kind).toBe('check');
  });

  it('never substitutes zero or half the limit, and never uses the value as a missing limit', () => {
    for (const out of [
      r({ censored: true, qualifier: '<', detection_limit: null, value: 0.05 }),
      r({ censored: true, qualifier: '<', detection_limit: '', value: 0.05 }),
      r({ censored: true, qualifier: '<', detection_limit: '  ', value: 0.05 }),
    ]) {
      expect(out.kind).toBe('limit_unavailable');
      expect(out.text).toBe(RESULT_LIMIT_UNAVAILABLE);
      expect(out.text).not.toMatch(/0\.05|0\.025|^0$/);
    }
  });

  it('invalid limits (zero, negative, non-numeric, signed, infinite) read "Limit unavailable"', () => {
    for (const limit of [0, -1, 'abc', '<0.5', '+0.5', Number.POSITIVE_INFINITY, Number.NaN, '0']) {
      expect(r({ censored: true, qualifier: '<', detection_limit: limit as never, value: null }).text).toBe(RESULT_LIMIT_UNAVAILABLE);
    }
    expect(validLimitText('0.050')).toBe('0.050');
    expect(validLimitText(0.05)).toBe('0.05');
  });

  it('a value that differs from the limit without established semantics is a conflict', () => {
    expect(r({ censored: true, qualifier: '<', detection_limit: 0.05, value: 0.1 }).text).toBe(RESULT_CHECK);
    expect(r({ censored: true, qualifier: '<', detection_limit: 0.05, value: 'ND' }).text).toBe(RESULT_CHECK);
  });

  it('duplicate, malformed and unsupported operators are never formatted', () => {
    for (const qualifier of ['<<', '< <', '<=', '>', '>=', '=', 'U', 'ND']) {
      const out = r({ censored: true, qualifier, detection_limit: 0.05, value: 0.05 });
      expect(out.text).toBe(RESULT_CHECK);
      expect(out.text).not.toContain('<<');
    }
    expect(r({ censored: true, qualifier: null, detection_limit: 0.05, value: 0.05 }).text).toBe(RESULT_CHECK);
    expect(r({ censored: true, qualifier: '', detection_limit: 0.05, value: 0.05 }).text).toBe(RESULT_CHECK);
  });

  it('conflicting fields: an operator or operator value on a not-censored row is checked, not shown', () => {
    expect(r({ censored: false, qualifier: '<', value: 0.05 }).text).toBe(RESULT_CHECK);
    expect(r({ censored: false, value: '<0.05' }).text).toBe(RESULT_CHECK);
    expect(r({ censored: false, value: null }).text).toBe(RESULT_CHECK);
    expect(r({ censored: false, value: '' }).text).toBe(RESULT_CHECK);
  });

  it('nullable censoring status reads "Status unknown", never a plain value', () => {
    const out = r({ censored: null, value: 7 });
    expect(out.kind).toBe('status_unknown');
    expect(out.text).toBe(RESULT_STATUS_UNKNOWN);
    expect(out.text).not.toContain('7');
    expect(r({ censored: null, qualifier: '<', detection_limit: 0.5, value: 0.5 }).text).toBe(RESULT_STATUS_UNKNOWN);
  });
});

// ---------------------------------------------------------------------------------------------
// 2. Sample location lookup
// ---------------------------------------------------------------------------------------------

function sample(over: Partial<MatrixSample> = {}): MatrixSample {
  return {
    id: 'sample-1', bnrrm_station_id: null, station_id: 'STA-1', display_name: 'Synthetic Station',
    geometry: { type: 'Point', coordinates: [-120.5, 50.25] }, coordinate_quality_tier: 'high',
    coordinate_source: 'synthetic', classification: 'unknown', classification_source: 'data_unknown',
    classification_rationale: null, classification_confidence: null, source_dra_id: 'dra-1', public: false,
    bc_region: null, waterbody: null, waterbody_type: null, ...over,
  };
}
const payload = (visible: MatrixSample[], snapshot = 'snap-1') => ({ visible_samples: visible, data_snapshot_version: snapshot });

describe('Sample location lookup', () => {
  it('shows latitude then longitude from GeoJSON [longitude, latitude]', () => {
    const lookup = buildSampleLocationLookup(accumulateLocations(EMPTY_LOCATION_ACCUMULATOR, payload([sample()])), 'snap-1', null);
    const loc = resolveSampleLocation(lookup, 'sample-1', 'high');
    expect(loc).toEqual({ state: 'located', point: { lat: 50.25, lon: -120.5, tier: 'high' }, onMap: true });
    expect(formatLatLon({ lat: 50.25, lon: -120.5 })).toBe('50.25, -120.5');
    expect(formatLatLon({ lat: 49.1234567, lon: -123.7654321 })).toBe('49.12346, -123.76543');
  });

  it('an ordinary sample and a newly selected post-pan sample (later viewport payload, same snapshot) both resolve', () => {
    let acc = accumulateLocations(EMPTY_LOCATION_ACCUMULATOR, payload([sample()]));
    acc = accumulateLocations(acc, payload([sample({ id: 'sample-2', coordinate_quality_tier: 'medium', geometry: { type: 'Point', coordinates: [-121, 51] } })]));
    const lookup = buildSampleLocationLookup(acc, 'snap-1', null);
    // Both resolve; only the latest payload's sample is in the map's current data (it can pan there).
    expect(resolveSampleLocation(lookup, 'sample-1', 'high')).toMatchObject({ state: 'located', onMap: false });
    expect(resolveSampleLocation(lookup, 'sample-2', 'medium')).toEqual({ state: 'located', point: { lat: 51, lon: -121, tier: 'medium' }, onMap: true });
  });

  it('duplicate ids with different locations are a conflict, recorded before any de-duplication, and stay one', () => {
    const moved = sample({ geometry: { type: 'Point', coordinates: [-120.6, 50.25] } });
    let acc = accumulateLocations(EMPTY_LOCATION_ACCUMULATOR, payload([sample(), moved]));
    expect(resolveSampleLocation(buildSampleLocationLookup(acc, 'snap-1', null), 'sample-1', 'high').state).toBe('conflict');
    acc = accumulateLocations(acc, payload([sample()]));
    expect(resolveSampleLocation(buildSampleLocationLookup(acc, 'snap-1', null), 'sample-1', 'high').state).toBe('conflict');
    // Same id seen twice with the same location is not a conflict.
    const same = accumulateLocations(EMPTY_LOCATION_ACCUMULATOR, payload([sample(), sample()]));
    expect(resolveSampleLocation(buildSampleLocationLookup(same, 'snap-1', null), 'sample-1', 'high').state).toBe('located');
  });

  it('a conflict across two viewport payloads of the same snapshot is detected', () => {
    let acc = accumulateLocations(EMPTY_LOCATION_ACCUMULATOR, payload([sample()]));
    acc = accumulateLocations(acc, payload([sample({ coordinate_quality_tier: 'low' })]));
    expect(resolveSampleLocation(buildSampleLocationLookup(acc, 'snap-1', null), 'sample-1', 'low').state).toBe('conflict');
  });

  it('missing ids, invalid geometry and out-of-range points fail closed as unavailable', () => {
    const acc = accumulateLocations(
      EMPTY_LOCATION_ACCUMULATOR,
      payload([
        sample({ id: 'bad-1', geometry: { type: 'Point', coordinates: [Number.NaN, 50] } }),
        sample({ id: 'bad-2', geometry: { type: 'Point', coordinates: [50, 200] } as never }),
        sample({ id: 'bad-3', geometry: null as never }),
        sample({ id: 'bad-4', coordinate_quality_tier: 'surveyed' as never }),
      ]),
    );
    const lookup = buildSampleLocationLookup(acc, 'snap-1', null);
    for (const id of ['bad-1', 'bad-2', 'bad-3', 'bad-4', 'not-in-payload']) {
      expect(resolveSampleLocation(lookup, id, 'high').state).toBe('unavailable');
    }
  });

  it('a stale or unavailable snapshot gives no lookup at all; a new snapshot drops what was seen before', () => {
    const acc = accumulateLocations(EMPTY_LOCATION_ACCUMULATOR, payload([sample()]));
    expect(buildSampleLocationLookup(acc, 'snap-2', null)).toBeNull();
    expect(buildSampleLocationLookup(acc, 'unavailable', null)).toBeNull();
    expect(buildSampleLocationLookup(acc, null, null)).toBeNull();
    expect(resolveSampleLocation(null, 'sample-1', 'high').state).toBe('unavailable');
    const next = accumulateLocations(acc, payload([sample({ id: 'sample-2' })], 'snap-2'));
    const lookup = buildSampleLocationLookup(next, 'snap-2', null);
    expect(resolveSampleLocation(lookup, 'sample-1', 'high').state).toBe('unavailable');
    expect(resolveSampleLocation(lookup, 'sample-2', 'high').state).toBe('located');
    // A payload without a usable snapshot adds nothing.
    expect(accumulateLocations(next, payload([sample({ id: 'sample-3' })], 'unavailable'))).toBe(next);
  });

  it('No location only for a sample confirmed unlocated for this snapshot', () => {
    const acc = accumulateLocations(EMPTY_LOCATION_ACCUMULATOR, payload([sample()]));
    const confirmed = buildSampleLocationLookup(acc, 'snap-1', { ids: ['sample-u'], confirmedForSnapshot: 'snap-1' });
    expect(resolveSampleLocation(confirmed, 'sample-u', null).state).toBe('unlocated');
    // Confirmed against an older snapshot, or not confirmed: unavailable, never "No location".
    const stale = buildSampleLocationLookup(acc, 'snap-1', { ids: ['sample-u'], confirmedForSnapshot: 'snap-0' });
    expect(resolveSampleLocation(stale, 'sample-u', null).state).toBe('unavailable');
    expect(resolveSampleLocation(buildSampleLocationLookup(acc, 'snap-1', null), 'sample-u', null).state).toBe('unavailable');
  });

  it('located and unlocated at once, or a tier that disagrees with the row, is a conflict', () => {
    const acc = accumulateLocations(EMPTY_LOCATION_ACCUMULATOR, payload([sample()]));
    const both = buildSampleLocationLookup(acc, 'snap-1', { ids: ['sample-1'], confirmedForSnapshot: 'snap-1' });
    expect(resolveSampleLocation(both, 'sample-1', 'high').state).toBe('conflict');
    const lookup = buildSampleLocationLookup(acc, 'snap-1', { ids: ['sample-u'], confirmedForSnapshot: 'snap-1' });
    expect(resolveSampleLocation(lookup, 'sample-1', 'medium').state).toBe('conflict');
    expect(resolveSampleLocation(lookup, 'sample-1', null).state).toBe('conflict');
    expect(resolveSampleLocation(lookup, 'sample-u', 'high').state).toBe('conflict');
  });

  it('Coverage reports located / unlocated only; an unrecognised state is unavailable', () => {
    const acc = accumulateLocations(EMPTY_LOCATION_ACCUMULATOR, payload([sample()]));
    const lookup = buildSampleLocationLookup(acc, 'snap-1', { ids: ['sample-u'], confirmedForSnapshot: 'snap-1' });
    expect(coverageLocationOf(lookup, { sample_id: 'sample-1', coordinate_state: 'located' }).state).toBe('located');
    expect(coverageLocationOf(lookup, { sample_id: 'sample-u', coordinate_state: 'unlocated' }).state).toBe('unlocated');
    expect(coverageLocationOf(lookup, { sample_id: 'sample-1', coordinate_state: 'unlocated' }).state).toBe('conflict');
    expect(coverageLocationOf(lookup, { sample_id: 'sample-1', coordinate_state: 'other' }).state).toBe('unavailable');
  });
});

// ---------------------------------------------------------------------------------------------
// 3. Source labels and restrictions
// ---------------------------------------------------------------------------------------------

const dra = (over: Partial<ReleaseControlledDra>): ReleaseControlledDra => ({
  dra_id: 'dra-1', statistics_mode: 'S1', release_caveat: null, on_hold: false, ...over,
});

describe('Source labels and restrictions', () => {
  it('machine-style titles are never display names, tooltips or accessible labels', () => {
    for (const title of [
      'D_Synthetic_Report.pdf', 'folder/sub/file', 'C:\\data\\file', 'staging_cohort_v2',
      'abcdef0123456789abcdef', '0f8fad5b-d9cb-469f-a165-70867728950e', 'report.xlsx', '   ',
    ]) {
      expect(isMachineStyleTitle(title)).toBe(true);
      expect(sourceLabel({ draId: 'dra-x', title, ordinal: 3 })).toBe('Source 3');
    }
    for (const title of ['Synthetic Harbour Sediment Report (2010)', 'Data report: sediment, 2009-2012']) {
      expect(isMachineStyleTitle(title)).toBe(false);
      expect(sourceLabel({ draId: 'dra-x', title, ordinal: 3 })).toBe(title);
    }
  });

  it('a machine-style title is kept verbatim only under Technical details; the name uses a verified descriptor', () => {
    const technical = 'D_Synthetic_Table_7.pdf';
    const index = buildSourceIndex([
      { source_dra_id: 'dra-t', source_dra_title: technical, sample_id: 's1', medium: 'sediment' },
      { source_dra_id: 'dra-t', source_dra_title: technical, sample_id: 's2', medium: 'sediment' },
    ]);
    render(
      <MatrixMapSourceSummary scope="measurements" testId="sum" heading="Sources in this view" scopeText="scope"
        items={Array.from(index.values())} release={{ status: 'ok', byDraId: {} }} />,
    );
    const entry = within(screen.getByTestId('sum')).getByTestId('matrix-map-source-entry');
    expect(within(entry).getByTestId('matrix-map-source-name')).toHaveTextContent(/^Source 1$/);
    expect(entry).toHaveTextContent('sediment, 2 samples, 2 rows');
    expect(within(entry).getByTestId('matrix-map-source-ordinal').getAttribute('title')).toBeNull();
    const details = within(entry).getByTestId('matrix-map-source-details');
    expect(details).toHaveTextContent(`Original title${technical}`);
    // Outside the details, the technical name appears nowhere (text, title or aria attributes).
    const outside = entry.cloneNode(true) as HTMLElement;
    outside.querySelector('details')!.remove();
    expect(outside.outerHTML).not.toContain(technical);
  });

  it('differing titles or citations for one source id are all kept, never one chosen silently', () => {
    const index = buildSourceIndex([
      { source_dra_id: 'dra-x', source_dra_title: 'Synthetic Title A', source_dra_citation: 'Synthetic citation A' },
      { source_dra_id: 'dra-x', source_dra_title: 'Synthetic Title B', source_dra_citation: 'Synthetic citation B' },
    ]);
    render(
      <MatrixMapSourceSummary scope="measurements" testId="conf" heading="Sources in this view" scopeText="scope"
        items={Array.from(index.values())} release={{ status: 'ok', byDraId: {} }} />,
    );
    const entry = within(screen.getByTestId('conf')).getByTestId('matrix-map-source-entry');
    expect(within(entry).getByTestId('matrix-map-source-name')).toHaveTextContent(/^Source 1$/);
    expect(within(entry).getByTestId('matrix-map-source-metadata-conflict')).toBeInTheDocument();
    expect(within(entry).getByTestId('matrix-map-source-original-title')).toHaveTextContent('Synthetic Title ASynthetic Title B');
    expect(within(entry).getByTestId('matrix-map-source-citation')).toHaveTextContent('Synthetic citation ASynthetic citation B');
  });

  it('Coverage never shows the internal catalog key as the substance name', () => {
    expect(coverageCatalogLabel({ substance_display_name: null, substance_key: 'synthetic_key' })).toBe('Catalog name not provided');
    expect(coverageCatalogLabel({ substance_display_name: null, substance_key: null })).toBe('No catalog binding for this record');
    expect(coverageCatalogLabel({ substance_display_name: 'Synthetic Analyte', substance_key: 'synthetic_key' })).toBe('Synthetic Analyte');
  });

  it('Coverage keeps every distinct page title per source id and then uses the local label', () => {
    const items = coverageSourceItems(
      [{ source_dra_id: 'dra-x' }],
      [
        { source_dra_id: 'dra-x', source_dra_title: 'Synthetic Title A' },
        { source_dra_id: 'dra-x', source_dra_title: 'Synthetic Title B' },
        { source_dra_id: 'dra-x', source_dra_title: 'Synthetic Title A' },
      ],
    );
    expect(items[0].titles).toEqual(['Synthetic Title A', 'Synthetic Title B']);
    expect(sourceLabel(items[0])).toBe('Source 1');
  });

  it('rows of one source that mix a title with none are listed as partly missing, never shown as complete', () => {
    const index = buildSourceIndex([
      { source_dra_id: 'dra-m', source_dra_title: 'Synthetic Title A', source_dra_citation: 'Synthetic citation A' },
      { source_dra_id: 'dra-m', source_dra_title: null, source_dra_citation: null },
    ]);
    render(
      <MatrixMapSourceSummary scope="measurements" testId="mixed" heading="Sources in this view" scopeText="scope"
        items={Array.from(index.values())} release={{ status: 'ok', byDraId: {} }} />,
    );
    const entry = within(screen.getByTestId('mixed')).getByTestId('matrix-map-source-entry');
    expect(within(entry).getByTestId('matrix-map-source-name')).toHaveTextContent(/^Source 1$/);
    expect(within(entry).getByTestId('matrix-map-source-metadata-conflict')).toBeInTheDocument();
    expect(within(entry).getByTestId('matrix-map-source-original-title')).toHaveTextContent('Synthetic Title ANot provided for some rows of this source');
    expect(within(entry).getByTestId('matrix-map-source-citation')).toHaveTextContent('Synthetic citation ANot provided for some rows of this source');
  });

  it('Coverage page rows that mix a title with none are listed as partly missing', () => {
    const items = coverageSourceItems(
      [{ source_dra_id: 'dra-m' }],
      [
        { source_dra_id: 'dra-m', source_dra_title: 'Synthetic Title A' },
        { source_dra_id: 'dra-m', source_dra_title: null },
      ],
    );
    expect(items[0].titles).toEqual(['Synthetic Title A', null]);
    render(
      <MatrixMapSourceSummary scope="coverage" testId="cmix" heading="Sources in this view" scopeText="scope"
        items={items} release={{ status: 'ok', byDraId: {} }} />,
    );
    const entry = within(screen.getByTestId('cmix')).getByTestId('matrix-map-source-entry');
    expect(within(entry).getByTestId('matrix-map-source-name')).toHaveTextContent(/^Source 1$/);
    expect(within(entry).getByTestId('matrix-map-source-metadata-conflict')).toBeInTheDocument();
    expect(within(entry).getByTestId('matrix-map-source-original-title')).toHaveTextContent('Synthetic Title ANot provided for some rows of this source');
  });

  it('a row without a source id keeps any title it carries under technical details', () => {
    const index = buildSourceIndex([{ source_dra_id: null, source_dra_title: 'Synthetic Orphan Title' }]);
    render(
      <MatrixMapSourceSummary scope="measurements" testId="orph" heading="Sources in this view" scopeText="scope"
        items={Array.from(index.values())} release={{ status: 'ok', byDraId: {} }} />,
    );
    const entry = within(screen.getByTestId('orph')).getByTestId('matrix-map-source-entry');
    expect(within(entry).getByTestId('matrix-map-source-name')).toHaveTextContent('Source not recorded');
    expect(within(entry).getByTestId('matrix-map-source-original-title')).toHaveTextContent('Synthetic Orphan Title');
  });

  it('S1/S3 with and without hold: each restriction is stated independently', () => {
    const release = (d: ReleaseControlledDra) => ({ status: 'ok' as const, byDraId: { 'dra-1': d } });
    expect(rowCueText('dra-1', release(dra({ statistics_mode: 'S3', on_hold: true })))).toBe('On hold; Excluded from statistics');
    expect(rowCueText('dra-1', release(dra({ statistics_mode: 'S3', on_hold: false })))).toBe('Excluded from statistics');
    expect(rowCueText('dra-1', release(dra({ statistics_mode: 'S1', on_hold: true })))).toBe('On hold');
    expect(rowCueText('dra-1', release(dra({ statistics_mode: 'S1', on_hold: false })))).toBe('Release-controlled');
    expect(rowCueText('dra-2', release(dra({})))).toBe('');
    expect(rowCueText('dra-1', { status: 'baseline' })).toBe('');
  });

  it('a shared statement requires uniformity; an S3 source is never absorbed by an S1 or ordinary one (override-resistant)', () => {
    const map = {
      'dra-a': dra({ dra_id: 'dra-a', statistics_mode: 'S3', on_hold: false }),
      'dra-b': dra({ dra_id: 'dra-b', statistics_mode: 'S1', on_hold: true }),
    };
    const ok = { status: 'ok' as const, byDraId: map };
    expect(sharedRowCue(['dra-a', 'dra-a'], ok)).toBe('Excluded from statistics');
    expect(sharedRowCue(['dra-a', 'dra-b'], ok)).toBeNull();
    expect(sharedRowCue(['dra-a', 'dra-plain'], ok)).toBeNull();
    expect(sharedRowCue(['dra-plain', null], ok)).toBe('');
    // Pending and unknown are fail-closed: never a shared statement, every row keeps its own cue.
    expect(sharedRowCue(['dra-a'], { status: 'pending' })).toBeNull();
    expect(sharedRowCue(['dra-a'], { status: 'unknown' })).toBeNull();
    expect(rowCueText('dra-plain', { status: 'pending' })).toBe('Checking release state');
    expect(rowCueText('dra-plain', { status: 'unknown' })).toBe('Release state unknown');
  });
});

// ---------------------------------------------------------------------------------------------
// 4. Workbench table and record details
// ---------------------------------------------------------------------------------------------

const MAP_DATA: MatrixMapData = {
  visible_samples: [sample({ id: 'sample-a', station_id: 'STA-A' })],
  hidden_sample_count: 0, hidden_dra_count: 0, hidden_dra_ids: [], data_snapshot_version: 'snap-1',
};
const LONG_CAVEAT = `${'Synthetic long qualification sentence for wrapping. '.repeat(30)}End of caveat.`;

function wireRow(over: Record<string, unknown> = {}) {
  return {
    sample_id: 'sample-a', sample_station_id: 'STA-A', sample_event_id: 'event-a', event_date: '2026-02-03',
    measurement_id: 'm-1', medium: 'sediment', substance_id: '11111111-1111-4111-8111-111111111111',
    substance_key: 'synthetic', substance_display_name: 'Synthetic Substance', value: 5, unit: 'mg/kg',
    detection_limit: null, qualifier: null, censored: false, coordinate_quality_tier: 'high',
    classification: 'unknown', source_dra_id: 'dra-1', source_dra_title: 'Synthetic Source Title',
    source_dra_citation: 'Synthetic citation', ...over,
  };
}

function answer(rows: unknown[], dras: unknown[] = []) {
  useMatrixMapReleaseControlStore.getState().setReleaseControl({});
  rpcMock.mockImplementation(async (fn: string) =>
    fn === 'fetch_measurements_with_release_state'
      ? { data: { rows, release_controlled_dras: dras }, error: null }
      : { data: null, error: { code: 'PGRST202', message: 'Could not find the function' } },
  );
}

const LOOKUP = buildSampleLocationLookup(accumulateLocations(EMPTY_LOCATION_ACCUMULATOR, MAP_DATA), 'snap-1', null);

function renderPanel() {
  return render(
    <MatrixMapRightPanel initialMapData={MAP_DATA} substanceKey="synthetic" isFocused={false} onToggleFocus={vi.fn()} locationLookup={LOOKUP} />,
  );
}

describe('Workbench table and record details', () => {
  beforeEach(() => {
    rpcMock.mockReset();
    useMatrixMapSelectionStore.setState({ selectedSampleId: null, selectedSampleIds: ['sample-a'], panRequestedSampleId: null, panRequestSeq: 0 });
    useMatrixMapMeasurementStore.getState().clear();
    useMatrixMapFilterStore.getState().resetFilters();
    useMatrixMapReleaseControlStore.getState().reset();
  });

  it('default columns: Sample, Date, Substance, Result, Unit, Coordinates and Details only', async () => {
    answer([wireRow(), wireRow({ measurement_id: 'm-2', value: 6 })]);
    renderPanel();
    const table = await screen.findByRole('table');
    expect(within(table).getAllByRole('columnheader').map((h) => h.textContent)).toEqual([
      'Sample', 'Date', 'Substance', 'Result', 'Unit', 'Coordinates', 'Details',
    ]);
    for (const gone of ['DL Flag', 'Censoring', 'Coord Quality', 'Release notes', 'Source DRA']) {
      expect(within(table).queryByRole('columnheader', { name: gone })).toBeNull();
    }
  });

  it('repeated and missing measurement ids still give unique row keys and unique button names', async () => {
    const twin = wireRow({ measurement_id: null, value: 5 });
    answer([twin, { ...twin }, wireRow({ measurement_id: 'dup' }), wireRow({ measurement_id: 'dup' })]);
    renderPanel();
    const table = await screen.findByRole('table');
    const buttons = within(table).getAllByTestId('matrix-map-row-details');
    const names = buttons.map((b) => b.getAttribute('aria-label'));
    const ids = buttons.map((b) => b.id);
    expect(new Set(names).size).toBe(4);
    expect(new Set(ids).size).toBe(4);
    expect(uniqueRowKeys(['a', 'a', 'b'], (x) => x)).toEqual(['a#0', 'a#1', 'b#0']);
    fireEvent.click(buttons[1]);
    expect(buttons[1]).toHaveAttribute('aria-expanded', 'true');
    expect(buttons[0]).toHaveAttribute('aria-expanded', 'false');
  });

  it('text selection and nested controls never toggle the row; Escape closes and returns focus', async () => {
    answer([wireRow()]);
    renderPanel();
    const table = await screen.findByRole('table');
    const row = within(table).getAllByTestId('matrix-map-measurement-row')[0];
    const button = within(row).getByTestId('matrix-map-row-details');
    const region = screen.getByTestId('matrix-map-measurements-record-detail');
    // A drag-selection ending on the row is not a click to open.
    const selection = { isCollapsed: false, toString: () => 'Synthetic' } as unknown as Selection;
    const spy = vi.spyOn(window, 'getSelection').mockReturnValue(selection);
    fireEvent.click(within(row).getByText('Synthetic Substance'));
    expect(region).not.toBeVisible();
    spy.mockRestore();
    // A plain click (or tap) on the row opens the details.
    fireEvent.click(within(row).getByText('Synthetic Substance'));
    expect(region).toBeVisible();
    expect(button).toHaveAttribute('aria-expanded', 'true');
    // Interacting inside the details (nested controls, selecting text) does not collapse them.
    fireEvent.click(within(region).getByText('Technical details'));
    expect(region).toBeVisible();
    fireEvent.keyDown(region, { key: 'Escape' });
    expect(region).not.toBeVisible();
    expect(document.activeElement).toBe(button);
  });

  it('details show the received fields, the location with its quality, and the long caveat complete and wrapped', async () => {
    answer(
      [wireRow({ censored: true, qualifier: '<', detection_limit: '0.050', value: 0.05 })],
      [{ dra_id: 'dra-1', statistics_mode: 'S3', release_caveat: LONG_CAVEAT, on_hold: true }],
    );
    renderPanel();
    const table = await screen.findByRole('table');
    expect(within(table).getByTestId('matrix-map-row-result')).toHaveTextContent('<0.050');
    fireEvent.click(within(table).getByTestId('matrix-map-row-details'));
    const region = screen.getByTestId('matrix-map-measurements-record-detail');
    expect(within(region).getByTestId('matrix-map-record-detection-limit')).toHaveTextContent('0.050');
    expect(within(region).getByTestId('matrix-map-measurements-record-location')).toHaveTextContent(
      'Latitude 50.25, longitude -120.5',
    );
    expect(within(region).getByTestId('matrix-map-measurements-record-location')).toHaveTextContent('Surveyed.');
    const caveat = within(region).getByTestId('matrix-map-record-caveat-text');
    expect(caveat.textContent).toBe(LONG_CAVEAT);
    expect(caveat.className).toContain('whitespace-pre-wrap');
    expect(caveat.className).toContain('break-words');
    // The badges are individual elements.
    expect(within(region).getAllByTestId('matrix-map-source-badge').map((b) => b.textContent)).toEqual([
      'Release-controlled', 'On hold', 'Excluded from statistics', 'Caveat applies',
    ]);
  });

  it('details reset on page and filter changes, and rebind (fresh data) on a refetch of the same record', async () => {
    const rows = Array.from({ length: 120 }, (_, i) => wireRow({ measurement_id: `m-${i}`, value: i + 1 }));
    answer(rows);
    renderPanel();
    const table = await screen.findByRole('table');
    fireEvent.click(within(table).getAllByTestId('matrix-map-row-details')[0]);
    const region = screen.getByTestId('matrix-map-measurements-record-detail');
    expect(region).toBeVisible();
    // Page change (programmatic here: the pager is inert while details are open): closed, and nothing
    // stale on the next page. Focus was inside the details, so it lands on the table region.
    fireEvent.click(screen.getByRole('button', { name: 'Next', hidden: true }));
    expect(document.activeElement?.id).toBe('matrix-map-measurement-table-region');
    expect(region).not.toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Previous' }));
    expect(region).not.toBeVisible();
    // Open again, then a refetch (release state settles) returns the same record with a new value.
    fireEvent.click(within(screen.getByRole('table')).getAllByTestId('matrix-map-row-details')[0]);
    expect(region).toBeVisible();
    answer([wireRow({ measurement_id: 'm-0', value: 999 }), ...rows.slice(1)]);
    await act(async () => {
      useMatrixMapReleaseControlStore.setState({ settledSeq: useMatrixMapReleaseControlStore.getState().settledSeq + 1, status: 'ready' });
    });
    await waitFor(() => expect(within(region).getByTestId('matrix-map-record-value')).toHaveTextContent('999'));
    // Filter change: closed.
    act(() => {
      useMatrixMapFilterStore.getState().setFilterState({ mediums: ['water'] });
    });
    expect(region).not.toBeVisible();
  });

  it('a mixed-source table shows the Source column and per-row cues only on affected rows', async () => {
    answer(
      [
        wireRow({ measurement_id: 'm-1' }),
        wireRow({ measurement_id: 'm-2', source_dra_id: 'dra-2', source_dra_title: 'Synthetic Source Title', source_dra_citation: null }),
        wireRow({ measurement_id: 'm-3', source_dra_id: 'dra-3', source_dra_title: null, source_dra_citation: null }),
      ],
      [{ dra_id: 'dra-1', statistics_mode: 'S3', release_caveat: null, on_hold: false }],
    );
    renderPanel();
    const table = await screen.findByRole('table');
    expect(within(table).getByRole('columnheader', { name: 'Source' })).toBeInTheDocument();
    const rowsEls = within(table).getAllByTestId('matrix-map-measurement-row');
    expect(within(rowsEls[0]).getByTestId('matrix-map-row-release-cue')).toHaveTextContent('Excluded from statistics');
    expect(within(rowsEls[1]).queryByTestId('matrix-map-row-release-cue')).toBeNull();
    expect(within(rowsEls[2]).queryByTestId('matrix-map-row-release-cue')).toBeNull();
    const summary = screen.getByTestId('matrix-map-measurement-source-summary');
    const names = within(summary).getAllByTestId('matrix-map-source-name').map((n) => n.textContent);
    expect(names).toEqual(['Synthetic Source Title', 'Synthetic Source Title', 'Source 3']);
    expect(summary).toHaveTextContent('same title as Source 1; a different source');
    expect(summary).toHaveTextContent('title not provided in this response');
    // "On hold" is never said for a source without a verified hold.
    expect(summary.textContent).not.toContain('On hold');
  });

  it('warnings (always visible) summarize incomplete results and unavailable coordinates over all filtered rows', async () => {
    answer([
      wireRow({ measurement_id: 'm-1', censored: null }),
      wireRow({ measurement_id: 'm-2', censored: true, qualifier: '<', detection_limit: null }),
      wireRow({ measurement_id: 'm-3', sample_id: 'sample-off-map' }),
    ]);
    renderPanel();
    await screen.findByRole('table');
    const warnings = screen.getByTestId('matrix-map-measurement-source-summary-warnings');
    expect(warnings).toBeVisible();
    expect(warnings).toHaveTextContent('1 "Limit unavailable", 1 "Status unknown"');
    expect(warnings).toHaveTextContent('Coordinates unavailable for 1 row');
    // Visible while the summary is collapsed.
    expect(screen.getByTestId('matrix-map-measurement-source-summary-toggle')).toHaveAttribute('aria-expanded', 'false');
    const cells = within(screen.getByRole('table')).getAllByTestId('matrix-map-row-location');
    expect(cells.map((c) => c.getAttribute('data-location-state'))).toEqual(['located', 'located', 'unavailable']);
  });
});

// ---------------------------------------------------------------------------------------------
// 5. Review round 1 fixes: focus, Show on map, attribution, labels
// ---------------------------------------------------------------------------------------------

describe('Record details: focus, explicit pan and attribution', () => {
  beforeEach(() => {
    rpcMock.mockReset();
    useMatrixMapSelectionStore.setState({ selectedSampleId: null, selectedSampleIds: ['sample-a'], panRequestedSampleId: null, panRequestSeq: 0 });
    useMatrixMapMeasurementStore.getState().clear();
    useMatrixMapFilterStore.getState().resetFilters();
    useMatrixMapReleaseControlStore.getState().reset();
  });

  function renderWith(lookup: ReturnType<typeof buildSampleLocationLookup>) {
    return render(
      <>
        <button type="button">Outside control</button>
        <MatrixMapRightPanel initialMapData={MAP_DATA} substanceKey="synthetic" isFocused={false} onToggleFocus={vi.fn()} locationLookup={lookup} />
      </>,
    );
  }
  const bumpRelease = () =>
    act(async () => {
      useMatrixMapReleaseControlStore.setState({ settledSeq: useMatrixMapReleaseControlStore.getState().settledSeq + 1, status: 'ready' });
    });

  it('a same-context refetch never moves focus into the details (focus stays where the user put it)', async () => {
    answer([wireRow()]);
    renderWith(LOOKUP);
    const table = await screen.findByRole('table');
    fireEvent.click(within(table).getByTestId('matrix-map-row-details'));
    const outside = screen.getByRole('button', { name: 'Outside control' });
    outside.focus();
    answer([wireRow({ value: 77 })]);
    await bumpRelease();
    const region = screen.getByTestId('matrix-map-measurements-record-detail');
    await waitFor(() => expect(within(region).getByTestId('matrix-map-record-value')).toHaveTextContent('77'));
    expect(document.activeElement).toBe(outside);
  });

  it('focus inside the details stays there through a refetch (the area shows refreshing, never old values)', async () => {
    answer([wireRow()]);
    renderWith(LOOKUP);
    const table = await screen.findByRole('table');
    fireEvent.click(within(table).getByTestId('matrix-map-row-details'));
    const heading = document.getElementById('matrix-map-measurements-record-detail-heading')!;
    expect(document.activeElement).toBe(heading);
    let release: (v: unknown) => void = () => {};
    rpcMock.mockImplementation(() => new Promise((resolve) => { release = resolve; }));
    await bumpRelease();
    const region = screen.getByTestId('matrix-map-measurements-record-detail');
    expect(region).toBeVisible();
    expect(within(region).getByTestId('matrix-map-measurements-record-refreshing')).toBeInTheDocument();
    expect(within(region).queryByTestId('matrix-map-record-value')).toBeNull();
    expect(document.activeElement).toBe(heading);
    await act(async () => release({ data: { rows: [wireRow({ value: 88 })], release_controlled_dras: [] }, error: null }));
    await waitFor(() => expect(within(region).getByTestId('matrix-map-record-value')).toHaveTextContent('88'));
    expect(document.activeElement).toBe(heading);
  });

  it('focus returns to the heading only when the focused control inside was removed, never after a blur elsewhere', async () => {
    answer([wireRow()]);
    renderWith(LOOKUP);
    const table = await screen.findByRole('table');
    fireEvent.click(within(table).getByTestId('matrix-map-row-details'));
    const region = screen.getByTestId('matrix-map-measurements-record-detail');
    const close = within(region).getByRole('button', { name: 'Close record details' });
    // Blur to non-focusable content elsewhere (focus falls to body, the element stays in the page).
    close.focus();
    close.blur();
    expect(document.activeElement).toBe(document.body);
    answer([wireRow({ value: 6 })]);
    await bumpRelease();
    await waitFor(() => expect(within(region).getByTestId('matrix-map-record-value')).toHaveTextContent('6'));
    expect(document.activeElement).toBe(document.body);
    // Blur to nothing while Show on map stays in the page, then a refresh removes it: still no jump.
    let showOnMap = within(region).getByRole('button', { name: 'Show on map' });
    showOnMap.focus();
    showOnMap.blur();
    await act(async () => { await Promise.resolve(); });
    let hold: (v: unknown) => void = () => {};
    rpcMock.mockImplementation(() => new Promise((resolve) => { hold = resolve; }));
    await bumpRelease();
    await waitFor(() => expect(within(region).getByTestId('matrix-map-measurements-record-refreshing')).toBeInTheDocument());
    expect(document.activeElement).toBe(document.body);
    await act(async () => hold({ data: { rows: [wireRow()], release_controlled_dras: [] }, error: null }));
    await waitFor(() => expect(within(region).getByTestId('matrix-map-record-value')).toBeInTheDocument());
    // The focused control is removed by a refresh: focus returns to the heading.
    showOnMap = within(region).getByRole('button', { name: 'Show on map' });
    showOnMap.focus();
    let release: (v: unknown) => void = () => {};
    rpcMock.mockImplementation(() => new Promise((resolve) => { release = resolve; }));
    await bumpRelease();
    await waitFor(() => expect(within(region).getByTestId('matrix-map-measurements-record-refreshing')).toBeInTheDocument());
    expect(document.activeElement?.id).toBe('matrix-map-measurements-record-detail-heading');
    await act(async () => release({ data: { rows: [wireRow()], release_controlled_dras: [] }, error: null }));
  });

  it('closing by a page change after the user moved away from the details never moves focus', async () => {
    const rows = Array.from({ length: 120 }, (_, i) => wireRow({ measurement_id: `m-${i}`, value: i + 1 }));
    answer(rows);
    renderWith(LOOKUP);
    const table = await screen.findByRole('table');
    fireEvent.click(within(table).getAllByTestId('matrix-map-row-details')[0]);
    const region = screen.getByTestId('matrix-map-measurements-record-detail');
    within(region).getByRole('button', { name: 'Close record details' }).focus();
    // The user clicks non-focusable space: focus falls to the page body, the control stays.
    (document.activeElement as HTMLElement).blur();
    await act(async () => { await Promise.resolve(); });
    // A click that does not focus the button (as in some browsers) changes the page.
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(region).not.toBeVisible();
    expect(document.activeElement).toBe(document.body);
  });

  it('focus moved from the details to an outside control, then to the page body, never comes back on a page change', async () => {
    const rows = Array.from({ length: 120 }, (_, i) => wireRow({ measurement_id: `m-${i}`, value: i + 1 }));
    answer(rows);
    renderWith(LOOKUP);
    const table = await screen.findByRole('table');
    fireEvent.click(within(table).getAllByTestId('matrix-map-row-details')[0]);
    const region = screen.getByTestId('matrix-map-measurements-record-detail');
    within(region).getByRole('button', { name: 'Close record details' }).focus();
    const outside = screen.getByRole('button', { name: 'Outside control' });
    outside.focus();
    outside.blur();
    await act(async () => { await Promise.resolve(); });
    fireEvent.click(screen.getByRole('button', { name: 'Next', hidden: true }));
    expect(region).not.toBeVisible();
    expect(document.activeElement).toBe(document.body);
  });

  it('Tab and Shift+Tab wrap inside the open details, so focus never lands under them', async () => {
    answer([wireRow()]);
    renderWith(LOOKUP);
    const table = await screen.findByRole('table');
    fireEvent.click(within(table).getByTestId('matrix-map-row-details'));
    const region = screen.getByTestId('matrix-map-measurements-record-detail');
    const close = within(region).getByRole('button', { name: 'Close record details' });
    const showOnMap = within(region).getByRole('button', { name: 'Show on map' });
    const summaries = region.querySelectorAll('summary');
    const last = (summaries.length > 0 ? summaries[summaries.length - 1] : showOnMap) as HTMLElement;
    // Controls painted under the open details are inert (not focusable or clickable unseen).
    expect(screen.getByRole('button', { name: /Map & Data Filters/, hidden: true }).closest('[inert]')).not.toBeNull();
    expect(screen.getByTestId('matrix-map-measurement-source-summary').hasAttribute('inert')).toBe(true);
    expect(screen.getByTestId('matrix-map-measurement-table-block').hasAttribute('inert')).toBe(true);
    last.focus();
    fireEvent.keyDown(last, { key: 'Tab' });
    expect(document.activeElement).toBe(close);
    fireEvent.keyDown(close, { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(last);
    fireEvent.click(close);
    expect(screen.getByTestId('matrix-map-measurement-source-summary').hasAttribute('inert')).toBe(false);
    expect(screen.getByTestId('matrix-map-measurement-table-block').hasAttribute('inert')).toBe(false);
  });

  it('Show on map only for a located sample in the current map data; never for earlier-viewport, conflict or unavailable', async () => {
    const elsewhere = { visible_samples: [sample({ id: 'sample-z' })], data_snapshot_version: 'snap-1' };
    const cases: Array<[string, ReturnType<typeof buildSampleLocationLookup>, string]> = [
      ['earlier viewport', buildSampleLocationLookup(accumulateLocations(accumulateLocations(EMPTY_LOCATION_ACCUMULATOR, MAP_DATA), elsewhere), 'snap-1', null), 'located'],
      ['conflict', buildSampleLocationLookup(accumulateLocations(EMPTY_LOCATION_ACCUMULATOR, { ...MAP_DATA, visible_samples: [sample({ id: 'sample-a' }), sample({ id: 'sample-a', coordinate_quality_tier: 'low' })] }), 'snap-1', null), 'conflict'],
      ['unavailable', null, 'unavailable'],
    ];
    for (const [, lookup, expected] of cases) {
      answer([wireRow()]);
      const { unmount } = renderWith(lookup);
      const table = await screen.findByRole('table');
      fireEvent.click(within(table).getByTestId('matrix-map-row-details'));
      const region = screen.getByTestId('matrix-map-measurements-record-detail');
      expect(within(table).getByTestId('matrix-map-row-location').getAttribute('data-location-state')).toBe(expected);
      expect(within(region).queryByRole('button', { name: 'Show on map' })).toBeNull();
      if (expected === 'located') expect(within(region).getByTestId('matrix-map-measurements-not-on-map')).toBeInTheDocument();
      expect(useMatrixMapSelectionStore.getState().panRequestSeq).toBe(0);
      unmount();
      useMatrixMapMeasurementStore.getState().clear();
    }
  });

  it('a single-source table keeps a compact source badge on every row (persistent attribution)', async () => {
    answer([wireRow(), wireRow({ measurement_id: 'm-2' })]);
    renderWith(LOOKUP);
    const table = await screen.findByRole('table');
    expect(within(table).queryByRole('columnheader', { name: 'Source' })).toBeNull();
    for (const row of within(table).getAllByTestId('matrix-map-measurement-row')) {
      // Short label only: the source name is stated once in the summary, not on every row.
      expect(within(row).getByTestId('matrix-map-source-ordinal')).toHaveTextContent(/^1Source 1$/);
    }
  });

  it('repeated measurement ids with different data rebind to the same record after a reorder', async () => {
    const a = wireRow({ measurement_id: 'dup', value: 1, source_dra_id: 'dra-1', source_dra_title: 'First Synthetic Title' });
    const b = wireRow({ measurement_id: 'dup', value: 2, source_dra_id: 'dra-2', source_dra_title: 'Second Synthetic Title' });
    answer([a, b]);
    renderWith(LOOKUP);
    const table = await screen.findByRole('table');
    fireEvent.click(within(table).getAllByTestId('matrix-map-row-details')[1]);
    const region = screen.getByTestId('matrix-map-measurements-record-detail');
    expect(within(region).getByTestId('matrix-map-record-value')).toHaveTextContent('2');
    answer([b, a]);
    await bumpRelease();
    await waitFor(() => expect(within(screen.getByRole('table')).getAllByTestId('matrix-map-measurement-row')[0]).toHaveTextContent('Second Synthetic Title'));
    expect(region).toBeInTheDocument();
    expect(region).toBeVisible();
    expect(within(region).getByTestId('matrix-map-record-value')).toHaveTextContent('2');
    expect(region).toHaveTextContent('Second Synthetic Title');
  });

  it('a received blank title or citation is shown as a received blank, never as not provided', () => {
    const index = buildSourceIndex([{ source_dra_id: 'dra-b', source_dra_title: '', source_dra_citation: '' }]);
    render(
      <MatrixMapSourceSummary scope="measurements" testId="blank" heading="Sources in this view" scopeText="scope"
        items={Array.from(index.values())} release={{ status: 'ok', byDraId: {} }} />,
    );
    const entry = within(screen.getByTestId('blank')).getByTestId('matrix-map-source-entry');
    expect(within(entry).getByTestId('matrix-map-source-name')).toHaveTextContent(/^Source 1$/);
    expect(within(entry).getByTestId('matrix-map-source-original-title')).toHaveTextContent('Blank (an empty title was received)');
    expect(within(entry).getByTestId('matrix-map-source-citation')).toHaveTextContent('Blank (an empty citation was received)');
    expect(entry).toHaveTextContent('the title received is blank');
  });

  it('a received blank title and citation reach the rendered summary as received blanks (normalizer path)', async () => {
    answer([wireRow({ source_dra_title: '', source_dra_citation: '' })]);
    renderWith(LOOKUP);
    await screen.findByRole('table');
    const summary = screen.getByTestId('matrix-map-measurement-source-summary');
    expect(within(summary).getByTestId('matrix-map-source-name')).toHaveTextContent(/^Source 1$/);
    expect(within(summary).getByTestId('matrix-map-source-original-title')).toHaveTextContent('Blank (an empty title was received)');
    expect(within(summary).getByTestId('matrix-map-source-citation')).toHaveTextContent('Blank (an empty citation was received)');
  });

  it('a refresh that drops the open record closes it for good: a later refresh that brings it back does not reopen it', async () => {
    answer([wireRow({ measurement_id: 'm-keep' }), wireRow({ measurement_id: 'm-open', value: 9 })]);
    renderWith(LOOKUP);
    const table = await screen.findByRole('table');
    fireEvent.click(within(table).getAllByTestId('matrix-map-row-details')[1]);
    const region = screen.getByTestId('matrix-map-measurements-record-detail');
    expect(region).toBeVisible();
    // Settled response without the open record: the details close.
    answer([wireRow({ measurement_id: 'm-keep' })]);
    await bumpRelease();
    await waitFor(() => expect(within(screen.getByRole('table')).getAllByTestId('matrix-map-measurement-row')).toHaveLength(1));
    expect(region).not.toBeVisible();
    // A later refresh returns it: still closed (no reopening without a user action).
    answer([wireRow({ measurement_id: 'm-keep' }), wireRow({ measurement_id: 'm-open', value: 9 })]);
    await bumpRelease();
    await waitFor(() => expect(within(screen.getByRole('table')).getAllByTestId('matrix-map-measurement-row')).toHaveLength(2));
    expect(region).not.toBeVisible();
    expect(within(screen.getByRole('table')).getAllByTestId('matrix-map-row-details')[1]).toHaveAttribute('aria-expanded', 'false');
  });

  it('conflicting rows: the record details show the warning and raw values, never a contradictory conclusion', async () => {
    const noLeak = /\bdetected\b|below the detection limit|Censored \(|Not censored/i;
    const cases: Array<[Record<string, unknown>, string, string]> = [
      [{ censored: false, qualifier: '<', value: 0.05, detection_limit: 0.05 }, '<', 'No'],
      [{ censored: true, qualifier: '>', value: 0.05, detection_limit: 0.05 }, '>', 'Yes'],
      // "Limit unavailable" and a stored value that differs from the limit: also flagged, same reading.
      [{ censored: true, qualifier: '<', value: 0.05, detection_limit: null }, '<', 'Yes'],
      [{ censored: true, qualifier: '<', value: 0.1, detection_limit: 0.05 }, '<', 'Yes'],
    ];
    for (const [over, qualifier, flag] of cases) {
      answer([wireRow(over)]);
      const { unmount } = renderWith(LOOKUP);
      const table = await screen.findByRole('table');
      const expected = over.detection_limit === null ? 'Limit unavailable' : 'Check result';
      expect(within(table).getByTestId('matrix-map-row-result')).toHaveTextContent(expected);
      fireEvent.click(within(table).getByTestId('matrix-map-row-details'));
      const region = screen.getByTestId('matrix-map-measurements-record-detail');
      const result = within(region).getByTestId('matrix-map-record-result');
      expect(result).toHaveTextContent(expected);
      expect(result).toHaveTextContent(`"${qualifier}"`);
      // Raw received values and the plain raw flag remain.
      expect(within(region).getByTestId('matrix-map-record-value')).toHaveTextContent(String(over.value));
      expect(within(region).getByTestId('matrix-map-record-detection-limit')).toHaveTextContent(
        over.detection_limit === null ? 'Not provided' : String(over.detection_limit),
      );
      expect(region).toHaveTextContent(`Qualifier${qualifier}`);
      const censoring = within(region).getByTestId('matrix-map-record-censoring');
      expect(censoring).toHaveTextContent(new RegExp(`^${flag}$`));
      expect(region).toHaveTextContent(`Censoring flag as received${flag}`);
      // No detected / not detected / below-limit conclusion anywhere in the Result section.
      const resultSection = result.closest('section')!;
      expect(resultSection.textContent).not.toMatch(noLeak);
      unmount();
      useMatrixMapMeasurementStore.getState().clear();
    }
  });

  it('supported and unknown controls keep their reading in the record details', async () => {
    const cases: Array<[Record<string, unknown>, string, string, string]> = [
      [{ censored: false, value: 3 }, '3', 'Censoring status', 'Not censored (detected)'],
      [{ censored: true, qualifier: '<', detection_limit: '0.050', value: 0.05 }, '<0.050', 'Censoring status', 'Censored (below the detection limit)'],
      [{ censored: null, value: 7 }, 'Status unknown', 'Censoring flag as received', 'Not provided'],
    ];
    for (const [over, resultText, label, value] of cases) {
      answer([wireRow(over)]);
      const { unmount } = renderWith(LOOKUP);
      const table = await screen.findByRole('table');
      expect(within(table).getByTestId('matrix-map-row-result')).toHaveTextContent(resultText);
      fireEvent.click(within(table).getByTestId('matrix-map-row-details'));
      const region = screen.getByTestId('matrix-map-measurements-record-detail');
      expect(within(region).getByTestId('matrix-map-record-result')).toHaveTextContent(resultText);
      expect(region).toHaveTextContent(`${label}${value}`);
      unmount();
      useMatrixMapMeasurementStore.getState().clear();
    }
  });

  it('twin rows without measurement ids rebind to the same record after a reorder', async () => {
    const a = wireRow({ measurement_id: null, source_dra_id: 'dra-1', source_dra_title: 'First Synthetic Title' });
    const b = wireRow({ measurement_id: null, source_dra_id: 'dra-2', source_dra_title: 'Second Synthetic Title' });
    answer([a, b]);
    renderWith(LOOKUP);
    const table = await screen.findByRole('table');
    fireEvent.click(within(table).getAllByTestId('matrix-map-row-details')[1]);
    const region = screen.getByTestId('matrix-map-measurements-record-detail');
    expect(region).toHaveTextContent('Second Synthetic Title');
    answer([b, a]);
    await bumpRelease();
    await waitFor(() => expect(within(screen.getByRole('table')).getAllByTestId('matrix-map-measurement-row')[0]).toHaveTextContent('Second Synthetic Title'));
    expect(region).toBeInTheDocument();
    expect(region).toBeVisible();
    expect(region).toHaveTextContent('Second Synthetic Title');
    expect(region).not.toHaveTextContent('First Synthetic Title');
  });

  it('an unrecognised coordinate tier never reads as a quality and offers no Show on map', async () => {
    // The map holds a valid LOW-tier point for the sample: the old coercion ('surveyed' -> 'low') would
    // have matched it and offered "Manually placed" plus Show on map.
    answer([wireRow({ coordinate_quality_tier: 'surveyed' })]);
    renderWith(buildSampleLocationLookup(
      accumulateLocations(EMPTY_LOCATION_ACCUMULATOR, { ...MAP_DATA, visible_samples: [sample({ id: 'sample-a', coordinate_quality_tier: 'low' })] }),
      'snap-1',
      null,
    ));
    const table = await screen.findByRole('table');
    const cell = within(table).getByTestId('matrix-map-row-location');
    expect(cell.getAttribute('data-location-state')).toBe('conflict');
    expect(cell).not.toHaveTextContent(/Surveyed|Manually placed|centroid/);
    fireEvent.click(within(table).getByTestId('matrix-map-row-details'));
    const region = screen.getByTestId('matrix-map-measurements-record-detail');
    expect(within(region).queryByRole('button', { name: 'Show on map' })).toBeNull();
  });

  it('the record result line adds the unit only to a value; a missing station never shows the internal sample id', async () => {
    answer([wireRow({ censored: true, sample_station_id: null })]);
    renderWith(LOOKUP);
    const table = await screen.findByRole('table');
    expect(table).not.toHaveTextContent('sample-a');
    fireEvent.click(within(table).getByTestId('matrix-map-row-details'));
    const result = screen.getByTestId('matrix-map-record-result');
    expect(result).toHaveTextContent(/^Check result\./);
    expect(result).not.toHaveTextContent('mg/kg');
    expect(screen.getByTestId('matrix-map-measurements-record-title')).toHaveTextContent('at Sample not named');
    expect(within(table).getByTestId('matrix-map-row-details').getAttribute('aria-label')).not.toContain('sample-a');
  });

  it('technical-title heuristic catches slugs, keys, versions, short hashes and "Source N"; readable titles stay', () => {
    for (const title of ['cohort-s8-staging-v2', 'dra-0042', 'load.2026.12.01', '3fa85f64', 'grid.gpkg', 'Source 2', 'Synthetic export v3.parquet', 'deadbeefdeadbeef', 'Export deadbeefdeadbeefcafe']) {
      expect(isMachineStyleTitle(title)).toBe(true);
    }
    for (const title of ['Data report: sediment, 2009-2012', 'Synthetic Harbour Report (2010)', 'Shared Synthetic Title', 'Synthetic sampling 20090216 to 20090219', 'Environmental Site Assessment, Vol.II', 'Sediment survey No.42', 'Data from the U.S.EPA', 'Report v1.25', 'Harbour Report 2019.final']) {
      expect(isMachineStyleTitle(title)).toBe(false);
    }
  });
});
