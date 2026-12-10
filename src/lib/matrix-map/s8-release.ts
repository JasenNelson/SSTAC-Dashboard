// S8 admin staging: client helpers for the three additive read RPCs
//   matrix_map.fetch_unlocated_samples()        -> samples with no verified location
//   matrix_map.fetch_release_controlled_dras()  -> per-DRA statistics mode / caveat / hold
//   matrix_map.fetch_measurements_with_release_state(uuid[]) -> measurement rows + the release map
//                                                  read in one snapshot (RowsReleaseState)
//
// The RPCs are absent until the migration is applied. When ALL of them are missing the UI degrades
// silently to today's behaviour (no thrown error, no user-visible message). A PARTIAL set (some
// present, some missing) is an inconsistent deployment and fails closed: release state 'unknown',
// statistics withheld, CSV eligibility 'unknown'.
//
// Plain ASCII only (code point <= 127).

import type {
  Classification,
  ClassificationConfidence,
  ClassificationSource,
  ReleaseControlledDra,
  UnlocatedSample,
} from '@/app/(dashboard)/matrix-map/types';
import type { MatrixMapMeasurementRow } from '@/stores/matrix-map/measurementStore';

export const S3_EXCLUSION_REASON =
  'Excluded from statistics: release statistics mode S3 (not authorized for statistics).';

export interface UnlocatedSamplesPayload {
  unlocated_samples: UnlocatedSample[];
  total_unlocated: number;
  returned_count: number;
  truncated: boolean;
}

export const EMPTY_UNLOCATED_PAYLOAD: UnlocatedSamplesPayload = {
  unlocated_samples: [],
  total_unlocated: 0,
  returned_count: 0,
  truncated: false,
};

interface RpcCapableClient {
  schema: (name: string) => {
    rpc: (fn: string, args?: Record<string, unknown>) => PromiseLike<{
      data: unknown;
      error: { code?: string; message?: string } | null;
    }>;
  };
}

/**
 * True only when PostgREST reports that the requested RPC itself is not exposed (migration not
 * applied): code PGRST202 or its schema-cache message. A nested 42883 ("function ... does not
 * exist" raised INSIDE an existing RPC) or a bare 404 is a real failure and must fail closed.
 */
