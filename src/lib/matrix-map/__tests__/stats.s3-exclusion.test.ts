import { describe, expect, it } from 'vitest';
import { computeSelectionStats } from '../stats';
import { filterMeasurementRows } from '../filter-measurements';
import { DEFAULT_MATRIX_MAP_FILTER_STATE } from '@/stores/matrix-map/filterStore';
import type { MatrixMapMeasurementRow } from '@/stores/matrix-map/measurementStore';

function row(over: Partial<MatrixMapMeasurementRow>): MatrixMapMeasurementRow {
  return {
    sample_id: 's1',
    sample_display_name: 'S1',
    sample_station_id: 'S1',
    sample_event_id: null,
    event_date: '2026-01-01',
    date_precision: 'exact',
    measurement_id: null,
    medium: 'sediment',
    substance_id: 'sub-1',
    substance_key: 'copper',
    substance_display_name: 'Copper',
    value: 1,
    unit: 'mg/kg',
    detection_limit: null,
    qualifier: null,
    censored: false,
    coordinate_quality_tier: 'high',
    classification: 'reference',
    source_dra_id: 'dra-s1',
    source_dra_title: null,
    source_dra_citation: null,
    ...over,
  };
}

const ROWS = [
  row({ value: 1, source_dra_id: 'dra-s1' }),
  row({ value: 2, source_dra_id: 'dra-s1' }),
  row({ value: 3, source_dra_id: null }),
  row({ value: 100, source_dra_id: 'dra-s3' }),
  row({ value: 200, source_dra_id: 'dra-s3' }),
];

describe('computeSelectionStats S3 exclusion', () => {
  it('excludes S3 rows from statistics but keeps them in the displayed count', () => {
    const result = computeSelectionStats({
      rows: ROWS,
      filterState: DEFAULT_MATRIX_MAP_FILTER_STATE,
      excludedDraIds: new Set(['dra-s3']),
    });
    expect(result.filteredRows).toBe(5);
    expect(result.eligibleRows).toBe(3);
    expect(result.excludedRows).toBe(2);
    expect(result.buckets[0].acceptedValues.sort()).toEqual([1, 2, 3]);
  });

  it('is identical to baseline when no DRA is excluded (degrade silently)', () => {
    const base = computeSelectionStats({ rows: ROWS, filterState: DEFAULT_MATRIX_MAP_FILTER_STATE });
    const withEmpty = computeSelectionStats({
      rows: ROWS,
      filterState: DEFAULT_MATRIX_MAP_FILTER_STATE,
      excludedDraIds: new Set(),
    });
    expect(base.excludedRows).toBe(0);
    expect(base.eligibleRows).toBe(base.filteredRows);
    expect(withEmpty).toEqual(base);
    expect(base.buckets[0].acceptedValues.sort((a, b) => a - b)).toEqual([1, 2, 3, 100, 200]);
  });

  it('does not change the table/filter population (filterMeasurementRows still returns S3 rows)', () => {
    expect(filterMeasurementRows(ROWS, DEFAULT_MATRIX_MAP_FILTER_STATE)).toHaveLength(5);
  });
});
