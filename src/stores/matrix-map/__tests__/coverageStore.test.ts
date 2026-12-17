// N1 coverage store: freshness key, request generation, stale-response drop, page restart,
// user-switch clear, over-cap and absent handling. Synthetic fixtures only. Plain ASCII only.

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useMatrixMapCoverageStore, type CoverageSyncContext } from '../coverageStore';
import { coverageRequestKey, coverageFilterSignature } from '@/lib/matrix-map/coverage';
import { counts, wirePayload } from '@/lib/matrix-map/__tests__/coverage-fixtures';

type Deferred = { args: Record<string, unknown>; resolve: (v: unknown) => void };

function makeClient() {
  const calls: Deferred[] = [];
  const rpc = vi.fn((_fn: string, args: Record<string, unknown>) =>
    new Promise((resolve) => { calls.push({ args, resolve }); }));
  return { calls, rpc, client: { schema: () => ({ rpc }) } as unknown as CoverageSyncContext['client'] };
}

const OK = (over: Record<string, unknown> = {}) => ({ data: wirePayload(over), error: null });

function ctx(client: CoverageSyncContext['client'], over: Partial<CoverageSyncContext> = {}): CoverageSyncContext {
  return {
    client, stateOwnerId: 'user-a', sampleIds: ['s1'], selectionKey: 's1', settledSeq: 1, applyViewState: true, ...over,
  };
}
const flush = () => new Promise((r) => setTimeout(r, 0));
const state = () => useMatrixMapCoverageStore.getState();

