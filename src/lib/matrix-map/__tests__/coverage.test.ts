// N1 coverage client: strict normaliser, payload parser, error classification, RPC arguments.
// Synthetic fixtures only. Plain ASCII only.

import { describe, expect, it, vi } from 'vitest';
import type { S8RpcClient } from '@/lib/matrix-map/s8-release';
import {
  CoverageParseError,
  carriesSourcePosition,
  classifyCoverageError,
  columnFilterValue,
  coverageFilterSignature,
  coverageRequestKey,
  coverageScopeKey,
  fetchCoverage,
  normalizeSourcePositionRow,
  parseCoveragePayload,
  releaseSignature,
} from '../coverage';
import { computeSelectionStats } from '../stats';
import { DEFAULT_MATRIX_MAP_FILTER_STATE } from '@/stores/matrix-map/filterStore';
import { lessThanPosition, naPosition, wirePayload, wirePosition } from './coverage-fixtures';

function clientReturning(result: unknown) {
  const rpc = vi.fn(async () => result);
  return { rpc, client: { schema: vi.fn(() => ({ rpc })) } as unknown as S8RpcClient & { schema: ReturnType<typeof vi.fn> } };
}

describe('normalizeSourcePositionRow (strict)', () => {
  it('accepts the three kinds', () => {
    expect(normalizeSourcePositionRow(wirePosition()).position_kind).toBe('MEASURED');
    expect(normalizeSourcePositionRow(naPosition()).position_kind).toBe('NOT_ANALYZED');
    expect(normalizeSourcePositionRow(lessThanPosition()).position_kind).toBe('PRINTED_LESS_THAN');
  });

  it('rejects an unknown position_kind', () => {
    expect(() => normalizeSourcePositionRow(wirePosition({ position_kind: 'BELOW_DL' }))).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow(wirePosition({ position_kind: 'measured' }))).toThrow(CoverageParseError);
  });

  it.each(['value', 'unit', 'detection_limit', 'qualifier', 'censored'])(
    'rejects the bare measurement field %s',
    (field) => {
      expect(() => normalizeSourcePositionRow(wirePosition({ [field]: '1' }))).toThrow(CoverageParseError);
      expect(() => normalizeSourcePositionRow(naPosition({ [field]: null }))).toThrow(CoverageParseError);
    },
  );

  it('rejects any unknown field and any missing field', () => {
    expect(() => normalizeSourcePositionRow(wirePosition({ surprise: 'x' }))).toThrow(CoverageParseError);
    const missing = wirePosition();
    delete missing.printed_text;
    expect(() => normalizeSourcePositionRow(missing)).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow(null)).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow([])).toThrow(CoverageParseError);
  });

  it('rejects stored measurement fields on a non-measured position (no number for NA)', () => {
    expect(() => normalizeSourcePositionRow(naPosition({ stored_measurement_value: '0' }))).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow(lessThanPosition({ stored_measurement_unit: 'mg/kg' }))).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow(naPosition({ stored_measurement_censored: 'false' }))).toThrow(CoverageParseError);
  });

  it('rejects a threshold on a position that is not a printed less-than', () => {
    expect(() => normalizeSourcePositionRow(naPosition({ printed_threshold: '0.05' }))).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow(wirePosition({ printed_threshold: '0.05' }))).toThrow(CoverageParseError);
  });

  it('rejects an incomplete printed less-than position (no threshold, no unit, or no < text) and accepts a complete one', () => {
    expect(() => normalizeSourcePositionRow(lessThanPosition())).not.toThrow();
    expect(() => normalizeSourcePositionRow(lessThanPosition({ printed_threshold: null }))).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow(lessThanPosition({ printed_unit: null }))).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow(lessThanPosition({ printed_text: '0.05' }))).toThrow(CoverageParseError);
  });

  it('rejects wrong types', () => {
    expect(() => normalizeSourcePositionRow(wirePosition({ source_page: '7' }))).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow(wirePosition({ printed_text: 5 }))).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow(wirePosition({ printed_text: '' }))).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow(lessThanPosition({ printed_threshold: 0.05 }))).toThrow(CoverageParseError);
  });

  it('the normalised row has none of the measurement names', () => {
    const row = normalizeSourcePositionRow(wirePosition()) as unknown as Record<string, unknown>;
    for (const key of ['value', 'unit', 'detection_limit', 'qualifier', 'censored']) {
      expect(key in row).toBe(false);
    }
  });
});

