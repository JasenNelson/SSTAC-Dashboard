'use client';

// S8 admin staging: asks the release-control store to load the two additive RPCs once when the
// Interactive Map tab is first shown. Loading is single-flight and store-owned (it survives
// StrictMode double-mounts and unmount-before-settle); this hook only triggers it and reads the
// unlocated samples from the store. Either RPC being absent degrades silently to "none".
//
// Plain ASCII only (code point <= 127).

import { useEffect } from 'react';
import { createClient } from '@/lib/supabase/client';
import type { UnlocatedSample } from '@/app/(dashboard)/matrix-map/types';
import type { S8RpcClient } from '@/lib/matrix-map/s8-release';
import { useOptionalAuthUserId } from '@/contexts/AuthContext';
import { useMatrixMapReleaseControlStore } from '@/stores/matrix-map/releaseControlStore';

const EMPTY: UnlocatedSample[] = [];

// snapshotVersion: the newest samples-RPC data_snapshot_version the page has seen (server payload or
// viewport refetch). When it moves after a load, the release state is reloaded (fail closed meanwhile).
export function useS8ReleaseData(enabled: boolean, snapshotVersion: string | null = null): UnlocatedSample[] {
  const userId = useOptionalAuthUserId();
  // Only ever expose data that was loaded for the CURRENT authenticated user.
  const unlocated = useMatrixMapReleaseControlStore((s) =>
    userId !== null && s.loadedForUserId === userId ? s.unlocated : EMPTY,
  );

  useEffect(() => {
    if (!enabled) return;
    if (userId === null) {
      useMatrixMapReleaseControlStore.getState().reset();
      return;
    }
    let client: S8RpcClient;
    try {
      client = createClient() as unknown as S8RpcClient;
    } catch {
      console.debug('S8 release data unavailable (no client)');
      return;
    }
    const store = useMatrixMapReleaseControlStore.getState();
    store.noteSnapshot(client, userId, snapshotVersion);
    void store.ensureLoaded(client, userId);
  }, [enabled, userId, snapshotVersion]);

  return unlocated;
}
