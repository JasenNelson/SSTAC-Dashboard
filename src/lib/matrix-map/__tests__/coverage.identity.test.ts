// Strict source identities in the coverage payload (review r1 codex P2-2) and the PostgreSQL-aligned blank-text
// rule for printed tokens (review r1 P3-4). Two-sided: every refusal has an accepted counterpart. Synthetic fixtures
// only. Plain ASCII only.

import { describe, expect, it } from 'vitest';
import {
  CoverageParseError,
  SOURCE_TABLE_ID_RE,
  analyteAxisOf,
  normalizeSourcePositionRow,
  parseAnalyteId,
  parseCoveragePayload,
} from '../coverage';
import {
  TABLE_A, TABLE_R, counts, uninterpretedPosition, wirePayloadV2, wirePosition,
} from './coverage-fixtures';

const MALFORMED_ROW_IDS = ['row:x', 'row:-1', 'row:01', 'row:1.5', 'row: 1', ' row:1', 'row:1 ', 'row:', 'ROW:1',
  'row:1e3', 'row:99999999999999999999'];
const MALFORMED_COLUMN_IDS = ['s8:col:x', 's8:col:-1', 's8:col:01', 's8:col:', 'col:3', 's8:row:3', 'S8:COL:3',
  's8:col:3:4', 's8-col:3'];
const MALFORMED_TABLE_IDS = [
  'a'.repeat(63) + ':p1:t' + '0'.repeat(16),       // short sha
  'A'.repeat(64) + ':p1:t' + '0'.repeat(16),       // upper-case hex
  'a'.repeat(64) + ':p0:t' + '0'.repeat(16),       // page 0
  'a'.repeat(64) + ':p01:t' + '0'.repeat(16),      // leading zero page
  'a'.repeat(64) + ':p1:t' + '0'.repeat(15),       // short table hash
  'a'.repeat(64) + ':p1',                          // no table part
  'a'.repeat(64) + ':p1:t' + '0'.repeat(16) + '|', // trailing separator
];

describe('parseAnalyteId: the only derivation of axis and index', () => {
  it('accepts exactly the canonical forms', () => {
    expect(parseAnalyteId('s8:col:0')).toEqual({ axis: 'column', index: 0 });
    expect(parseAnalyteId('s8:col:12')).toEqual({ axis: 'column', index: 12 });
    expect(parseAnalyteId('row:0')).toEqual({ axis: 'row', index: 0 });
    expect(parseAnalyteId('row:8')).toEqual({ axis: 'row', index: 8 });
    expect(analyteAxisOf('row:8')).toBe('row');
  });

  it.each([...MALFORMED_ROW_IDS, ...MALFORMED_COLUMN_IDS])('refuses %j', (id) => {
    expect(parseAnalyteId(id)).toBeNull();
    expect(analyteAxisOf(id)).toBeNull();
  });
});

describe('position identities', () => {
  it('accepts canonical row and column ids and table ids', () => {
    expect(() => normalizeSourcePositionRow(wirePosition())).not.toThrow();
    expect(() => normalizeSourcePositionRow(uninterpretedPosition())).not.toThrow();
    expect(SOURCE_TABLE_ID_RE.test(TABLE_A)).toBe(true);
    expect(SOURCE_TABLE_ID_RE.test(TABLE_R)).toBe(true);
  });

  it.each(MALFORMED_ROW_IDS)('refuses a position with row id %j', (id) => {
    expect(() => normalizeSourcePositionRow(uninterpretedPosition({ source_analyte_id: id }))).toThrow(CoverageParseError);
  });

  it.each(MALFORMED_COLUMN_IDS)('refuses a position with column id %j', (id) => {
    expect(() => normalizeSourcePositionRow(wirePosition({ source_analyte_id: id }))).toThrow(CoverageParseError);
  });

  it.each(MALFORMED_TABLE_IDS)('refuses a position with table id %j', (id) => {
    expect(SOURCE_TABLE_ID_RE.test(id)).toBe(false);
    expect(() => normalizeSourcePositionRow(wirePosition({ source_table_id: id }))).toThrow(CoverageParseError);
  });
});

function facet(over: Record<string, unknown>) {
  return {
    column_key: `${TABLE_R}|row:8`,
    source_table_id: TABLE_R,
    source_analyte_id: 'row:8',
    printed_label: 'Analyte Four',
    source_table_label: 'Synthetic transposed table',
    bound_catalog_names: [],
    ...counts(0, 0, 0, 1),
    ...over,
  };
}

function withFacet(f: Record<string, unknown>) {
  return wirePayloadV2({ column_facets: [f] });
}

describe('facet identities: column_key must be source_table_id|source_analyte_id', () => {
  it('accepts a consistent row-axis and column-axis facet', () => {
    expect(() => parseCoveragePayload(withFacet(facet({})))).not.toThrow();
    expect(() => parseCoveragePayload(withFacet(facet({
      column_key: `${TABLE_A}|s8:col:3`, source_table_id: TABLE_A, source_analyte_id: 's8:col:3',
    })))).not.toThrow();
  });

  it.each([
    ['other table in the key', { column_key: `${TABLE_A}|row:8` }],
    ['other analyte in the key', { column_key: `${TABLE_R}|row:9` }],
    ['other axis in the key', { column_key: `${TABLE_R}|s8:col:8` }],
    ['other separator', { column_key: `${TABLE_R}:row:8` }],
    ['key with whitespace', { column_key: `${TABLE_R}|row:8 ` }],
    ['key without table', { column_key: 'row:8' }],
  ])('refuses a mismatched compound key: %s', (_name, over) => {
    expect(() => parseCoveragePayload(withFacet(facet(over)))).toThrow(CoverageParseError);
  });

  it.each([...MALFORMED_ROW_IDS, ...MALFORMED_COLUMN_IDS])('refuses a facet with analyte id %j even when the key matches', (id) => {
    expect(() => parseCoveragePayload(withFacet(facet({ source_analyte_id: id, column_key: `${TABLE_R}|${id}` }))))
      .toThrow(CoverageParseError);
  });

  it.each(MALFORMED_TABLE_IDS)('refuses a facet with table id %j even when the key matches', (id) => {
    expect(() => parseCoveragePayload(withFacet(facet({ source_table_id: id, column_key: `${id}|row:8` }))))
      .toThrow(CoverageParseError);
  });
});

describe('printed token blank text follows PostgreSQL btrim (spaces only)', () => {
  it('refuses empty and spaces-only text', () => {
    expect(() => normalizeSourcePositionRow(uninterpretedPosition({ printed_text: '' }))).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow(uninterpretedPosition({ printed_text: ' ' }))).toThrow(CoverageParseError);
    expect(() => normalizeSourcePositionRow(uninterpretedPosition({ printed_text: '    ' }))).toThrow(CoverageParseError);
  });

  it('accepts a tab-only or NBSP-only token (the table CHECK allows it), so the page does not fail', () => {
    expect(normalizeSourcePositionRow(uninterpretedPosition({ printed_text: '\t' })).printed_text).toBe('\t');
    expect(normalizeSourcePositionRow(uninterpretedPosition({ printed_text: '\u00a0' })).printed_text).toBe('\u00a0');
    expect(() => parseCoveragePayload(wirePayloadV2({
      positions: [uninterpretedPosition({ printed_text: '\t' })], filtered_total: 1,
    }))).not.toThrow();
  });
});
