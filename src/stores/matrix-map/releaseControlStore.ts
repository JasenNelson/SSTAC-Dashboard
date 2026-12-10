import { create } from 'zustand';
import type { ReleaseControlledDra, UnlocatedSample } from '@/app/(dashboard)/matrix-map/types';
import {
  buildReleaseControlMap,
  fetchReleaseControlledDras,
  fetchUnlocatedSamples,
  snapshotShowsS8,
  SNAPSHOT_UNAVAILABLE,
  type S8RpcClient,
} from '@/lib/matrix-map/s8-release';

// S8 admin staging: release-controlled DRAs (statistics mode / caveat / hold, keyed by dra_id)
// and unlocated samples. Loading is single-flight and owned by the store, so the result is
// always written no matter which component (if any) is mounted when the request settles.
//
// 'missing' = the migration is not applied (nothing release-controlled can exist): silent.
// 'error'   = anything else: state unknown, surfaced visibly by the consumers.
export type S8LoadStatus = 'idle' | 'loading' | 'ready' | 'missing' | 'error';
type RpcStatus = 'idle' | 'ok' | 'missing' | 'error';

interface ReleaseControlState {
  status: S8LoadStatus;
  draStatus: RpcStatus;
  unlocatedStatus: RpcStatus;
  byDraId: Record<string, ReleaseControlledDra>;
  unlocated: UnlocatedSample[];
  // The authenticated user this state was loaded for. Admin-only data must never be served to
  // a different user, so every load and read path is keyed on this id.
  loadedForUserId: string | null;
  // Samples-RPC data_snapshot_version this state was loaded against, and the newest one seen. The
  // version ends with a digest of exactly what fetch_release_controlled_dras returns to this caller,
  // so it moves whenever the release map would change (new cohort, publication, unpublication, soft
  // delete/restore, statistics mode, hold); a newer version means the map may be stale.
  loadSnapshot: string | null;
  latestSnapshot: string | null;
  // Bumped (never reused) every time a load settles. The measurement panel refetches on every change,
  // and each refetch reads rows together with their release map in one snapshot
  // (fetch_measurements_with_release_state), so rows are never classified by a different moment.
  settledSeq: number;
  noteSnapshot: (client: S8RpcClient, userId: string | null, version: string | null | undefined) => void;
  setReleaseControl: (byDraId: Record<string, ReleaseControlledDra>) => void;
  ensureLoaded: (client: S8RpcClient, userId: string | null) => Promise<void>;
  refresh: (client: S8RpcClient, userId: string | null) => Promise<void>;
  // Resets only when the held state belongs to a user other than `userId` (or userId is null).
  resetUnlessUser: (userId: string | null) => void;
  reset: () => void;
}

const INITIAL = {
  status: 'idle' as S8LoadStatus,
  draStatus: 'idle' as RpcStatus,
  unlocatedStatus: 'idle' as RpcStatus,
  byDraId: {} as Record<string, ReleaseControlledDra>,
  unlocated: [] as UnlocatedSample[],
  loadedForUserId: null as string | null,
  loadSnapshot: null as string | null,
  latestSnapshot: null as string | null,
  settledSeq: 0,
};

let settledCounter = 0;

let inFlight: Promise<void> | null = null;
// Bumped by every forced fetch and by reset(); a settling request with a stale generation is dropped.
let generation = 0;

function overallStatus(dra: RpcStatus, unl: RpcStatus): S8LoadStatus {
  if (dra === 'error' || unl === 'error') return 'error';
  if (dra === 'missing' && unl === 'missing') return 'missing';
  return 'ready';
}

