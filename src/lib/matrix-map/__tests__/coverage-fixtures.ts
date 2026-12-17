// Synthetic N1 coverage fixtures (no real source identifiers, values or labels). Plain ASCII only.

export const TABLE_A = 'a'.repeat(64) + ':p1:t' + '0'.repeat(16);
export const OCC_PREFIX = 'b'.repeat(64) + ':';

export function wirePosition(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    sample_id: 'sample-a',
    sample_display_name: 'Synthetic Station A',
    sample_station_id: 'STA-A',
    sample_event_id: 'event-a',
    event_date: '2026-01-02',
    date_precision: 'exact',
    position_kind: 'MEASURED',
    source_occurrence_id: OCC_PREFIX + 'OCC-1',
    source_table_id: TABLE_A,
    source_table_label: 'Synthetic table 1',
    source_analyte_id: 's8:col:3',
    printed_analyte: 'Analyte One',
    substance_key: 'analyte_one',
    substance_display_name: 'Analyte One (catalog)',
    printed_text: '0.14',
    printed_threshold: null,
    printed_unit: 'mg/kg',
    stored_measurement_value: '0.14',
    stored_measurement_unit: 'mg/kg',
    stored_measurement_qualifier: null,
    stored_measurement_censored: 'false',
    source_page: 7,
    source_row_index: 2,
    source_physical_column_index: 3,
    original_line_sha256: 'c'.repeat(64),
    coordinate_state: 'unlocated',
    source_dra_id: 'dra-syn-1',
    source_dra_title: 'Synthetic DRA One',
    ...over,
  };
}

export function naPosition(over: Record<string, unknown> = {}) {
  return wirePosition({
    position_kind: 'NOT_ANALYZED',
    source_occurrence_id: OCC_PREFIX + 'OCC-NA',
    source_analyte_id: 's8:col:4',
    printed_analyte: 'Analyte Two',
    substance_key: null,
    substance_display_name: null,
    printed_text: 'NA',
    printed_unit: null,
    stored_measurement_value: null,
    stored_measurement_unit: null,
    stored_measurement_censored: null,
    ...over,
  });
}

export function lessThanPosition(over: Record<string, unknown> = {}) {
  return wirePosition({
    position_kind: 'PRINTED_LESS_THAN',
    source_occurrence_id: OCC_PREFIX + 'OCC-LT',
    source_analyte_id: 's8:col:5',
    printed_analyte: 'Analyte Three',
    substance_key: null,
    substance_display_name: null,
    printed_text: '<0.050',
    printed_threshold: '0.050',
    printed_unit: 'mg/kg',
    stored_measurement_value: null,
    stored_measurement_unit: null,
    stored_measurement_censored: null,
    ...over,
  });
}

export function counts(measured = 0, not_analyzed = 0, printed_less_than = 0) {
  return { measured, not_analyzed, printed_less_than };
}

export function wirePayload(over: Record<string, unknown> = {}): Record<string, unknown> {
  const positions = [wirePosition(), naPosition(), lessThanPosition()];
  return {
    positions,
    filtered_total: 3,
    counts_by_kind: { filtered: counts(1, 1, 1), unfiltered: counts(1, 1, 1) },
    counts_by_dra: [{ source_dra_id: 'dra-syn-1', ...counts(1, 1, 1) }],
    column_facets: [
      {
        column_key: `${TABLE_A}|s8:col:3`,
        source_table_id: TABLE_A,
        source_analyte_id: 's8:col:3',
        printed_label: 'Analyte One',
        source_table_label: 'Synthetic table 1',
        bound_catalog_names: ['Analyte One (catalog)'],
        ...counts(1, 0, 0),
      },
      {
        column_key: `${TABLE_A}|s8:col:4`,
        source_table_id: TABLE_A,
        source_analyte_id: 's8:col:4',
        printed_label: 'Analyte Two',
        source_table_label: 'Synthetic table 1',
        bound_catalog_names: [],
        ...counts(0, 1, 0),
      },
    ],
    samples_with_positions: ['sample-a'],
    release_controlled_dras: [
      { dra_id: 'dra-syn-1', statistics_mode: 'S3', release_caveat: 'Synthetic caveat', on_hold: true },
    ],
    ...over,
  };
}
