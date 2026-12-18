// Retained-cohort generalization (coverage RPC V2): the PRINTED_UNINTERPRETED kind, the four-key count objects
// (three-key V1 shapes refused), V2-only calls without a V1 fallback, row-axis analyte ids. Two-sided. Synthetic
// fixtures only. Plain ASCII only.

import { describe, expect, it, vi } from 'vitest';
import type { S8RpcClient } from '@/lib/matrix-map/s8-release';
import {
  COVERAGE_RPC_NAME,
  COVERAGE_STATUS_LABEL,
  CoverageParseError,
  POSITION_KINDS,
  analyteAxisOf,
  columnFilterValue,
  fetchCoverage,
  normalizeSourcePositionRow,
  parseCoveragePayload,
} from '../coverage';
import {
  TABLE_R, counts4, naPosition, uninterpretedPosition, wirePayload, wirePayloadV2,
} from './coverage-fixtures';

const THREE_KEY = { measured: 1, not_analyzed: 1, printed_less_than: 1 };

describe('PRINTED_UNINTERPRETED position (C2)', () => {
  it('is a known kind with the contract label, distinct from not analyzed and printed less-than', () => {
    expect(POSITION_KINDS).toContain('PRINTED_UNINTERPRETED');
    expect(COVERAGE_STATUS_LABEL.PRINTED_UNINTERPRETED).toBe('Printed token, meaning not established');
    expect(COVERAGE_STATUS_LABEL.PRINTED_UNINTERPRETED).not.toBe(COVERAGE_STATUS_LABEL.NOT_ANALYZED);
    expect(COVERAGE_STATUS_LABEL.PRINTED_UNINTERPRETED).not.toMatch(/not analyzed/i);
  });

  it('accepts a printed token with or without a unit and keeps the printed text verbatim', () => {
    expect(normalizeSourcePositionRow(uninterpretedPosition()).position_kind).toBe('PRINTED_UNINTERPRETED');
    const withUnit = normalizeSourcePositionRow(uninterpretedPosition({ printed_text: '<0,50', printed_unit: 'ug/g' }));
    expect(withUnit.printed_text).toBe('<0,50');
    expect(withUnit.printed_unit).toBe('ug/g');
    expect(withUnit.printed_threshold).toBeNull();
  });

  it('refuses a threshold, stored measurement fields or blank printed text (mirrors the table CHECKs)', () => {
    expect(() => normalizeSourcePositionRow(uninterpretedPosition({ printed_threshold: '4' }))).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow(uninterpretedPosition({ stored_measurement_value: '0' }))).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow(uninterpretedPosition({ stored_measurement_unit: 'mg/kg' }))).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow(uninterpretedPosition({ stored_measurement_censored: 'false' }))).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow(uninterpretedPosition({ printed_text: '   ' }))).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow(uninterpretedPosition({ printed_text: '' }))).toThrow(CoverageParseError);
    // The other kinds keep their own rules (a blank-looking NA text is still NA's business, unchanged).
    expect(() => normalizeSourcePositionRow(naPosition({ printed_text: '--' }))).not.toThrow();
  });

  it('still refuses an unknown kind', () => {
    expect(() => normalizeSourcePositionRow(uninterpretedPosition({ position_kind: 'PRINTED_TOKEN' }))).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow(uninterpretedPosition({ position_kind: 'printed_uninterpreted' }))).toThrow(CoverageParseError);
  });
});

describe('count objects: exactly the four V2 keys', () => {
  it('V2 payload parses with the printed-token counts everywhere', () => {
    const p = parseCoveragePayload(wirePayloadV2());
    expect(p.counts_by_kind.unfiltered).toEqual(counts4(1, 1, 1, 1));
    expect(p.counts_by_kind.filtered).toEqual(counts4(1, 1, 1, 1));
    expect(p.counts_by_dra.find((d) => d.source_dra_id === 'dra-syn-r')?.printed_uninterpreted).toBe(1);
    expect(p.column_facets.find((f) => f.source_analyte_id === 'row:8')?.printed_uninterpreted).toBe(1);
    expect(p.positions.map((r) => r.position_kind)).toContain('PRINTED_UNINTERPRETED');
  });

  it('an S8-only V2 payload parses with printed tokens 0', () => {
    const p = parseCoveragePayload(wirePayload());
    expect(p.counts_by_kind.unfiltered).toEqual(counts4(1, 1, 1, 0));
    expect(p.counts_by_dra[0].printed_uninterpreted).toBe(0);
  });

  it('refuses a three-key (V1-shaped) count object in every position', () => {
    expect(() => parseCoveragePayload(wirePayloadV2({
      counts_by_kind: { filtered: THREE_KEY, unfiltered: counts4(1, 1, 1, 1) },
    }))).toThrow(CoverageParseError);
    expect(() => parseCoveragePayload(wirePayloadV2({
      counts_by_kind: { filtered: counts4(1, 1, 1, 1), unfiltered: THREE_KEY },
    }))).toThrow(CoverageParseError);
    expect(() => parseCoveragePayload(wirePayloadV2({
      counts_by_dra: [{ source_dra_id: 'dra-syn-1', ...THREE_KEY }],
    }))).toThrow(CoverageParseError);
    const v2 = wirePayloadV2();
    const facets = (v2.column_facets as Array<Record<string, unknown>>).map((f, i) => {
      if (i !== 0) return f;
      const { printed_uninterpreted: _drop, ...rest } = f;
      void _drop;
      return rest;
    });
    expect(() => parseCoveragePayload({ ...v2, column_facets: facets })).toThrow(CoverageParseError);
    expect(() => parseCoveragePayload(v2)).not.toThrow();   // control
  });

  it('refuses a malformed fourth count and any fifth key', () => {
    for (const bad of [-1, 1.5, '1', null]) {
      expect(() => parseCoveragePayload(wirePayloadV2({
        counts_by_kind: { filtered: { ...counts4(1, 1, 1, 1), printed_uninterpreted: bad }, unfiltered: counts4(1, 1, 1, 1) },
      }))).toThrow(CoverageParseError);
    }
    expect(() => parseCoveragePayload(wirePayloadV2({
      counts_by_kind: { filtered: { ...counts4(1, 1, 1, 1), printed_unknown: 0 }, unfiltered: counts4(1, 1, 1, 1) },
    }))).toThrow(CoverageParseError);
  });
});