describe('parseCoveragePayload (strict)', () => {
  it('parses a full payload', () => {
    const parsed = parseCoveragePayload(wirePayload());
    expect(parsed.positions).toHaveLength(3);
    expect(parsed.filtered_total).toBe(3);
    expect(parsed.counts_by_kind.unfiltered.not_analyzed).toBe(1);
    expect(parsed.column_facets[0].bound_catalog_names).toEqual(['Analyte One (catalog)']);
    expect(parsed.release_controlled_dras[0].statistics_mode).toBe('S3');
  });

  it('fails closed on unknown or missing top-level keys and bad shapes', () => {
    expect(() => parseCoveragePayload(wirePayload({ extra: 1 }))).toThrow(CoverageParseError);
    const missing = wirePayload();
    delete missing.column_facets;
    expect(() => parseCoveragePayload(missing)).toThrow(CoverageParseError);
    expect(() => parseCoveragePayload(null)).toThrow(CoverageParseError);
    expect(() => parseCoveragePayload([])).toThrow(CoverageParseError);
    expect(() => parseCoveragePayload(wirePayload({ filtered_total: '3' }))).toThrow(CoverageParseError);
    expect(() => parseCoveragePayload(wirePayload({ filtered_total: -1 }))).toThrow(CoverageParseError);
    expect(() => parseCoveragePayload(wirePayload({ positions: [wirePosition({ position_kind: 'X' })] }))).toThrow(CoverageParseError);
    expect(() => parseCoveragePayload(wirePayload({ samples_with_positions: [1] }))).toThrow(CoverageParseError);
    expect(() => parseCoveragePayload(wirePayload({ release_controlled_dras: [{ dra_id: 'x', statistics_mode: 'S9' }] }))).toThrow(CoverageParseError);
    expect(() => parseCoveragePayload(wirePayload({ counts_by_kind: { filtered: {}, unfiltered: {} } }))).toThrow(CoverageParseError);
  });
});

describe('classifyCoverageError', () => {
  it('function-not-found (PGRST202, schema-cache message) -> absent; bare 404 -> unavailable', () => {
    expect(classifyCoverageError({ code: 'PGRST202', message: 'x' })).toBe('absent');
    expect(classifyCoverageError({ message: 'Could not find the function matrix_map.fetch_coverage_with_release_state(a) in the schema cache' })).toBe('absent');
    expect(classifyCoverageError({ code: '404', message: 'Not Found' })).toBe('unavailable'); // bare 404: not a missing function
    expect(classifyCoverageError({ message: 'x' }, 404)).toBe('unavailable');
  });

  it('any other error -> unavailable', () => {
    expect(classifyCoverageError({ code: '22023', message: 'bad parameter' })).toBe('unavailable');
    expect(classifyCoverageError({ code: '42883', message: 'function does not exist' })).toBe('unavailable');
    expect(classifyCoverageError({ code: '500', message: 'boom' }, 500)).toBe('unavailable');
  });
});

describe('fetchCoverage', () => {
  it('calls matrix_map.fetch_coverage_with_release_state_v2 with the contract arguments (NULL for no filter)', async () => {
    const { rpc, client } = clientReturning({ data: wirePayload(), error: null });
    const result = await fetchCoverage(client, { sampleIds: ['s1', 's2'], kinds: [], columns: [], limit: 100, offset: 0 });
    expect(result.status).toBe('ok');
    expect(client.schema).toHaveBeenCalledWith('matrix_map');
    expect(rpc).toHaveBeenCalledWith('fetch_coverage_with_release_state_v2', {
      p_sample_ids: ['s1', 's2'],
      p_kinds: null,
      p_columns: null,
      p_limit: 100,
      p_offset: 0,
    });
  });

  it('sends sorted, de-duplicated filters', async () => {
    const { rpc, client } = clientReturning({ data: wirePayload(), error: null });
    await fetchCoverage(client, {
      sampleIds: ['s1'], kinds: ['NOT_ANALYZED', 'MEASURED', 'MEASURED'], columns: ['b|2', 'a|1'], limit: 1000, offset: 2000,
    });
    expect(rpc).toHaveBeenCalledWith('fetch_coverage_with_release_state_v2', expect.objectContaining({
      p_kinds: ['MEASURED', 'NOT_ANALYZED'], p_columns: ['a|1', 'b|2'], p_limit: 1000, p_offset: 2000,
    }));
  });

  it('missing function -> absent; other error -> unavailable; thrown -> unavailable; unreadable -> unavailable', async () => {
    expect((await fetchCoverage(clientReturning({ data: null, error: { code: 'PGRST202', message: 'm' } }).client,
      { sampleIds: ['s1'], kinds: [], columns: [], limit: 100, offset: 0 })).status).toBe('absent');
    expect((await fetchCoverage(clientReturning({ data: null, error: { code: '500', message: 'm' } }).client,
      { sampleIds: ['s1'], kinds: [], columns: [], limit: 100, offset: 0 })).status).toBe('unavailable');
    const throwing = { schema: () => ({ rpc: () => { throw new Error('network'); } }) } as unknown as S8RpcClient;
    expect((await fetchCoverage(throwing, { sampleIds: ['s1'], kinds: [], columns: [], limit: 100, offset: 0 })).status).toBe('unavailable');
    expect((await fetchCoverage(clientReturning({ data: { positions: [] }, error: null }).client,
      { sampleIds: ['s1'], kinds: [], columns: [], limit: 100, offset: 0 })).status).toBe('unavailable');
  });

  it('never calls with an empty selection or more than 5000 ids', async () => {
    const { rpc, client } = clientReturning({ data: wirePayload(), error: null });
    expect((await fetchCoverage(client, { sampleIds: [], kinds: [], columns: [], limit: 100, offset: 0 })).status).toBe('unavailable');
    const many = Array.from({ length: 5001 }, (_, i) => `s${i}`);
    expect((await fetchCoverage(client, { sampleIds: many, kinds: [], columns: [], limit: 100, offset: 0 })).status).toBe('unavailable');
    expect(rpc).not.toHaveBeenCalled();
  });
});

