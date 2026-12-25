// Synthetic fixture "review-density" for the Database (Measurement Workbench) row-density checks.
//
// Everything here is invented: station labels, coordinates, dates, results, the source title,
// citation and caveat. It models an ordinary single-source review: twelve located sediment stations
// at an approximate site centroid, ordinary metals / PAH / PCB / conventional results (measured
// values first, a few non-detects later), one held source excluded from statistics (S3) with a long
// technical title, citation and caveat, and a Coverage response with measured, not analyzed and
// printed less-than positions over three pages, plus the analyte facets a real response carries.
//
// The data is frozen: the same bytes are served on every revision compared, so a row count
// difference can only come from layout. Plain ASCII only.

export const RD_SNAPSHOT = 'synthetic-review-density-v1';
export const RD_DRA = 'dra-review-density-held';
export const RD_TITLE =
  'Synthetic Harbour Foreshore Sediment Quality Investigation, Phase 2 Data Report: Appendix D Laboratory Results, Table 6 (Metals, PAHs and PCBs in Surface Sediment, 0 to 10 cm)';
export const RD_CITATION =
  'Synthetic Environmental Consulting Ltd. (2021). Synthetic Harbour Foreshore Sediment Quality Investigation, Phase 2 Data Report. Prepared for a synthetic port authority. Report SYN-2021-0042, Revision 1, 214 pp. plus appendices.';
export const RD_CAVEAT =
  'Synthetic caveat: these results are held pending source review. The analytical basis (dry or wet weight), method and fraction were not established in the retained evidence, and comparability of the 0 to 10 cm interval with other sampling events has not been assessed. Do not use these values for statistics or decisions until the hold is released.';

const STATIONS = 12;
export const RD_SAMPLE_IDS = Array.from({ length: STATIONS }, (_, i) => `rd-sample-${String(i + 1).padStart(2, '0')}`);
const stationLabel = (i: number) => `RD-SED-${String(i + 1).padStart(2, '0')}`;
const eventDate = (i: number) => `2021-05-${String(17 + (i % 4)).padStart(2, '0')}`;
// Valid synthetic WGS84 points in open ocean, far from any real station or site: [longitude, latitude].
const pointOf = (i: number): [number, number] => [
  Number((-133.20000 - i * 0.00413).toFixed(5)),
  Number((48.40000 + i * 0.00271).toFixed(5)),
];

/** Located samples as the browser-side samples refetch (/api/matrix-map/samples) returns them. */
export function rdSamplesPayload() {
  return {
    visible_samples: RD_SAMPLE_IDS.map((id, i) => ({
      id,
      bnrrm_station_id: null,
      station_id: stationLabel(i),
      display_name: `Review Density Station ${String(i + 1).padStart(2, '0')}`,
      geometry: { type: 'Point', coordinates: pointOf(i) },
      coordinate_quality_tier: 'medium',
      coordinate_source: 'synthetic site centroid',
      classification: 'unknown',
      classification_source: 'data_unknown',
      classification_rationale: null,
      classification_confidence: null,
      source_dra_id: RD_DRA,
      public: false,
      bc_region: null,
      waterbody: null,
      waterbody_type: null,
    })),
    hidden_sample_count: 0,
    hidden_dra_count: 0,
    hidden_dra_ids: [],
    data_snapshot_version: RD_SNAPSHOT,
    total_in_bbox: STATIONS,
    returned_sample_count: STATIONS,
    truncated: false,
    bbox_applied: true,
    empty_samples_included: false,
  };
}