export const useMatrixMapReleaseControlStore = create<ReleaseControlState>()((set, get) => {
  function start(client: S8RpcClient, userId: string): Promise<void> {
    const myGeneration = ++generation;
    // Both RPC states return to 'idle' for the whole load: the table and statistics treat release state
    // as pending, and the previous unlocated list is withdrawn, so a sample of a DRA that was just
    // unpublished or soft-deleted is never shown from the stale list (fail closed; luna M5 P2).
    set({
      status: 'loading',
      draStatus: 'idle',
      unlocatedStatus: 'idle',
      unlocated: [],
      loadedForUserId: userId,
      loadSnapshot: get().latestSnapshot,
    });
    const promise = (async () => {
      const [unlocatedResult, draResult] = await Promise.all([
        fetchUnlocatedSamples(client),
        fetchReleaseControlledDras(client),
      ]);
      // Stale (reset, forced refresh, or a different user became current): never write.
      if (myGeneration !== generation || get().loadedForUserId !== userId) return;
      // "missing" means "migration not applied" only when BOTH RPCs are missing. One present and the
      // other missing (e.g. a stale schema cache) is an inconsistent state: fail closed as error.
      // Both missing while the samples snapshot proves the migration is live (S8 marker) is a stale
      // schema cache, not a pre-S8 deployment: also fail closed (luna M7 P2).
      const migrationLive = snapshotShowsS8(get().latestSnapshot);
      const draStatus: RpcStatus =
        (draResult.status === 'missing' && (unlocatedResult.status !== 'missing' || migrationLive))
          ? 'error' : draResult.status;
      const unlocatedStatus: RpcStatus =
        (unlocatedResult.status === 'missing' && (draResult.status !== 'missing' || migrationLive))
          ? 'error' : unlocatedResult.status;
      set({
        status: overallStatus(draStatus, unlocatedStatus),
        draStatus,
        unlocatedStatus,
        settledSeq: ++settledCounter,
        byDraId: draResult.status === 'ok' ? buildReleaseControlMap(draResult.data) : {},
        unlocated: unlocatedResult.status === 'ok' ? unlocatedResult.data.unlocated_samples : [],
      });
    })().finally(() => {
      if (inFlight === promise) inFlight = null;
    });
    inFlight = promise;
    return promise;
  }

  return {
    ...INITIAL,
    // Direct setter (kept for tests/seeding): marks the DRA RPC as loaded.
    setReleaseControl: (byDraId) => set({ byDraId, draStatus: 'ok', status: 'ready' }),
    ensureLoaded: (client, userId) => {
      if (!userId) {
        get().reset();
        return Promise.resolve();
      }
      if (get().loadedForUserId !== userId) {
        // Different user (including while a previous user's request is in flight): drop everything
        // except the page's latest samples snapshot version (needed for the S8 marker check; it
        // carries no row data and is replaced by the next samples payload).
        const keepSnapshot = get().latestSnapshot;
        get().reset();
        set({ latestSnapshot: keepSnapshot });
        return start(client, userId);
      }
      if (inFlight) return inFlight;
      if (get().status !== 'idle') return Promise.resolve();
      return start(client, userId);
    },
    refresh: (client, userId) => {
      if (!userId) {
        get().reset();
        return Promise.resolve();
      }
      if (get().loadedForUserId !== userId) {
        const keepSnapshot = get().latestSnapshot;
        get().reset();
        set({ latestSnapshot: keepSnapshot });
      }
      return start(client, userId);
    },
    noteSnapshot: (client, userId, version) => {
      // 'unavailable' is the page's fallback when the samples RPC failed: it is not a snapshot and
      // must never overwrite real evidence (it would erase the S8 marker and let a stale schema
      // cache read as a pre-S8 deployment; Leg 1a M9 P3-1).
      if (!userId || !version || version === SNAPSHOT_UNAVAILABLE) return;
      set({ latestSnapshot: version });
      const s = get();
      // Not loaded yet (or loaded for someone else): ensureLoaded starts a load that captures it.
      if (s.loadedForUserId !== userId || s.status === 'idle') return;
      if (s.loadSnapshot === version) return;
      void start(client, userId);
    },
    resetUnlessUser: (userId) => {
      const held = get().loadedForUserId;
      if (held !== null && held !== userId) get().reset();
    },
    reset: () => {
      generation += 1;
      inFlight = null;
      set({ ...INITIAL });
    },
  };
});