describe('keys', () => {
  it('filter signature is order-independent; request key differs by every part', () => {
    expect(coverageFilterSignature(['B', 'A'], ['y', 'x'])).toBe(coverageFilterSignature(['A', 'B'], ['x', 'y']));
    const base = { stateOwnerId: 'u1', selectionKey: 's1', settledSeq: 1, filterSignature: coverageFilterSignature([], []), offset: 0, limit: 100 };
    const keys = new Set([
      coverageRequestKey(base),
      coverageRequestKey({ ...base, stateOwnerId: 'u2' }),
      coverageRequestKey({ ...base, selectionKey: 's2' }),
      coverageRequestKey({ ...base, settledSeq: 2 }),
      coverageRequestKey({ ...base, filterSignature: coverageFilterSignature(['MEASURED'], []) }),
      coverageRequestKey({ ...base, offset: 100 }),
      coverageRequestKey({ ...base, limit: 1000 }),
    ]);
    expect(keys.size).toBe(7);
    expect(coverageScopeKey(base)).toBe(coverageScopeKey({ ...base, offset: 100 } as typeof base));
    expect(columnFilterValue('t', 'a')).toBe('t|a');
  });

  it('release signature is order-independent and changes with the caveat', () => {
    const a = { dra_id: 'a', statistics_mode: 'S1' as const, release_caveat: 'x', on_hold: false };
    const b = { dra_id: 'b', statistics_mode: 'S3' as const, release_caveat: null, on_hold: true };
    expect(releaseSignature([a, b])).toBe(releaseSignature([b, a]));
    expect(releaseSignature([a, b])).not.toBe(releaseSignature([{ ...a, release_caveat: 'y' }, b]));
  });
});

describe('statistics guard (computeSelectionStats)', () => {
  const measurement = {
    sample_id: 's1', sample_display_name: 'S', sample_station_id: 'S', sample_event_id: null, event_date: null,
    date_precision: 'undated', measurement_id: 'm1', medium: 'sediment', substance_id: 'sub', substance_key: 'k',
    substance_display_name: 'K', value: 1, unit: 'mg/kg', detection_limit: null, qualifier: null, censored: false,
    coordinate_quality_tier: 'high' as const, classification: 'reference' as const, source_dra_id: null,
    source_dra_title: null, source_dra_citation: null,
  };

  it('plain measurement rows compute (control side)', () => {
    const result = computeSelectionStats({ rows: [measurement], filterState: DEFAULT_MATRIX_MAP_FILTER_STATE });
    expect(result.totalRows).toBe(1);
    expect(carriesSourcePosition(measurement)).toBe(false);
  });

  it('a source-position row throws, and the type system rejects it', () => {
    const position = normalizeSourcePositionRow(naPosition());
    expect(carriesSourcePosition(position)).toBe(true);
    expect(() => computeSelectionStats({
      // @ts-expect-error a SourcePositionRow is not a MatrixMapMeasurementRow
      rows: [position],
      filterState: DEFAULT_MATRIX_MAP_FILTER_STATE,
    })).toThrow();
    // Mixed input is refused as a whole.
    expect(() => computeSelectionStats({
      rows: [measurement, { ...measurement, position_kind: 'NOT_ANALYZED' } as never],
      filterState: DEFAULT_MATRIX_MAP_FILTER_STATE,
    })).toThrow();
    expect(carriesSourcePosition({ ...measurement, stored_measurement_value: '1' })).toBe(true);
  });
});
