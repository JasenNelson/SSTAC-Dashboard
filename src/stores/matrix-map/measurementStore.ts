import { create } from 'zustand';
import type { RowsReleaseState } from '@/lib/matrix-map/s8-release';
import { useMatrixMapReleaseControlStore } from './releaseControlStore';
import type {
  Classification,
  CoordinateQualityTier,
} from '@/app/(dashboard)/matrix-map/types';

export interface MatrixMapMeasurementRow {
  sample_id: string;
  sample_display_name: string;
  sample_station_id: string;
  sample_event_id: string | null;
  // event_date is null for "undated" rows (event_date IS NULL in the DB, date_precision='undated').
  // Consumers MUST null-guard before any date comparison (see filter-measurements.ts).
  event_date: string | null;
  date_precision: 'exact' | 'undated' | string;
  measurement_id: string | null;
  medium: string;
  substance_id: string | null;
  substance_key: string | null;
  substance_display_name: string;
  value: number | string | null;
  unit: string | null;
  detection_limit: number | string | null;
  qualifier: string | null;
  censored: boolean | null;
  // null for samples with no verified location (S8 'No location'); shown as "No location".
  coordinate_quality_tier: CoordinateQualityTier | null;
  classification: Classification;
  source_dra_id: string | null;
  source_dra_title: string | null;
  source_dra_citation: string | null;
}

interface MatrixMapMeasurementState {
  selectedIdKey: string;
  rows: MatrixMapMeasurementRow[];
  isLoading: boolean;
  errorMessage: string | null;
  // S8: release classification read together with these rows (see RowsReleaseState).
  rowsRelease: RowsReleaseState;
  setLoading: (selectedIdKey: string) => void;
  // rowsRelease defaults to a classification derived from the release-control store's current state.
  setRows: (selectedIdKey: string, rows: MatrixMapMeasurementRow[], rowsRelease?: RowsReleaseState) => void;
  setError: (selectedIdKey: string, errorMessage: string) => void;
  clear: () => void;
}

function releaseStateFromStore(): RowsReleaseState {
  const s = useMatrixMapReleaseControlStore.getState();
  if (s.draStatus === 'ok') return { status: 'ok', byDraId: s.byDraId };
  if (s.status === 'missing') return { status: 'baseline' };
  if (s.status === 'error') return { status: 'unknown' };
  return { status: 'pending' };
}

export const useMatrixMapMeasurementStore = create<MatrixMapMeasurementState>()((set) => ({
  selectedIdKey: '',
  rows: [],
  isLoading: false,
  errorMessage: null,
  rowsRelease: { status: 'pending' },
  setLoading: (selectedIdKey) => {
    // A (re)fetch invalidates the previous release classification: rows still on screen while it
    // runs are shown as pending, never with a release map that may be stale (luna M8 P2-1).
    set({ selectedIdKey, rows: [], isLoading: true, errorMessage: null, rowsRelease: { status: 'pending' } });
  },
  setRows: (selectedIdKey, rows, rowsRelease) => {
    set({
      selectedIdKey,
      rows,
      isLoading: false,
      errorMessage: null,
      rowsRelease: rowsRelease ?? releaseStateFromStore(),
    });
  },
  setError: (selectedIdKey, errorMessage) => {
    set({ selectedIdKey, rows: [], isLoading: false, errorMessage, rowsRelease: { status: 'pending' } });
  },
  // clear() also runs on a user switch: never keep the previous rows' release map in memory.
  clear: () => {
    set({ selectedIdKey: '', rows: [], isLoading: false, errorMessage: null, rowsRelease: { status: 'pending' } });
  },
}));
