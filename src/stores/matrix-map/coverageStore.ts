import { create } from 'zustand';
import {
  COVERAGE_MAX_SELECTED_IDS,
  COVERAGE_PAGE_SIZE,
  coverageFilterSignature,
  coverageRequestKey,
  coverageScopeKey,
  fetchCoverage,
  type CoveragePayload,
  type PositionKind,
} from '@/lib/matrix-map/coverage';
import type { S8RpcClient } from '@/lib/matrix-map/s8-release';

// N1 coverage view state: source positions (NOT measurements) with their own filters and paging.
// Nothing here is shared with the measurement store or the shared filter store.
//
// Freshness: every held answer is keyed by (stateOwnerId, selection key, release settledSeq,
// canonical filter signature, offset, limit); every request carries a monotonically increasing
// generation and is applied only if it is still the latest issued request AND its key is the
// latest requested key. clear() (user switch) and invalidate() (release reload, empty selection)
// drop the held answer and bump the generation so an in-flight response can never land.

// 'absent' = the RPC is not exposed (migration not applied): the Coverage switch is not rendered.
export type CoverageStatus = 'idle' | 'loading' | 'ok' | 'absent' | 'unavailable' | 'overcap';
// 'unknown' until a call settles; 'present' once any call got a non-"function missing" answer.
export type CoverageAvailability = 'unknown' | 'present' | 'absent';

export interface CoverageSyncContext {
  client: S8RpcClient;
  stateOwnerId: string | null;
  sampleIds: string[];
  selectionKey: string;
  settledSeq: number;
  // false -> measurements view: coverage is fetched unfiltered on page 1 (hint + availability only).
  applyViewState: boolean;
}

interface Baseline {
  scope: string;
  filteredTotal: number;
  counts: string;
}

interface CoverageState {
  availability: CoverageAvailability;
  status: CoverageStatus;
  // Key of the answer (or in-flight request) currently held; the view shows data only when this
  // equals the key it expects for the current context.
  key: string | null;
  // Scope (everything but the page) of the held answer; used by the Measurements hint.
  scope: string | null;
  payload: CoveragePayload | null;
  // View state (own state; never the shared measurement filter store).
  kinds: PositionKind[];
  columns: string[];
  page: number; // zero-based
  // Bumped by retry() so the sync hook re-issues a failed request.
  retryNonce: number;
  // Internals.
  baseline: Baseline | null;
  lastSettledSeq: number | null;
  lastSelectionKey: string | null;
  sync: (ctx: CoverageSyncContext) => void;
  setKinds: (kinds: PositionKind[]) => void;
  setColumns: (columns: string[]) => void;
  setPage: (page: number) => void;
  resetFilters: () => void;
  // 'unavailable' -> drop the held failure and bump retryNonce so the request is re-issued.
  retry: () => void;
  // Release reload / empty selection: drop held data, keep availability and view state.
  invalidate: () => void;
  // User switch: drop everything.
  clear: () => void;
}

const VIEW_INITIAL = {
  kinds: [] as PositionKind[],
  columns: [] as string[],
  page: 0,
};

const INITIAL = {
  availability: 'unknown' as CoverageAvailability,
  status: 'idle' as CoverageStatus,
  key: null as string | null,
  scope: null as string | null,
  payload: null as CoveragePayload | null,
  retryNonce: 0,
  baseline: null as Baseline | null,
  lastSettledSeq: null as number | null,
  lastSelectionKey: null as string | null,
  ...VIEW_INITIAL,
};

let generation = 0;
let requestedKey: string | null = null;

function countsText(payload: CoveragePayload): string {
  return JSON.stringify(payload.counts_by_kind);
}

