'use client';

// Phase 1: Stats engine shell -- gathers measurement store + filter store
// state and renders MatrixMapSelectionStats.
//
// Phase 0 note: Phase 0 placed a placeholder paragraph inside this component.
// Phase 1 replaces those internals with the real stats UI.  The testid
// 'matrix-map-left-panel-stats-shell' is preserved for existing tests.
//
// Plain ASCII only (code point <= 127).

import { useMemo } from 'react';
import { useMatrixMapMeasurementStore } from '@/stores/matrix-map/measurementStore';
import { useMatrixMapFilterStore } from '@/stores/matrix-map/filterStore';
import { useMatrixMapSelectionStore } from '@/stores/matrix-map/selectionStore';
import { useMatrixMapReleaseControlStore } from '@/stores/matrix-map/releaseControlStore';
import { RELEASE_UNKNOWN_MESSAGE, s3DraIdSet, type RowsReleaseState } from '@/lib/matrix-map/s8-release';
import { carriesSourcePosition } from '@/lib/matrix-map/coverage';
import { MatrixMapSelectionStats } from './MatrixMapSelectionStats';

const NO_EXCLUSIONS: ReadonlySet<string> = new Set();
// An absent classification is treated as pending (fail closed: statistics withheld when rows exist).
const PENDING_ROWS_RELEASE: RowsReleaseState = { status: 'pending' };

export function MatrixMapStatsShell() {
  const rows = useMatrixMapMeasurementStore((s) => s.rows);
  // N1: a row that carries a source position is never a statistics input.
  const sourcePositionRows = useMemo(() => rows.some((row) => carriesSourcePosition(row)), [rows]);
  const isLoading = useMatrixMapMeasurementStore((s) => s.isLoading);
  const errorMessage = useMatrixMapMeasurementStore((s) => s.errorMessage);
  const selectedIdKey = useMatrixMapMeasurementStore((s) => s.selectedIdKey);
  const selectedSampleIds = useMatrixMapSelectionStore((s) => s.selectedSampleIds);
  const filterState = useMatrixMapFilterStore((s) => s.filterState);
  // S8: exclusions come ONLY from the release map read together with the rows (same DB snapshot).
  const rowsRelease = useMatrixMapMeasurementStore((s) => s.rowsRelease ?? PENDING_ROWS_RELEASE);
  const storeUnknown = useMatrixMapReleaseControlStore((s) => s.draStatus === 'error');
  const releaseUnknown = storeUnknown || (rows.length > 0 && rowsRelease.status === 'unknown');
  const releaseLoading = useMatrixMapReleaseControlStore(
    (s) => s.status === 'idle' || s.status === 'loading',
  );
  const releasePending = releaseLoading || (rows.length > 0 && rowsRelease.status === 'pending');
  // Scans the loaded rows (not the filtered ones): when filters hide every controlled row the line
  // still reads truthfully (displayed rows eligible, 0 excluded). Accepted as is (Leg 1a P3-1).
  const hasControlledRows = useMemo(
    () =>
      rowsRelease.status === 'ok' &&
      rows.some((row) => row.source_dra_id !== null && row.source_dra_id in rowsRelease.byDraId),
    [rows, rowsRelease],
  );
  const excludedDraIds = useMemo(
    () => (rowsRelease.status === 'ok' ? s3DraIdSet(rowsRelease.byDraId) : NO_EXCLUSIONS),
    [rowsRelease],
  );

  // The store is "ready" only when a fetch has completed for the CURRENT
  // selection. Comparing the measurement store's key against the live
  // selection key closes the one-paint window where a NEW selection renders
  // the PREVIOUS selection's rows before the right panel's fetch effect
  // flips isLoading (same staleness class the Phase 0 chip fix closed; this
  // mirrors the selectionMeasurementsReady idiom the old left panel used).
  const currentSelectionKey = selectedSampleIds.join('|');
  const ready =
    selectedIdKey !== '' && selectedIdKey === currentSelectionKey && !isLoading;

  return (
    <div
      data-testid="matrix-map-left-panel-stats-shell"
      className="space-y-1"
    >
      <p className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
        Statistics
      </p>
      {sourcePositionRows && (
        <div
          data-testid="matrix-map-stats-unavailable"
          role="alert"
          className="rounded-lg border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-950/30 p-3 text-xs text-amber-900 dark:text-amber-100 leading-relaxed"
        >
          Statistics unavailable
        </div>
      )}
      {!sourcePositionRows && releaseUnknown && selectedSampleIds.length > 0 && (
        <div
          data-testid="matrix-map-stats-release-unknown"
          role="alert"
          className="rounded-lg border border-red-300 dark:border-red-800 bg-red-50 dark:bg-red-950/30 p-3 text-xs text-red-900 dark:text-red-100 leading-relaxed"
        >
          {RELEASE_UNKNOWN_MESSAGE}
        </div>
      )}
      {sourcePositionRows ? null : releaseUnknown && selectedSampleIds.length > 0 ? (
        // Fail closed: without the release-control map, S3 rows cannot be excluded.
        null
      ) : releasePending && selectedSampleIds.length > 0 ? (
        // Never show statistics computed without release exclusions.
        <div
          data-testid="matrix-map-stats-release-pending"
          className="rounded-lg border border-slate-300 dark:border-slate-600 bg-slate-50 dark:bg-slate-900/30 p-3 text-xs text-slate-700 dark:text-slate-200 leading-relaxed"
        >
          Checking release-control state before computing statistics.
        </div>
      ) : (
        <MatrixMapSelectionStats
          rows={rows}
          filterState={filterState}
          isLoading={isLoading}
          errorMessage={errorMessage}
          ready={ready}
          excludedDraIds={excludedDraIds}
          discloseEligibility={hasControlledRows}
        />
      )}
    </div>
  );
}