interface Analyte { name: string; key: string; unit: string; base: number; step: number; ndFrom?: number }
// Ordinary analytes, measured at every station. ndFrom: stations at or after this index are a
// printed less-than / non-detect for that analyte (never among the first rows).
const ANALYTES: readonly Analyte[] = [
  { name: 'Arsenic', key: 'arsenic', unit: 'mg/kg', base: 6.2, step: 0.37 },
  { name: 'Cadmium', key: 'cadmium', unit: 'mg/kg', base: 0.21, step: 0.013 },
  { name: 'Chromium', key: 'chromium', unit: 'mg/kg', base: 41.5, step: 1.9 },
  { name: 'Copper', key: 'copper', unit: 'mg/kg', base: 37.8, step: 2.3 },
  { name: 'Lead', key: 'lead', unit: 'mg/kg', base: 18.4, step: 1.1 },
  { name: 'Mercury', key: 'mercury', unit: 'mg/kg', base: 0.081, step: 0.006, ndFrom: 9 },
  { name: 'Nickel', key: 'nickel', unit: 'mg/kg', base: 29.6, step: 1.4 },
  { name: 'Zinc', key: 'zinc', unit: 'mg/kg', base: 96.0, step: 4.7 },
  { name: 'Naphthalene', key: 'naphthalene', unit: 'mg/kg', base: 0.034, step: 0.004, ndFrom: 8 },
  { name: 'Phenanthrene', key: 'phenanthrene', unit: 'mg/kg', base: 0.118, step: 0.011 },
  { name: 'Benzo(a)pyrene', key: 'benzo_a_pyrene', unit: 'mg/kg', base: 0.072, step: 0.007 },
  { name: 'Total PCBs', key: 'total_pcb', unit: 'mg/kg', base: 0.064, step: 0.005, ndFrom: 6 },
  { name: 'Total organic carbon', key: 'total_organic_carbon', unit: '%', base: 1.42, step: 0.09 },
  { name: 'pH', key: 'ph', unit: 'pH units', base: 7.32, step: 0.04 },
];
// Analytes printed in the source table but not analyzed at these stations (Coverage only).
const NOT_ANALYZED = ['1,2-Dichlorobenzene', '1,3-Dichlorobenzene', 'Hexachlorobenzene'] as const;
const ND_LIMIT = '0.050';

const substanceId = (k: number) => `00000000-0000-4000-8000-${String(k + 1).padStart(12, '0')}`;
const value = (a: Analyte, i: number) => Number((a.base + a.step * i).toFixed(a.base < 1 ? 3 : 2));

/** Measurement rows (station by station, analyte order): 168 rows, two pages of 100. */
export function rdMeasurementRows() {
  const rows: Record<string, unknown>[] = [];
  RD_SAMPLE_IDS.forEach((sampleId, i) => {
    ANALYTES.forEach((a, k) => {
      const nd = a.ndFrom !== undefined && i >= a.ndFrom;
      rows.push({
        sample_id: sampleId,
        sample_station_id: stationLabel(i),
        sample_event_id: `rd-event-${String(i + 1).padStart(2, '0')}`,
        event_date: eventDate(i),
        measurement_id: `rd-m-${i + 1}-${k + 1}`,
        medium: 'sediment',
        substance_id: substanceId(k),
        substance_key: a.key,
        substance_display_name: a.name,
        value: nd ? Number(ND_LIMIT) : value(a, i),
        unit: a.unit,
        detection_limit: nd ? Number(ND_LIMIT) : null,
        qualifier: nd ? '<' : null,
        censored: nd,
        coordinate_quality_tier: 'medium',
        classification: 'unknown',
        source_dra_id: RD_DRA,
        source_dra_title: RD_TITLE,
        source_dra_citation: RD_CITATION,
      });
    });
  });
  return rows;
}

export function rdReleaseDras() {
  return [{ dra_id: RD_DRA, statistics_mode: 'S3', release_caveat: RD_CAVEAT, on_hold: true }];
}

const TABLE_ID = `${'d'.repeat(64)}:p39:t${'1'.repeat(16)}`;
const TABLE_LABEL = 'Table 6';
type Kind = 'MEASURED' | 'NOT_ANALYZED' | 'PRINTED_LESS_THAN';