export const useMatrixMapCoverageStore = create<CoverageState>()((set, get) => {
  function drop() {
    generation += 1;
    requestedKey = null;
    set({ status: 'idle', key: null, scope: null, payload: null, baseline: null });
  }

  return {
    ...INITIAL,

    sync: (ctx) => {
      if (!ctx.stateOwnerId || ctx.sampleIds.length === 0) {
        // Never call with an empty selection; the previous selection's view state does not carry over.
        get().invalidate();
        set({ ...VIEW_INITIAL, lastSelectionKey: null, lastSettledSeq: null });
        return;
      }
      const state = get();
      // Selection change or release settle restarts paging at page 1.
      let page = state.page;
      const selectionChanged = state.lastSelectionKey !== null && state.lastSelectionKey !== ctx.selectionKey;
      const seqChanged = state.lastSettledSeq !== null && state.lastSettledSeq !== ctx.settledSeq;
      if ((selectionChanged || seqChanged) && page !== 0) {
        page = 0;
        set({ page: 0 });
      }
      if (selectionChanged) {
        // Filters name analyte columns of the previous selection; they do not carry over.
        set({ kinds: [], columns: [] });
      }
      set({ lastSelectionKey: ctx.selectionKey, lastSettledSeq: ctx.settledSeq });

      // The deployment answered "function missing": do not re-ask until a user switch. Checked
      // BEFORE the over-cap pre-check so an absent deployment never reaches the over-cap state.
      if (state.availability === 'absent') return;
      if (ctx.sampleIds.length > COVERAGE_MAX_SELECTED_IDS) {
        generation += 1;
        requestedKey = null;
        set({ status: 'overcap', key: null, scope: null, payload: null, baseline: null });
        return;
      }

      const kinds = ctx.applyViewState ? get().kinds : [];
      const columns = ctx.applyViewState ? get().columns : [];
      if (!ctx.applyViewState) page = 0;
      const filterSignature = coverageFilterSignature(kinds, columns);
      const scopeParts = {
        stateOwnerId: ctx.stateOwnerId,
        selectionKey: ctx.selectionKey,
        settledSeq: ctx.settledSeq,
        filterSignature,
      };
      const key = coverageRequestKey({ ...scopeParts, offset: page * COVERAGE_PAGE_SIZE, limit: COVERAGE_PAGE_SIZE });
      const scope = coverageScopeKey(scopeParts);
      // Same key already held or in flight (loading / ok / unavailable): nothing to do.
      if (get().key === key && get().status !== 'idle') return;

      const myGeneration = ++generation;
      requestedKey = key;
      set({ status: 'loading', key, scope, payload: null });

      void fetchCoverage(ctx.client, {
        sampleIds: ctx.sampleIds,
        kinds,
        columns,
        limit: COVERAGE_PAGE_SIZE,
        offset: page * COVERAGE_PAGE_SIZE,
      }).then((result) => {
        // Stale: a newer request was issued, or a clear/invalidate ran, or the key moved on.
        if (myGeneration !== generation || requestedKey !== key) return;
        if (result.status === 'absent') {
          set({ availability: 'absent', status: 'absent', payload: null });
          return;
        }
        if (result.status === 'unavailable') {
          set({ availability: 'present', status: 'unavailable', payload: null });
          return;
        }
        const payload = result.payload;
        // The requested offset is past the end of the filtered records (totals shrank, or a filter
        // narrowed them): never show "Page N of M" over an empty table; restart at page 1.
        if (page !== 0 && page * COVERAGE_PAGE_SIZE >= payload.filtered_total) {
          set({
            availability: 'present',
            baseline: {
              scope,
              filteredTotal: payload.filtered_total,
              counts: countsText(payload),
            },
            page: 0,
            status: 'idle',
            key: null,
            payload: null,
          });
          const rerunPast = get();
          if (rerunPast.lastSelectionKey === ctx.selectionKey) rerunPast.sync(ctx);
          return;
        }
        const prior = get().baseline;
        const next: Baseline = {
          scope,
          filteredTotal: payload.filtered_total,
          counts: countsText(payload),
        };
        // Same scope, but the totals moved under us: the held page numbers no longer mean what the
        // user saw. Restart from page 1 (and refetch) instead of showing a shifted page.
        if (
          prior && prior.scope === scope && page !== 0
          && (prior.filteredTotal !== next.filteredTotal || prior.counts !== next.counts)
        ) {
          set({ availability: 'present', baseline: next, page: 0, status: 'idle', key: null, payload: null });
          const rerun = get();
          if (rerun.lastSelectionKey === ctx.selectionKey) rerun.sync(ctx);
          return;
        }
        set({ availability: 'present', status: 'ok', payload, baseline: next });
      });
    },

    setKinds: (kinds) => set({ kinds, page: 0 }),
    setColumns: (columns) => set({ columns, page: 0 }),
    setPage: (page) => set({ page: Math.max(0, page) }),
    resetFilters: () => set({ kinds: [], columns: [], page: 0 }),

    retry: () => {
      if (get().status !== 'unavailable') return;
      drop();
      set({ retryNonce: get().retryNonce + 1 });
    },

    invalidate: () => {
      drop();
    },

    clear: () => {
      drop();
      set({ ...INITIAL });
    },
  };
});
