// N1 coverage: client contract for matrix_map.fetch_coverage_with_release_state_v2.
//
// A "source position" is a recorded table cell of a release-controlled source (S8 or a retained
// cohort): a measurement, a source "NA" (not analyzed), a printed less-than whose detection-limit
// meaning is not established, or a printed token whose meaning is not established. It is
// deliberately NOT a measurement row: the type has no value, unit, detection_limit, qualifier or
// censored field, and the normaliser fails closed (throws) on any field or kind it does not know.
//
// The client calls ONLY matrix_map.fetch_coverage_with_release_state_v2 (20261217120000). V1
// (fetch_coverage_with_release_state, 20261214120000) stays live and unchanged for the pinned S8
// loader, but it is never called here and there is no fallback to it: if V2 is absent the result is
// 'absent' (fail closed). Every V2 count object has exactly four keys (printed_uninterpreted
// included); a three-key (V1-shaped) count object is refused.
//
// Plain ASCII only (code point <= 127).

import type { ReleaseControlledDra } from '@/app/(dashboard)/matrix-map/types';
import {
  isRpcMissingError,
  parseReleaseControlledDras,
  type S8RpcClient,
} from '@/lib/matrix-map/s8-release';

export const COVERAGE_RPC_NAME = 'fetch_coverage_with_release_state_v2';
/** The RPC accepts at most this many sample ids (as the map); the client never sends more. */
export const COVERAGE_MAX_SELECTED_IDS = 5000;
export const COVERAGE_PAGE_SIZE = 100;
export const COVERAGE_EXPORT_PAGE_SIZE = 1000;

export const POSITION_KINDS = ['MEASURED', 'NOT_ANALYZED', 'PRINTED_LESS_THAN', 'PRINTED_UNINTERPRETED'] as const;
export type PositionKind = (typeof POSITION_KINDS)[number];

export const COVERAGE_STATUS_LABEL: Record<PositionKind, string> = {
  MEASURED: 'Measured',
  NOT_ANALYZED: 'Not analyzed (source NA)',
  PRINTED_LESS_THAN: 'Printed less-than (detection-limit meaning not established)',
  PRINTED_UNINTERPRETED: 'Printed token, meaning not established',
};

/** Analyte axis of a source analyte id: 's8:col:<n>' (analytes are columns) or 'row:<n>' (transposed tables). */
export type AnalyteAxis = 'column' | 'row';
export interface AnalyteId {
  axis: AnalyteAxis;
  /** physical_column_index (column axis) or physical_row_index (row axis). */
  index: number;
}
// Exactly the two forms the table CHECK derives; the index is a canonical non-negative integer (no sign, no
// leading zero, no fraction, no whitespace).
const ANALYTE_ID_RE = /^(s8:col|row):(0|[1-9][0-9]*)$/;
/** '<source document sha256>:p<page>:t<first 16 hex of sha256(table label)>' (the table CHECK's form). */
export const SOURCE_TABLE_ID_RE = /^[0-9a-f]{64}:p[1-9][0-9]*:t[0-9a-f]{16}$/;

/** The only way axis and index are derived from a source analyte id. null for anything else. */
export function parseAnalyteId(sourceAnalyteId: string): AnalyteId | null {
  const m = ANALYTE_ID_RE.exec(sourceAnalyteId);
  if (!m) return null;
  const index = Number(m[2]);
  if (!Number.isSafeInteger(index)) return null;
  return { axis: m[1] === 'row' ? 'row' : 'column', index };
}

export function analyteAxisOf(sourceAnalyteId: string): AnalyteAxis | null {
  return parseAnalyteId(sourceAnalyteId)?.axis ?? null;
}

export interface SourcePositionRow {
  sample_id: string;
  sample_display_name: string;
  sample_station_id: string;
  sample_event_id: string | null;
  event_date: string | null;
  date_precision: string;
  position_kind: PositionKind;
  source_occurrence_id: string;
  source_table_id: string;
  source_table_label: string;
  source_analyte_id: string;
  printed_analyte: string;
  substance_key: string | null;
  substance_display_name: string | null;
  printed_text: string;
  printed_threshold: string | null;
  printed_unit: string | null;
  stored_measurement_value: string | null;
  stored_measurement_unit: string | null;
  stored_measurement_qualifier: string | null;
  stored_measurement_censored: string | null;
  source_page: number;
  source_row_index: number;
  source_physical_column_index: number;
  original_line_sha256: string;
  coordinate_state: string;
  source_dra_id: string | null;
  source_dra_title: string | null;
}