function coverageAll() {
  const out: Record<string, unknown>[] = [];
  RD_SAMPLE_IDS.forEach((sampleId, i) => {
    const columns: Array<{ printed: string; a: Analyte | null }> = [
      ...ANALYTES.map((a) => ({ printed: a.name, a })),
      ...NOT_ANALYZED.map((printed) => ({ printed, a: null })),
    ];
    columns.forEach(({ printed, a }, c) => {
      const kind: Kind = a === null ? 'NOT_ANALYZED' : a.ndFrom !== undefined && i >= a.ndFrom ? 'PRINTED_LESS_THAN' : 'MEASURED';
      const measuredText = a ? String(value(a, i)) : '';
      out.push({
        sample_id: sampleId,
        sample_display_name: `Review Density Station ${String(i + 1).padStart(2, '0')}`,
        sample_station_id: stationLabel(i),
        sample_event_id: `rd-event-${String(i + 1).padStart(2, '0')}`,
        event_date: eventDate(i),
        date_precision: 'exact',
        position_kind: kind,
        source_occurrence_id: `${'e'.repeat(64)}:RD-${i + 1}-${c + 1}`,
        source_table_id: TABLE_ID,
        source_table_label: TABLE_LABEL,
        source_analyte_id: `s8:col:${c + 1}`,
        printed_analyte: printed,
        substance_key: kind === 'MEASURED' && a ? a.key : null,
        substance_display_name: kind === 'MEASURED' && a ? a.name : null,
        printed_text: kind === 'MEASURED' ? measuredText : kind === 'PRINTED_LESS_THAN' ? `<${ND_LIMIT}` : 'NA',
        printed_threshold: kind === 'PRINTED_LESS_THAN' ? ND_LIMIT : null,
        printed_unit: kind === 'NOT_ANALYZED' ? null : a!.unit,
        stored_measurement_value: kind === 'MEASURED' ? measuredText : null,
        stored_measurement_unit: kind === 'MEASURED' ? a!.unit : null,
        stored_measurement_qualifier: null,
        stored_measurement_censored: kind === 'MEASURED' ? 'false' : null,
        source_page: 39,
        source_row_index: i + 1,
        source_physical_column_index: c + 1,
        original_line_sha256: 'f'.repeat(64),
        coordinate_state: 'located',
        source_dra_id: RD_DRA,
        source_dra_title: RD_TITLE,
      });
    });
  });
  return out;
}

function countsOf(rows: readonly Record<string, unknown>[]) {
  const c = { measured: 0, not_analyzed: 0, printed_less_than: 0, printed_uninterpreted: 0 };
  for (const r of rows) {
    if (r.position_kind === 'MEASURED') c.measured += 1;
    else if (r.position_kind === 'NOT_ANALYZED') c.not_analyzed += 1;
    else if (r.position_kind === 'PRINTED_LESS_THAN') c.printed_less_than += 1;
  }
  return c;
}

/** Coverage RPC payload (204 positions; kind and analyte filters honoured, 100 per page). */
export function rdCoveragePayload(args: { p_kinds?: string[] | null; p_columns?: string[] | null; p_offset?: number; p_limit?: number }) {
  const all = coverageAll();
  const filtered = all.filter((r) =>
    (!args.p_kinds || args.p_kinds.includes(String(r.position_kind)))
    && (!args.p_columns || args.p_columns.includes(`${TABLE_ID}|${String(r.source_analyte_id)}`)));
  const offset = args.p_offset ?? 0;
  const limit = args.p_limit ?? 100;
  const unfiltered = countsOf(all);
  const facets = [...ANALYTES.map((a) => a.name), ...NOT_ANALYZED].map((printed, c) => {
    const col = all.filter((r) => r.source_analyte_id === `s8:col:${c + 1}`);
    const a = ANALYTES[c];
    return {
      column_key: `${TABLE_ID}|s8:col:${c + 1}`,
      source_table_id: TABLE_ID,
      source_analyte_id: `s8:col:${c + 1}`,
      printed_label: printed,
      source_table_label: TABLE_LABEL,
      bound_catalog_names: a ? [a.name] : [],
      ...countsOf(col),
    };
  });
  return {
    positions: filtered.slice(offset, offset + limit),
    filtered_total: filtered.length,
    counts_by_kind: { filtered: countsOf(filtered), unfiltered },
    counts_by_dra: [{ source_dra_id: RD_DRA, ...unfiltered }],
    column_facets: facets,
    samples_with_positions: RD_SAMPLE_IDS,
    release_controlled_dras: rdReleaseDras(),
  };
}