describe('V2 only, no V1 fallback', () => {
  it('COVERAGE_RPC_NAME is the V2 function', () => {
    expect(COVERAGE_RPC_NAME).toBe('fetch_coverage_with_release_state_v2');
  });

  it('V2 absent (PGRST202): absent, one call, never the V1 name', async () => {
    const rpc = vi.fn(async () => ({ data: null, error: { code: 'PGRST202', message: 'missing' } }));
    const client = { schema: vi.fn(() => ({ rpc })) } as unknown as S8RpcClient;
    const out = await fetchCoverage(client, { sampleIds: ['sample-a'], kinds: [], columns: [], limit: 100, offset: 0 });
    expect(out.status).toBe('absent');
    expect(rpc).toHaveBeenCalledTimes(1);
    expect(rpc).toHaveBeenCalledWith('fetch_coverage_with_release_state_v2', expect.objectContaining({ p_sample_ids: ['sample-a'] }));
  });

  it('a V1-shaped answer is unavailable, never rendered', async () => {
    const rpc = vi.fn(async () => ({
      data: wirePayload({ counts_by_kind: { filtered: THREE_KEY, unfiltered: THREE_KEY } }), error: null,
    }));
    const client = { schema: vi.fn(() => ({ rpc })) } as unknown as S8RpcClient;
    const out = await fetchCoverage(client, { sampleIds: ['sample-a'], kinds: [], columns: [], limit: 100, offset: 0 });
    expect(out.status).toBe('unavailable');
  });
});

describe('row-axis analyte ids (C3)', () => {
  it('analyteAxisOf: exact forms only', () => {
    expect(analyteAxisOf('s8:col:0')).toBe('column');
    expect(analyteAxisOf('s8:col:12')).toBe('column');
    expect(analyteAxisOf('row:0')).toBe('row');
    expect(analyteAxisOf('row:8')).toBe('row');
    for (const bad of ['row:08', 'row:-1', 'row:', 'row:1.5', 'ROW:3', 'col:3', 's8:row:3', 's8:col:x', '']) {
      expect(analyteAxisOf(bad)).toBeNull();
    }
  });

  it('a row-axis facet parses and keys its filter value like a column facet', () => {
    const p = parseCoveragePayload(wirePayloadV2());
    const facet = p.column_facets.find((f) => f.source_analyte_id === 'row:8');
    expect(facet?.column_key).toBe(`${TABLE_R}|row:8`);
    expect(columnFilterValue(TABLE_R, 'row:8')).toBe(`${TABLE_R}|row:8`);
  });

  it('fetchCoverage sends the new kind and a row key unchanged (sorted, de-duplicated)', async () => {
    const rpc = vi.fn(async () => ({ data: wirePayloadV2(), error: null }));
    const client = { schema: vi.fn(() => ({ rpc })) } as unknown as S8RpcClient;
    const out = await fetchCoverage(client, {
      sampleIds: ['sample-a'],
      kinds: ['PRINTED_UNINTERPRETED', 'MEASURED', 'PRINTED_UNINTERPRETED'],
      columns: [`${TABLE_R}|row:8`],
      limit: 100,
      offset: 0,
    });
    expect(out.status).toBe('ok');
    expect(rpc).toHaveBeenCalledWith('fetch_coverage_with_release_state_v2', {
      p_sample_ids: ['sample-a'],
      p_kinds: ['MEASURED', 'PRINTED_UNINTERPRETED'],
      p_columns: [`${TABLE_R}|row:8`],
      p_limit: 100,
      p_offset: 0,
    });
  });
});