export interface CoverageKindCounts {
  measured: number;
  not_analyzed: number;
  printed_less_than: number;
  printed_uninterpreted: number;
}

export interface CoverageDraCounts extends CoverageKindCounts {
  source_dra_id: string;
}

export interface CoverageColumnFacet extends CoverageKindCounts {
  column_key: string;
  source_table_id: string;
  source_analyte_id: string;
  printed_label: string;
  source_table_label: string;
  bound_catalog_names: string[];
}

export interface CoveragePayload {
  positions: SourcePositionRow[];
  filtered_total: number;
  counts_by_kind: { filtered: CoverageKindCounts; unfiltered: CoverageKindCounts };
  counts_by_dra: CoverageDraCounts[];
  column_facets: CoverageColumnFacet[];
  samples_with_positions: string[];
  release_controlled_dras: ReleaseControlledDra[];
}

export class CoverageParseError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'CoverageParseError';
  }
}

// ---------------------------------------------------------------------------
// Strict normalisers
// ---------------------------------------------------------------------------

// Bare measurement-vocabulary names that must never appear on a source position.
const FORBIDDEN_POSITION_FIELDS = ['value', 'unit', 'detection_limit', 'qualifier', 'censored'] as const;

export const POSITION_FIELDS = [
  'sample_id', 'sample_display_name', 'sample_station_id', 'sample_event_id', 'event_date',
  'date_precision', 'position_kind', 'source_occurrence_id', 'source_table_id', 'source_table_label',
  'source_analyte_id', 'printed_analyte', 'substance_key', 'substance_display_name', 'printed_text',
  'printed_threshold', 'printed_unit', 'stored_measurement_value', 'stored_measurement_unit',
  'stored_measurement_qualifier', 'stored_measurement_censored', 'source_page', 'source_row_index',
  'source_physical_column_index', 'original_line_sha256', 'coordinate_state', 'source_dra_id',
  'source_dra_title',
] as const;
const POSITION_FIELD_SET: ReadonlySet<string> = new Set(POSITION_FIELDS);

function fail(what: string): never {
  throw new CoverageParseError(`unreadable coverage payload: ${what}`);
}

function asRecord(value: unknown, what: string): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) fail(what);
  return value as Record<string, unknown>;
}

function exactKeys(record: Record<string, unknown>, keys: readonly string[], what: string) {
  const allowed = new Set(keys);
  for (const key of Object.keys(record)) {
    if (!allowed.has(key)) fail(`${what} has an unknown field`);
  }
  for (const key of keys) {
    if (!(key in record)) fail(`${what} is missing a field`);
  }
}

function reqString(value: unknown, what: string, allowEmpty = false): string {
  if (typeof value !== 'string' || (!allowEmpty && value === '')) fail(what);
  return value;
}

function nullString(value: unknown, what: string): string | null {
  if (value === null) return null;
  if (typeof value !== 'string') fail(what);
  return value;
}

function reqTableId(value: unknown, what: string): string {
  const s = reqString(value, what);
  if (!SOURCE_TABLE_ID_RE.test(s)) fail(`${what} is not a source table id`);
  return s;
}

function reqAnalyteId(value: unknown, what: string): string {
  const s = reqString(value, what);
  if (parseAnalyteId(s) === null) fail(`${what} is not 's8:col:<n>' or 'row:<n>'`);
  return s;
}

function reqCount(value: unknown, what: string): number {
  if (typeof value !== 'number' || !Number.isInteger(value) || value < 0) fail(what);
  return value;
}

function reqIndex(value: unknown, what: string): number {
  if (typeof value !== 'number' || !Number.isInteger(value) || value < 0) fail(what);
  return value;
}

function isPositionKind(value: unknown): value is PositionKind {
  return typeof value === 'string' && (POSITION_KINDS as readonly string[]).includes(value);
}