export function isRpcMissingError(
  error: { code?: string; message?: string } | null | undefined,
): boolean {
  if (!error) return false;
  const code = error.code ?? '';
  const message = error.message ?? '';
  // Message form must be PostgREST's complete schema-cache wording, not any "could not find" text.
  return code === 'PGRST202' || /^could not find the function \S+.*\bin the schema cache\b/i.test(message);
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function str(value: unknown): string | null {
  return typeof value === 'string' ? value : null;
}

function classificationOf(value: unknown): Classification {
  return value === 'reference' || value === 'impacted' || value === 'unknown' ? value : 'unknown';
}

export function normalizeUnlocatedSample(value: unknown): UnlocatedSample | null {
  const row = asRecord(value);
  if (!row || typeof row.id !== 'string' || row.id === '') return null;
  const stationId = str(row.station_id) ?? row.id;
  return {
    id: row.id,
    bnrrm_station_id: typeof row.bnrrm_station_id === 'number' ? row.bnrrm_station_id : null,
    station_id: stationId,
    display_name: str(row.display_name) || stationId,
    geometry: null,
    coordinate_quality_tier: null,
    coordinate_state: 'unlocated',
    coordinate_source: str(row.coordinate_source) ?? '',
    classification: classificationOf(row.classification),
    classification_source: (str(row.classification_source) ?? 'data_unknown') as ClassificationSource,
    classification_rationale: str(row.classification_rationale),
    classification_confidence: (str(row.classification_confidence) as ClassificationConfidence | null),
    source_dra_id: str(row.source_dra_id),
    public: row.public === true,
    bc_region: str(row.bc_region),
    waterbody: str(row.waterbody),
    waterbody_type: str(row.waterbody_type),
  };
}

export function normalizeUnlocatedPayload(value: unknown): UnlocatedSamplesPayload {
  const record = asRecord(value);
  if (!record || !Array.isArray(record.unlocated_samples)) return EMPTY_UNLOCATED_PAYLOAD;
  const samples = record.unlocated_samples
    .map(normalizeUnlocatedSample)
    .filter((s): s is UnlocatedSample => s !== null);
  return {
    unlocated_samples: samples,
    total_unlocated:
      typeof record.total_unlocated === 'number' ? record.total_unlocated : samples.length,
    returned_count:
      typeof record.returned_count === 'number' ? record.returned_count : samples.length,
    truncated: record.truncated === true,
  };
}

export function normalizeReleaseControlledDras(value: unknown): ReleaseControlledDra[] {
  if (!Array.isArray(value)) return [];
  const out: ReleaseControlledDra[] = [];
  for (const item of value) {
    const row = asRecord(item);
    if (!row || typeof row.dra_id !== 'string' || row.dra_id === '') continue;
    // Only S1/S3 are valid. An unrecognised mode is ignored (treated as not release-controlled)
    // rather than guessed at.
    if (row.statistics_mode !== 'S1' && row.statistics_mode !== 'S3') continue;
    out.push({
      dra_id: row.dra_id,
      statistics_mode: row.statistics_mode,
      release_caveat: str(row.release_caveat),
      on_hold: row.on_hold === true,
    });
  }
  return out;
}

export function buildReleaseControlMap(
  dras: ReleaseControlledDra[],
): Record<string, ReleaseControlledDra> {
  const map: Record<string, ReleaseControlledDra> = {};
  for (const dra of dras) map[dra.dra_id] = dra;
  return map;
}

/** Set of DRA ids whose rows are excluded from statistics (statistics mode S3). */
export function s3DraIdSet(map: Record<string, ReleaseControlledDra>): ReadonlySet<string> {
  return new Set(
    Object.values(map)
      .filter((dra) => dra.statistics_mode === 'S3')
      .map((dra) => dra.dra_id),
  );
}

/** Joined release-notes text for one source DRA ('' when not release-controlled). */
export function releaseNotesFor(
  draId: string | null,
  map: Record<string, ReleaseControlledDra>,
): string {
  if (draId === null) return '';
  const dra = map[draId];
  if (!dra) return '';
  const parts: string[] = [];
  if (dra.on_hold) parts.push('Held');
  if (dra.statistics_mode === 'S3') parts.push('Excluded from statistics');
  if (dra.release_caveat && dra.release_caveat.trim() !== '') parts.push(dra.release_caveat.trim());
  return parts.join('; ');
}

export function isStatsExcludedRow(
  row: Pick<MatrixMapMeasurementRow, 'source_dra_id'>,
  excludedDraIds: ReadonlySet<string> | undefined,
): boolean {
  return Boolean(excludedDraIds && row.source_dra_id !== null && excludedDraIds.has(row.source_dra_id));
}

/**
 * Result of an S8 RPC fetch. 'missing' means the migration is not applied (no release-controlled
 * DRAs / unlocated samples can exist); 'error' means any other failure (state unknown).
 */
export type S8FetchResult<T> =
  | { status: 'ok'; data: T }
  | { status: 'missing' }
  | { status: 'error' };

/** Fetch unlocated samples. Never throws. */
export async function fetchUnlocatedSamples(
  client: RpcCapableClient,
): Promise<S8FetchResult<UnlocatedSamplesPayload>> {
  try {
    const { data, error } = await client.schema('matrix_map').rpc('fetch_unlocated_samples');
    if (error) {
      if (isRpcMissingError(error)) return { status: 'missing' };
      console.debug('fetch_unlocated_samples unavailable');
      return { status: 'error' };
    }
    // Fail closed: a success response without an unlocated_samples array is not "none".
    const record = asRecord(data);
    if (!record || !Array.isArray(record.unlocated_samples)) {
      console.debug('fetch_unlocated_samples returned a payload this client cannot interpret');
      return { status: 'error' };
    }
    return { status: 'ok', data: normalizeUnlocatedPayload(data) };
  } catch {
    console.debug('fetch_unlocated_samples unavailable');
    return { status: 'error' };
  }
}

/** Fetch release-controlled DRAs. Never throws. */
export async function fetchReleaseControlledDras(
  client: RpcCapableClient,
): Promise<S8FetchResult<ReleaseControlledDra[]>> {
  try {
    const { data, error } = await client.schema('matrix_map').rpc('fetch_release_controlled_dras');
    if (error) {
      if (isRpcMissingError(error)) return { status: 'missing' };
      console.debug('fetch_release_controlled_dras unavailable');
      return { status: 'error' };
    }
    // Fail closed: a row this client cannot interpret (missing id, unknown statistics mode) makes
    // the whole release map untrustworthy, so report an error (statistics withheld, CSV 'unknown').
    const parsed = parseReleaseControlledDras(data);
    if (parsed === null) {
      console.debug('fetch_release_controlled_dras returned rows this client cannot interpret');
      return { status: 'error' };
    }
    return { status: 'ok', data: parsed };
  } catch {
    console.debug('fetch_release_controlled_dras unavailable');
    return { status: 'error' };
  }
}

/**
 * Strict parse of a release-controlled DRA list (fetch_release_controlled_dras shape). Returns null
 * when any row cannot be interpreted, or when a DRA id appears more than once (the map would keep
 * only the last row, e.g. S1 overriding S3; luna M11 P2-2): the whole map is then untrustworthy
 * (fail closed).
 */
export function parseReleaseControlledDras(data: unknown): ReleaseControlledDra[] | null {
  if (!Array.isArray(data)) return null;
  const seen = new Set<string>();
  for (const item of data) {
    const row = asRecord(item);
    if (!row || typeof row.dra_id !== 'string' || row.dra_id === ''
      || (row.statistics_mode !== 'S1' && row.statistics_mode !== 'S3')) {
      return null;
    }
    const key = row.dra_id.toLowerCase();
    if (seen.has(key)) return null;
    seen.add(key);
  }
  return normalizeReleaseControlledDras(data);
}

/**
 * Release classification that travels WITH a set of measurement rows. 'ok' carries the release map
 * read in the same database snapshot as the rows (fetch_measurements_with_release_state), so a
 * concurrent publication, unpublication, soft delete or restore can never mislabel them.
 * 'baseline' = the S8 migration is not applied (no release control exists). 'pending' = release
 * state not loaded yet (rows are refetched when it settles). 'unknown' = inconsistent or failed.
 */
export type RowsReleaseState =
  | { status: 'ok'; byDraId: Record<string, ReleaseControlledDra> }
  | { status: 'baseline' }
  | { status: 'pending' }
  | { status: 'unknown' };

/**
 * Marker the S8 migration's fetch_samples_with_hidden_summary appends to data_snapshot_version.
 * That RPC keeps its existing name and signature, so it is reachable even while PostgREST's schema
 * cache has not exposed the new read RPCs yet. A snapshot carrying the marker proves the migration is
 * live, so "all S8 RPCs missing" must then be treated as an inconsistent state, never as baseline.
 */
export const S8_SNAPSHOT_MARKER = '|rc:';

// Fallback data_snapshot_version the page uses when the samples RPC failed (EMPTY_MAP_DATA): not
// a snapshot, so it proves nothing about the deployment.
export const SNAPSHOT_UNAVAILABLE = 'unavailable';

// Largest selection the export route accepts (selected_sample_ids). Client bulk-select controls must
// stay within it so a CSV export never fails on size (luna M8 P2-3).
export const MAX_EXPORT_SELECTED_SAMPLE_IDS = 1000;

export function snapshotShowsS8(version: string | null | undefined): boolean {
  return typeof version === 'string' && version.includes(S8_SNAPSHOT_MARKER);
}

export const RELEASE_UNKNOWN_MESSAGE =
  'Release-control state could not be loaded. Statistics are withheld until it loads.';
export const UNLOCATED_ERROR_MESSAGE = 'Samples without location could not be loaded.';

export type S8RpcClient = RpcCapableClient;
