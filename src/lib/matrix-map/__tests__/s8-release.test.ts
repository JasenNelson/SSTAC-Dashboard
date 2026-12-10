import { describe, expect, it, vi } from 'vitest';
import {
  S3_EXCLUSION_REASON,
  buildReleaseControlMap,
  fetchReleaseControlledDras,
  fetchUnlocatedSamples,
  isRpcMissingError,
  normalizeReleaseControlledDras,
  normalizeUnlocatedPayload,
  parseReleaseControlledDras,
  releaseNotesFor,
  s3DraIdSet,
} from '../s8-release';

const DRA_S3 = 'dra-s3';
const DRA_S1 = 'dra-s1';

function clientWith(result: unknown | (() => never)) {
  const rpc = vi.fn(async () => {
    if (typeof result === 'function') return (result as () => never)();
    return result as { data: unknown; error: { code?: string; message?: string } | null };
  });
  return { rpc, client: { schema: () => ({ rpc }) } };
}

describe('parseReleaseControlledDras: duplicate DRA ids fail closed (luna M11 P2-2)', () => {
  it('rejects the whole map when a DRA id repeats (S3 then S1 must never read as eligible)', () => {
    expect(parseReleaseControlledDras([
      { dra_id: DRA_S3, statistics_mode: 'S3', release_caveat: null, on_hold: true },
      { dra_id: DRA_S3, statistics_mode: 'S1', release_caveat: null, on_hold: false },
    ])).toBeNull();
  });

  it('treats ids differing only in letter case as the same DRA', () => {
    expect(parseReleaseControlledDras([
      { dra_id: 'AbC-1', statistics_mode: 'S3', release_caveat: null, on_hold: true },
      { dra_id: 'abc-1', statistics_mode: 'S1', release_caveat: null, on_hold: false },
    ])).toBeNull();
  });

  it('accepts distinct ids', () => {
    expect(parseReleaseControlledDras([
      { dra_id: DRA_S3, statistics_mode: 'S3', release_caveat: null, on_hold: true },
      { dra_id: DRA_S1, statistics_mode: 'S1', release_caveat: null, on_hold: false },
    ])).toHaveLength(2);
  });

  it('a duplicate in the release RPC answer is an error, never a map', async () => {
    const { client } = clientWith({
      data: [
        { dra_id: DRA_S3, statistics_mode: 'S3', release_caveat: null, on_hold: true },
        { dra_id: DRA_S3, statistics_mode: 'S1', release_caveat: null, on_hold: false },
      ],
      error: null,
    });
    const debug = vi.spyOn(console, 'debug').mockImplementation(() => {});
    try {
      expect((await fetchReleaseControlledDras(client)).status).toBe('error');
    } finally {
      debug.mockRestore();
    }
  });
});