/** Strict: throws CoverageParseError on any unknown/forbidden field, unknown kind or bad type. */
export function normalizeSourcePositionRow(value: unknown): SourcePositionRow {
  const row = asRecord(value, 'position is not an object');
  for (const key of FORBIDDEN_POSITION_FIELDS) {
    if (key in row) fail('position carries a measurement field');
  }
  for (const key of Object.keys(row)) {
    if (!POSITION_FIELD_SET.has(key)) fail('position has an unknown field');
  }
  for (const key of POSITION_FIELDS) {
    if (!(key in row)) fail('position is missing a field');
  }
  if (!isPositionKind(row.position_kind)) fail('unknown position_kind');
  const kind = row.position_kind;
  const out: SourcePositionRow = {
    sample_id: reqString(row.sample_id, 'sample_id'),
    sample_display_name: reqString(row.sample_display_name, 'sample_display_name', true),
    sample_station_id: reqString(row.sample_station_id, 'sample_station_id', true),
    sample_event_id: nullString(row.sample_event_id, 'sample_event_id'),
    event_date: nullString(row.event_date, 'event_date'),
    date_precision: reqString(row.date_precision, 'date_precision', true),
    position_kind: kind,
    source_occurrence_id: reqString(row.source_occurrence_id, 'source_occurrence_id'),
    source_table_id: reqTableId(row.source_table_id, 'source_table_id'),
    source_table_label: reqString(row.source_table_label, 'source_table_label', true),
    source_analyte_id: reqAnalyteId(row.source_analyte_id, 'source_analyte_id'),
    printed_analyte: reqString(row.printed_analyte, 'printed_analyte', true),
    substance_key: nullString(row.substance_key, 'substance_key'),
    substance_display_name: nullString(row.substance_display_name, 'substance_display_name'),
    printed_text: reqString(row.printed_text, 'printed_text'),
    printed_threshold: nullString(row.printed_threshold, 'printed_threshold'),
    printed_unit: nullString(row.printed_unit, 'printed_unit'),
    stored_measurement_value: nullString(row.stored_measurement_value, 'stored_measurement_value'),
    stored_measurement_unit: nullString(row.stored_measurement_unit, 'stored_measurement_unit'),
    stored_measurement_qualifier: nullString(row.stored_measurement_qualifier, 'stored_measurement_qualifier'),
    stored_measurement_censored: nullString(row.stored_measurement_censored, 'stored_measurement_censored'),
    source_page: reqIndex(row.source_page, 'source_page'),
    source_row_index: reqIndex(row.source_row_index, 'source_row_index'),
    source_physical_column_index: reqIndex(row.source_physical_column_index, 'source_physical_column_index'),
    original_line_sha256: reqString(row.original_line_sha256, 'original_line_sha256'),
    coordinate_state: reqString(row.coordinate_state, 'coordinate_state', true),
    source_dra_id: nullString(row.source_dra_id, 'source_dra_id'),
    source_dra_title: nullString(row.source_dra_title, 'source_dra_title'),
  };
  // Stored measurement fields exist only for a MEASURED position; a threshold never for NA or measured.
  if (kind !== 'MEASURED') {
    if (
      out.stored_measurement_value !== null || out.stored_measurement_unit !== null
      || out.stored_measurement_qualifier !== null || out.stored_measurement_censored !== null
    ) {
      fail('stored measurement fields on a non-measured position');
    }
  }
  if (kind !== 'PRINTED_LESS_THAN' && out.printed_threshold !== null) {
    fail('printed_threshold on a position that is not a printed less-than');
  }
  if (kind === 'NOT_ANALYZED' && out.printed_unit !== null) {
    fail('printed_unit on a not-analyzed position');
  }
  // A printed less-than record is complete or it is refused (mirrors the table CHECK): threshold, unit, '<' text.
  if (kind === 'PRINTED_LESS_THAN') {
    if (out.printed_threshold === null || out.printed_unit === null || !out.printed_text.trimStart().startsWith('<')) {
      fail('incomplete printed less-than position (threshold, unit and printed < text are required)');
    }
  }
  // A printed token whose meaning is not established keeps its verbatim, non-blank printed text. Blank means
  // exactly what the table CHECK means: PostgreSQL btrim() with no character list strips SPACES only, so a
  // spaces-only text is refused and a tab or NBSP token (allowed by the CHECK) is accepted, never failing the
  // page. Threshold and stored measurement fields are already refused above; the unit may be null.
  if (kind === 'PRINTED_UNINTERPRETED' && /^ *$/.test(out.printed_text)) {
    fail('printed token position without printed text');
  }
  return out;
}

const COUNT_KEYS = ['measured', 'not_analyzed', 'printed_less_than', 'printed_uninterpreted'] as const;

