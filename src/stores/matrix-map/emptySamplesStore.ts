/**
 * Matrix-map "stations without data" toggle (existing-data audit group 4a, 2026-12-19).
 *
 * By default the samples RPC omits stations that have neither a measurement nor a source
 * position. Admins and matrix_admins may switch them back on; the map reads this flag to refetch
 * and to show the switch. The RPC itself ignores the flag for members, so this store is a
 * preference, never an access control.
 *
 * Deliberately separate from the filter store: "Clear all filters" must not change which
 * stations the map loads.
 *
 * Plain ASCII only.
 */
import { create } from 'zustand';

interface EmptySamplesState {
  includeEmptySamples: boolean;
  setIncludeEmptySamples: (value: boolean) => void;
}

export const useMatrixMapEmptySamplesStore = create<EmptySamplesState>()((set) => ({
  includeEmptySamples: false,
  setIncludeEmptySamples: (value) => set({ includeEmptySamples: value }),
}));