describe('s8-release helpers', () => {
  it('recognises a missing-RPC error', () => {
    expect(isRpcMissingError({ code: 'PGRST202' })).toBe(true);
    expect(isRpcMissingError({ message: 'Could not find the function matrix_map.x in the schema cache' })).toBe(true);
    expect(isRpcMissingError({ code: '42501', message: 'denied' })).toBe(false);
    expect(isRpcMissingError({ message: 'Could not find the function matrix_map.f without parameters in the schema cache' })).toBe(true);
    expect(isRpcMissingError({ message: 'Could not find the function helper' })).toBe(false);
    expect(isRpcMissingError({ code: '42883', message: 'function matrix_map.g() does not exist' })).toBe(false);
    expect(isRpcMissingError(null)).toBe(false);
  });

  it('normalises an unlocated payload with null geometry and tier', () => {
    const payload = normalizeUnlocatedPayload({
      unlocated_samples: [
        { id: 's1', station_id: 'ST-1', display_name: 'Synthetic 1', classification: 'impacted', source_dra_id: DRA_S1 },
        { nope: true },
      ],
      total_unlocated: 7,
      returned_count: 1,
      truncated: true,
    });
    expect(payload.unlocated_samples).toHaveLength(1);
    expect(payload.unlocated_samples[0].geometry).toBeNull();
    expect(payload.unlocated_samples[0].coordinate_quality_tier).toBeNull();
    expect(payload.unlocated_samples[0].coordinate_state).toBe('unlocated');
    expect(payload.unlocated_samples[0].bnrrm_station_id).toBeNull();
    expect(payload.total_unlocated).toBe(7);
    expect(payload.truncated).toBe(true);
  });

  it('distinguishes missing from error for the unlocated RPC; never throws or console.errors', async () => {
    const debug = vi.spyOn(console, 'debug').mockImplementation(() => {});
    const error = vi.spyOn(console, 'error').mockImplementation(() => {});
    const missing = clientWith({ data: null, error: { code: 'PGRST202', message: 'Could not find the function' } });
    expect(await fetchUnlocatedSamples(missing.client)).toEqual({ status: 'missing' });
    const schemaCache = clientWith({ data: null, error: { message: 'Could not find the function matrix_map.fetch_unlocated_samples without parameters in the schema cache' } });
    expect(await fetchUnlocatedSamples(schemaCache.client)).toEqual({ status: 'missing' });
    expect(debug).not.toHaveBeenCalled();
    // a nested undefined function inside an existing RPC, or a bare 404, is a failure (fail closed)
    const nested = clientWith({ data: null, error: { code: '42883', message: 'function matrix_map.x(uuid) does not exist' } });
    expect(await fetchUnlocatedSamples(nested.client)).toEqual({ status: 'error' });
    const http404 = clientWith({ data: null, error: { code: '404', message: 'Not Found' } });
    expect(await fetchUnlocatedSamples(http404.client)).toEqual({ status: 'error' });
    // a "Could not find the function" message WITHOUT the schema-cache wording is a failure too
    const partial = clientWith({ data: null, error: { code: 'P0001', message: 'Could not find the function helper' } });
    expect(await fetchUnlocatedSamples(partial.client)).toEqual({ status: 'error' });
    debug.mockClear();
    const denied = clientWith({ data: null, error: { code: '42501', message: 'permission denied' } });
    expect(await fetchUnlocatedSamples(denied.client)).toEqual({ status: 'error' });
    const thrower = clientWith(() => {
      throw new Error('network');
    });
    expect(await fetchUnlocatedSamples(thrower.client)).toEqual({ status: 'error' });
    expect(debug).toHaveBeenCalledTimes(2);
    const ok = clientWith({ data: { unlocated_samples: [{ id: 's1', station_id: 'ST-1' }] }, error: null });
    const okResult = await fetchUnlocatedSamples(ok.client);
    expect(okResult.status).toBe('ok');
    // fail closed on a malformed success payload
    expect(await fetchUnlocatedSamples(clientWith({ data: null, error: null }).client)).toEqual({ status: 'error' });
    expect(await fetchUnlocatedSamples(clientWith({ data: { total_unlocated: 3 }, error: null }).client))
      .toEqual({ status: 'error' });
    expect(error).not.toHaveBeenCalled();
    debug.mockRestore();
    error.mockRestore();
  });

  it('normalises release-controlled DRAs and ignores unknown modes', () => {
    const dras = normalizeReleaseControlledDras([
      { dra_id: DRA_S3, statistics_mode: 'S3', release_caveat: 'Caveat text', on_hold: true },
      { dra_id: DRA_S1, statistics_mode: 'S1', release_caveat: null, on_hold: false },
      { dra_id: 'bad', statistics_mode: 'S9' },
      'junk',
    ]);
    expect(dras.map((d) => d.dra_id)).toEqual([DRA_S3, DRA_S1]);
    expect(normalizeReleaseControlledDras(null)).toEqual([]);
    const map = buildReleaseControlMap(dras);
    expect([...s3DraIdSet(map)]).toEqual([DRA_S3]);
  });

  it('distinguishes missing from error for the DRA RPC', async () => {
    const debug = vi.spyOn(console, 'debug').mockImplementation(() => {});
    const missing = clientWith({ data: null, error: { code: 'PGRST202', message: 'x' } });
    expect(await fetchReleaseControlledDras(missing.client)).toEqual({ status: 'missing' });
    expect(debug).not.toHaveBeenCalled();
    const denied = clientWith({ data: null, error: { code: '500', message: 'boom' } });
    expect(await fetchReleaseControlledDras(denied.client)).toEqual({ status: 'error' });
    const thrower = clientWith(() => {
      throw new Error('network');
    });
    expect(await fetchReleaseControlledDras(thrower.client)).toEqual({ status: 'error' });
    expect(debug).toHaveBeenCalledTimes(2);
    const ok = clientWith({ data: [{ dra_id: 'd1', statistics_mode: 'S3', release_caveat: null, on_hold: false }], error: null });
    const okResult = await fetchReleaseControlledDras(ok.client);
    expect(okResult.status).toBe('ok');
    // fail closed on rows the client cannot interpret
    const unknownMode = clientWith({ data: [{ dra_id: 'd1', statistics_mode: 'S4', on_hold: false }], error: null });
    expect(await fetchReleaseControlledDras(unknownMode.client)).toEqual({ status: 'error' });
    const noId = clientWith({ data: [{ statistics_mode: 'S3' }], error: null });
    expect(await fetchReleaseControlledDras(noId.client)).toEqual({ status: 'error' });
    const notArray = clientWith({ data: { dra_id: 'd1' }, error: null });
    expect(await fetchReleaseControlledDras(notArray.client)).toEqual({ status: 'error' });
    debug.mockRestore();
  });

  it('joins release notes from hold, S3 and caveat; blank otherwise', () => {
    const map = buildReleaseControlMap(
      normalizeReleaseControlledDras([
        { dra_id: DRA_S3, statistics_mode: 'S3', release_caveat: 'Caveat text', on_hold: true },
        { dra_id: DRA_S1, statistics_mode: 'S1', release_caveat: null, on_hold: false },
      ]),
    );
    expect(releaseNotesFor(DRA_S3, map)).toBe('Held; Excluded from statistics; Caveat text');
    expect(releaseNotesFor(DRA_S1, map)).toBe('');
    expect(releaseNotesFor('other', map)).toBe('');
    expect(releaseNotesFor(null, map)).toBe('');
    expect(S3_EXCLUSION_REASON).toBe(
      'Excluded from statistics: release statistics mode S3 (not authorized for statistics).',
    );
  });
});