/** Exactly the four V2 count keys (plus the caller's extra keys); a three-key (V1) object is refused. */
function parseKindCounts(value: unknown, what: string, extra: readonly string[] = []): Record<string, unknown> {
  const record = asRecord(value, what);
  exactKeys(record, [...COUNT_KEYS, ...extra], what);
  for (const key of COUNT_KEYS) reqCount(record[key], what);
  return record;
}

function kindCounts(record: Record<string, unknown>): CoverageKindCounts {
  return {
    measured: record.measured as number,
    not_analyzed: record.not_analyzed as number,
    printed_less_than: record.printed_less_than as number,
    printed_uninterpreted: record.printed_uninterpreted as number,
  };
}

const PAYLOAD_KEYS = [
  'positions', 'filtered_total', 'counts_by_kind', 'counts_by_dra', 'column_facets',
  'samples_with_positions', 'release_controlled_dras',
] as const;

/** Strict parse of the whole RPC result; throws CoverageParseError on anything unexpected. */
export function parseCoveragePayload(data: unknown): CoveragePayload {
  const root = asRecord(data, 'payload is not an object');
  exactKeys(root, PAYLOAD_KEYS, 'payload');
  if (!Array.isArray(root.positions)) fail('positions is not an array');
  const positions = root.positions.map(normalizeSourcePositionRow);
  const filteredTotal = reqCount(root.filtered_total, 'filtered_total');

  const byKind = asRecord(root.counts_by_kind, 'counts_by_kind');
  exactKeys(byKind, ['filtered', 'unfiltered'], 'counts_by_kind');
  const countsByKind = {
    filtered: kindCounts(parseKindCounts(byKind.filtered, 'counts_by_kind.filtered')),
    unfiltered: kindCounts(parseKindCounts(byKind.unfiltered, 'counts_by_kind.unfiltered')),
  };

  if (!Array.isArray(root.counts_by_dra)) fail('counts_by_dra is not an array');
  const countsByDra = root.counts_by_dra.map((item): CoverageDraCounts => {
    const rec = parseKindCounts(item, 'counts_by_dra entry', ['source_dra_id']);
    return { source_dra_id: reqString(rec.source_dra_id, 'counts_by_dra.source_dra_id'), ...kindCounts(rec) };
  });

  if (!Array.isArray(root.column_facets)) fail('column_facets is not an array');
  const columnFacets = root.column_facets.map((item): CoverageColumnFacet => {
    const rec = parseKindCounts(item, 'column_facets entry', [
      'column_key', 'source_table_id', 'source_analyte_id', 'printed_label', 'source_table_label',
      'bound_catalog_names',
    ]);
    if (!Array.isArray(rec.bound_catalog_names) || !rec.bound_catalog_names.every((n) => typeof n === 'string')) {
      fail('bound_catalog_names is not a string array');
    }
    const sourceTableId = reqTableId(rec.source_table_id, 'facet source_table_id');
    const sourceAnalyteId = reqAnalyteId(rec.source_analyte_id, 'facet source_analyte_id');
    const columnKey = reqString(rec.column_key, 'column_key');
    if (columnKey !== columnFilterValue(sourceTableId, sourceAnalyteId)) {
      fail('column_key is not <source_table_id>|<source_analyte_id>');
    }
    return {
      column_key: columnKey,
      source_table_id: sourceTableId,
      source_analyte_id: sourceAnalyteId,
      printed_label: reqString(rec.printed_label, 'printed_label', true),
      source_table_label: reqString(rec.source_table_label, 'facet source_table_label', true),
      bound_catalog_names: rec.bound_catalog_names as string[],
      ...kindCounts(rec),
    };
  });

  if (!Array.isArray(root.samples_with_positions)
    || !root.samples_with_positions.every((id) => typeof id === 'string' && id !== '')) {
    fail('samples_with_positions is not a string array');
  }
  const dras = parseReleaseControlledDras(root.release_controlled_dras);
  if (dras === null) fail('release_controlled_dras cannot be interpreted');

  return {
    positions,
    filtered_total: filteredTotal,
    counts_by_kind: countsByKind,
    counts_by_dra: countsByDra,
    column_facets: columnFacets,
    samples_with_positions: root.samples_with_positions as string[],
    release_controlled_dras: dras,
  };
}

// ---------------------------------------------------------------------------
// Keys and freshness
// ---------------------------------------------------------------------------

export function columnFilterValue(sourceTableId: string, sourceAnalyteId: string): string {
  return `${sourceTableId}|${sourceAnalyteId}`;
}

