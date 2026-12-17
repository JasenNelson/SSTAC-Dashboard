'use client';

// N1 coverage: keeps the coverage store in step with the selection, the release state and the
// authenticated user. It never fetches while the release store is idle or loading (and drops any
// held answer then), never with an empty selection, and never without a known user. In the
// Measurements view the call is unfiltered page 1 (it only powers availability and the hint).
//
// Plain ASCII only (code point <= 127).

import { useEffect } from 'react';
import { createClient } from '@/lib/supabase/client';
import { useOptionalAuthUserId } from '@/contexts/AuthContext';
import {
  COVERAGE_PAGE_SIZE,
  coverageFilterSignature,
  coverageRequestKey,
  coverageScopeKey,
} from '@/lib/matrix-map/coverage';
import type { S8RpcClient } from '@/lib/matrix-map/s8-release';
import { useMatrixMapCoverageStore } from '@/stores/matrix-map/coverageStore';
import { useMatrixMapReleaseControlStore } from '@/stores/matrix-map/releaseControlStore';

export interface CoverageSyncResult {
  // Key / scope the view expects to hold for the current context (null when nothing can be shown).
  expectedKey: string | null;
  expectedScope: string | null;
}

export function useCoverageSync(sampleIds: string[], coverageActive: boolean): CoverageSyncResult {
  const stateOwnerId = useOptionalAuthUserId();
  const releaseStatus = useMatrixMapReleaseControlStore((s) => s.status);
  const settledSeq = useMatrixMapReleaseControlStore((s) => s.settledSeq);
  const kinds = useMatrixMapCoverageStore((s) => s.kinds);
  const columns = useMatrixMapCoverageStore((s) => s.columns);
  const page = useMatrixMapCoverageStore((s) => s.page);
  const retryNonce = useMatrixMapCoverageStore((s) => s.retryNonce);
  const selectionKey = sampleIds.join('|');
  const releaseReady = releaseStatus !== 'idle' && releaseStatus !== 'loading';

  useEffect(() => {
    const store = useMatrixMapCoverageStore.getState();
    if (!stateOwnerId || !releaseReady) {
      // Release state reloading (or no user): never keep rows from another release snapshot.
      store.invalidate();
      return;
    }
    let client: S8RpcClient;
    try {
      client = createClient() as unknown as S8RpcClient;
    } catch {
      console.debug('coverage unavailable (no client)');
      return;
    }
    store.sync({
      client,
      stateOwnerId,
      sampleIds: selectionKey ? selectionKey.split('|') : [],
      selectionKey,
      settledSeq,
      applyViewState: coverageActive,
    });
    // kinds / columns / page are read from the store inside sync; they are dependencies so a
    // filter or page change triggers it.
  }, [stateOwnerId, releaseReady, selectionKey, settledSeq, coverageActive, kinds, columns, page, retryNonce]);

  if (!stateOwnerId || !releaseReady || selectionKey === '') {
    return { expectedKey: null, expectedScope: null };
  }
  const filterSignature = coverageFilterSignature(coverageActive ? kinds : [], coverageActive ? columns : []);
  const scopeParts = { stateOwnerId, selectionKey, settledSeq, filterSignature };
  return {
    expectedKey: coverageRequestKey({
      ...scopeParts,
      offset: coverageActive ? page * COVERAGE_PAGE_SIZE : 0,
      limit: COVERAGE_PAGE_SIZE,
    }),
    expectedScope: coverageScopeKey(scopeParts),
  };
}