describe('coverageStore', () => {
  beforeEach(() => {
    state().clear();
  });

  it('never calls with an empty selection or without a user', () => {
    const { rpc, client } = makeClient();
    state().sync(ctx(client, { sampleIds: [], selectionKey: '' }));
    state().sync(ctx(client, { stateOwnerId: null }));
    expect(rpc).not.toHaveBeenCalled();
    expect(state().status).toBe('idle');
  });

  it('over 5000 ids: over-cap status, no call', () => {
    const { rpc, client } = makeClient();
    const ids = Array.from({ length: 5001 }, (_, i) => `s${i}`);
    state().sync(ctx(client, { sampleIds: ids, selectionKey: ids.join('|') }));
    expect(rpc).not.toHaveBeenCalled();
    expect(state().status).toBe('overcap');
  });

  it('holds the answer under the freshness key and does not refetch for the same key', async () => {
    const { calls, rpc, client } = makeClient();
    state().sync(ctx(client));
    expect(state().status).toBe('loading');
    calls[0].resolve(OK());
    await flush();
    expect(state().status).toBe('ok');
    expect(state().availability).toBe('present');
    expect(state().key).toBe(coverageRequestKey({
      stateOwnerId: 'user-a', selectionKey: 's1', settledSeq: 1,
      filterSignature: coverageFilterSignature([], []), offset: 0, limit: 100,
    }));
    state().sync(ctx(client));
    expect(rpc).toHaveBeenCalledTimes(1);
  });

  it('a slow response for an older filter never overwrites a newer one', async () => {
    const { calls, client } = makeClient();
    state().sync(ctx(client));
    state().setKinds(['NOT_ANALYZED']);
    state().sync(ctx(client));
    expect(calls).toHaveLength(2);
    // newer (filtered) answers first, then the stale unfiltered answer arrives late
    calls[1].resolve(OK({ filtered_total: 1, positions: [] }));
    await flush();
    expect(state().payload?.filtered_total).toBe(1);
    calls[0].resolve(OK({ filtered_total: 3 }));
    await flush();
    expect(state().payload?.filtered_total).toBe(1);
    expect(calls[1].args.p_kinds).toEqual(['NOT_ANALYZED']);
  });

  it('a slow response for an older page never overwrites a newer page', async () => {
    const { calls, client } = makeClient();
    state().sync(ctx(client));
    calls[0].resolve(OK({ filtered_total: 250 }));
    await flush();
    state().setPage(1);
    state().sync(ctx(client));
    state().setPage(2);
    state().sync(ctx(client));
    expect(calls.map((c) => c.args.p_offset)).toEqual([0, 100, 200]);
    calls[2].resolve(OK({ filtered_total: 250 }));
    await flush();
    calls[1].resolve(OK({ filtered_total: 250 }));
    await flush();
    expect(state().key).toContain('200');
    expect(state().status).toBe('ok');
  });

  it('a user switch (clear) drops the held answer and discards the in-flight response', async () => {
    const { calls, client } = makeClient();
    state().sync(ctx(client));
    calls[0].resolve(OK());
    await flush();
    expect(state().payload).not.toBeNull();
    state().clear();
    expect(state().payload).toBeNull();
    expect(state().availability).toBe('unknown');
    state().sync(ctx(client, { stateOwnerId: 'user-b' }));
    state().clear();
    calls[1].resolve(OK());
    await flush();
    expect(state().payload).toBeNull();
    expect(state().status).toBe('idle');
  });

  it('a different state owner is a different key (no cross-user reuse)', async () => {
    const { calls, rpc, client } = makeClient();
    state().sync(ctx(client));
    calls[0].resolve(OK());
    await flush();
    const keyA = state().key;
    state().sync(ctx(client, { stateOwnerId: 'user-b' }));
    expect(rpc).toHaveBeenCalledTimes(2);
    expect(state().key).not.toBe(keyA);
  });

  it('invalidate (release reload) drops data and a response that was in flight', async () => {
    const { calls, client } = makeClient();
    state().sync(ctx(client));
    state().invalidate();
    calls[0].resolve(OK());
    await flush();
    expect(state().payload).toBeNull();
    expect(state().status).toBe('idle');
  });

  it('a new release settledSeq refetches and restarts at page 1', async () => {
    const { calls, client } = makeClient();
    state().sync(ctx(client));
    calls[0].resolve(OK({ filtered_total: 250 }));
    await flush();
    state().setPage(2);
    state().sync(ctx(client));
    calls[1].resolve(OK({ filtered_total: 250 }));
    await flush();
    expect(state().page).toBe(2);
    state().sync(ctx(client, { settledSeq: 2 }));
    expect(state().page).toBe(0);
    expect(calls[2].args.p_offset).toBe(0);
  });

  it('page restart when filtered_total or counts_by_kind change under a later page', async () => {
    const { calls, client } = makeClient();
    state().sync(ctx(client));
    calls[0].resolve(OK({ filtered_total: 250 }));
    await flush();
    state().setPage(1);
    state().sync(ctx(client));
    // totals moved while the user was on page 2
    calls[1].resolve(OK({ filtered_total: 240 }));
    await flush();
    expect(state().page).toBe(0);
    expect(calls).toHaveLength(3);
    expect(calls[2].args.p_offset).toBe(0);
    calls[2].resolve(OK({ filtered_total: 240 }));
    await flush();
    expect(state().status).toBe('ok');
    expect(state().payload?.filtered_total).toBe(240);

    // same, for counts_by_kind only
    state().setPage(1);
    state().sync(ctx(client));
    calls[3].resolve(OK({ filtered_total: 240, counts_by_kind: { filtered: counts(2, 1, 1), unfiltered: counts(2, 1, 1) } }));
    await flush();
    expect(state().page).toBe(0);
  });

  it('a filter or selection change restarts at page 1; selection change clears the filters', async () => {
    const { calls, client } = makeClient();
    state().sync(ctx(client));
    calls[0].resolve(OK({ filtered_total: 250 }));
    await flush();
    state().setPage(2);
    state().setColumns(['t|a']);
    expect(state().page).toBe(0);
    state().sync(ctx(client));
    expect(calls[1].args).toMatchObject({ p_columns: ['t|a'], p_offset: 0 });
    state().sync(ctx(client, { sampleIds: ['s2'], selectionKey: 's2' }));
    expect(state().columns).toEqual([]);
    expect(calls[2].args).toMatchObject({ p_columns: null, p_sample_ids: ['s2'] });
  });

  it('measurements view fetches unfiltered page 1 (applyViewState false)', async () => {
    const { calls, client } = makeClient();
    state().setKinds(['MEASURED']);
    state().setPage(3);
    state().sync(ctx(client, { applyViewState: false }));
    expect(calls[0].args).toMatchObject({ p_kinds: null, p_columns: null, p_offset: 0, p_limit: 100 });
  });

  it('absent: availability absent, no further calls until a user switch', async () => {
    const { calls, rpc, client } = makeClient();
    state().sync(ctx(client));
    calls[0].resolve({ data: null, error: { code: 'PGRST202', message: 'x' } });
    await flush();
    expect(state().status).toBe('absent');
    expect(state().availability).toBe('absent');
    state().sync(ctx(client, { sampleIds: ['s2'], selectionKey: 's2' }));
    expect(rpc).toHaveBeenCalledTimes(1);
    state().clear();
    state().sync(ctx(client));
    expect(rpc).toHaveBeenCalledTimes(2);
  });

  it('any other error: unavailable, availability present, never an empty payload', async () => {
    const { calls, client } = makeClient();
    state().sync(ctx(client));
    calls[0].resolve({ data: null, error: { code: '500', message: 'boom' } });
    await flush();
    expect(state().status).toBe('unavailable');
    expect(state().availability).toBe('present');
    expect(state().payload).toBeNull();
  });
});