/** Canonical filter signature: sorted p_kinds + sorted p_columns (order never matters). */
export function coverageFilterSignature(kinds: readonly string[], columns: readonly string[]): string {
  return JSON.stringify([[...new Set(kinds)].sort(), [...new Set(columns)].sort()]);
}

export interface CoverageKeyParts {
  stateOwnerId: string | null;
  selectionKey: string;
  settledSeq: number;
  filterSignature: string;
  offset: number;
  limit: number;
}

/** Scope = everything except the page: a change of scope or total restarts paging. */
export function coverageScopeKey(parts: Omit<CoverageKeyParts, 'offset' | 'limit'>): string {
  return JSON.stringify([parts.stateOwnerId, parts.selectionKey, parts.settledSeq, parts.filterSignature]);
}

export function coverageRequestKey(parts: CoverageKeyParts): string {
  return JSON.stringify([
    parts.stateOwnerId, parts.selectionKey, parts.settledSeq, parts.filterSignature, parts.offset, parts.limit,
  ]);
}

/**
 * True when a selection row/object carries source-position fields. Statistics must never receive
 * such a row (a position is not a measurement; NA has no value).
 */
export class SourcePositionInStatsError extends Error {
  constructor() {
    super('Source positions are not measurements: statistics refused.');
    this.name = 'SourcePositionInStatsError';
  }
}

export function carriesSourcePosition(row: unknown): boolean {
  if (!row || typeof row !== 'object') return false;
  for (const key of Object.keys(row as Record<string, unknown>)) {
    if (key === 'position_kind' || key.startsWith('stored_measurement_')) return true;
  }
  return false;
}

// ---------------------------------------------------------------------------
// RPC client
// ---------------------------------------------------------------------------

export type CoverageFetchResult =
  | { status: 'ok'; payload: CoveragePayload }
  | { status: 'absent' }
  | { status: 'unavailable' };

export interface CoverageRequest {
  sampleIds: string[];
  kinds: readonly string[];
  columns: readonly string[];
  limit: number;
  offset: number;
}

interface CoverageRpcError { code?: string; message?: string; status?: number }

/**
 * 'absent' = the function is not exposed (migration not applied): only the PostgREST missing-function signature
 * (PGRST202 / its schema-cache message, via isRpcMissingError). Every other error, including a bare HTTP 404 from a
 * gateway, is 'unavailable' (contract 13.6; never "zero positions" and never a silently hidden switch).
 */
export function classifyCoverageError(
  error: CoverageRpcError | null | undefined,
  httpStatus?: number,
): 'absent' | 'unavailable' {
  if (!error) return 'unavailable';
  if (isRpcMissingError(error)) return 'absent';
  void httpStatus; // a bare 404 is not proof the function is missing
  return 'unavailable';
}

/** Never throws. The RPC is called as matrix_map.fetch_coverage_with_release_state_v2 (COVERAGE_RPC_NAME). */
export async function fetchCoverage(
  client: S8RpcClient,
  request: CoverageRequest,
): Promise<CoverageFetchResult> {
  if (request.sampleIds.length === 0 || request.sampleIds.length > COVERAGE_MAX_SELECTED_IDS) {
    return { status: 'unavailable' };
  }
  try {
    const result = await client.schema('matrix_map').rpc(COVERAGE_RPC_NAME, {
      p_sample_ids: request.sampleIds,
      p_kinds: request.kinds.length > 0 ? [...new Set(request.kinds)].sort() : null,
      p_columns: request.columns.length > 0 ? [...new Set(request.columns)].sort() : null,
      p_limit: request.limit,
      p_offset: request.offset,
    });
    const { data, error } = result as { data: unknown; error: CoverageRpcError | null; status?: number };
    if (error) return { status: classifyCoverageError(error, (result as { status?: number }).status) };
    return { status: 'ok', payload: parseCoveragePayload(data) };
  } catch (err) {
    if (err instanceof CoverageParseError) {
      console.debug('coverage payload could not be interpreted');
    } else {
      console.debug('coverage unavailable');
    }
    return { status: 'unavailable' };
  }
}

/** Canonical text of a release map, used to detect a release change between export pages. */
export function releaseSignature(dras: readonly ReleaseControlledDra[]): string {
  return JSON.stringify(
    [...dras]
      .sort((a, b) => a.dra_id.localeCompare(b.dra_id))
      .map((d) => [d.dra_id, d.statistics_mode, d.release_caveat, d.on_hold]),
  );
}
