'use client';

// PR-MAP-10: Left "Selection Stats" panel for the matrix_map Interactive Map.
// Subscribes to the matrix-map identify store so identify-tool / identify-area
// results from src/app/(dashboard)/matrix-map/MatrixMap.tsx (Path-B fork)
// render in the side panel in addition to the Leaflet popup at click coords.
// IdentifiedFeaturesList is reused from src/components/bn-rrm/map/ since
// the presentational contract is the same across the two map surfaces.
//
// Phase 0 redesign (panel-redesign-2026-06-05):
//   - Substance card REMOVED (substance filter moves to right panel).
//   - Medium radio card REMOVED (medium filter moves to right panel as chips).
//   - substanceKey prop DROPPED (no longer needed after above removals).
//     NOTE: Phase 1 will re-add measurementStore reads for the stats engine;
//     the removal here is correct for a clean Phase 0 seam.
//   - MatrixMapStatsShell placeholder added (Phase 1 replaces its internals).
//   - Root div changed from w-80 to w-full h-full to fill variable-width wrapper.
// Plain ASCII only (code point <= 127).

import { useEffect, useMemo, useState } from 'react';
import { useMatrixMapIdentifyStore } from '@/stores/matrix-map/identifyStore';
import { useMatrixMapSelectionStore } from '@/stores/matrix-map/selectionStore';
import { IdentifiedFeaturesList } from '@/components/bn-rrm/map/IdentifiedFeaturesList';
import { checkCurrentUserAdminStatus } from '@/lib/admin-utils';
import type {
  Classification,
  MatrixMapData,
  MatrixSample,
  UnlocatedSample,
} from '@/app/(dashboard)/matrix-map/types';
import { MatrixMapStatsShell } from './MatrixMapStatsShell';
import { useMatrixMapReleaseControlStore } from '@/stores/matrix-map/releaseControlStore';
import { useMatrixMapMeasurementStore } from '@/stores/matrix-map/measurementStore';
import {
  MAX_EXPORT_SELECTED_SAMPLE_IDS,
  UNLOCATED_ERROR_MESSAGE,
  type RowsReleaseState,
} from '@/lib/matrix-map/s8-release';

interface MatrixMapLeftPanelProps {
  initialMapData: MatrixMapData;
  /**
   * bbox-lane Stage 2 (codex P1): the cumulative union of every sample the map
   * has loaded across viewport refetches. Selection resolution MUST use this --
   * not initialMapData.visible_samples -- or a marker selected from a viewport
   * fetch (beyond the capped province-wide initial set) would resolve to "no
   * selection". Falls back to the initial set when not provided (standalone use).
   */
  selectableSamples?: MatrixSample[];
  /**
   * S8 admin staging: samples with no verified location. Never plotted on the map; listed
   * in a separate "No location" group and selectable through the same id-based selection
   * store, so measurements / table / filters / stats / CSV work unchanged.
   */
  unlocatedSamples?: UnlocatedSample[];
}

export function MatrixMapLeftPanel({
  initialMapData,
  selectableSamples,
  unlocatedSamples,
}: MatrixMapLeftPanelProps) {
  const identifiedFeatures = useMatrixMapIdentifyStore((s) => s.identifiedFeatures);
  const primaryFeatureIndex = useMatrixMapIdentifyStore((s) => s.primaryFeatureIndex);
  const setPrimaryFeatureIndex = useMatrixMapIdentifyStore((s) => s.setPrimaryFeatureIndex);
  const clearIdentifiedFeatures = useMatrixMapIdentifyStore((s) => s.clearIdentifiedFeatures);
  const selectedSampleIds = useMatrixMapSelectionStore((s) => s.selectedSampleIds);
  const [isAdmin, setIsAdmin] = useState(false);
  const [isExporting, setIsExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);

  const hasIdentified = identifiedFeatures.length > 0;
  const resolvableSamples = selectableSamples ?? initialMapData.visible_samples;
  const unlocatedList = unlocatedSamples ?? [];
  const selectedSamples: Array<{ id: string; classification: Classification }> = [
    ...resolvableSamples,
    ...unlocatedList,
  ].filter((sample) => selectedSampleIds.includes(sample.id));
  const unlocatedLoadFailed = useMatrixMapReleaseControlStore((s) => s.unlocatedStatus === 'error');
  const addMultipleSamples = useMatrixMapSelectionStore((s) => s.addMultipleSamples);
  const toggleSampleSelection = useMatrixMapSelectionStore((s) => s.toggleSampleSelection);
  const composition = countSelectionComposition(selectedSamples);
  const measurementRows = useMatrixMapMeasurementStore((s) => s.rows);
  const rowsRelease = useMatrixMapMeasurementStore((s) => s.rowsRelease);
  const measurementKey = useMatrixMapMeasurementStore((s) => s.selectedIdKey);
  const measurementLoading = useMatrixMapMeasurementStore((s) => s.isLoading);
  const releaseStoreStatus = useMatrixMapReleaseControlStore((s) => s.status);
  const releaseDraError = useMatrixMapReleaseControlStore((s) => s.draStatus === 'error');
  const currentSelectionKey = selectedSampleIds.join('|');
  const unclassifiedText = useMemo(() => {
    const rowsCurrent = !measurementLoading && measurementKey === currentSelectionKey;
    const rowsControlled =
      rowsCurrent && unclassifiedNoteText(measurementRows, rowsRelease) === UNCLASSIFIED_ELIGIBILITY_TEXT;
    // Store says the S8 RPCs are missing: Statistics are not withheld by the store, so release-
    // controlled rows read with the current selection (their own snapshot) get the eligibility
    // wording; otherwise only the classification filter removes rows.
    if (releaseStoreStatus === 'missing') {
      return rowsControlled ? UNCLASSIFIED_ELIGIBILITY_TEXT : UNCLASSIFIED_INCLUDED_TEXT;
    }
    // Same conditions under which Statistics are pending or withheld (MatrixMapStatsShell): checked
    // BEFORE the eligibility wording, so the note never points at counts that are not shown.
    if (!rowsCurrent || releaseStoreStatus === 'idle' || releaseStoreStatus === 'loading' || releaseDraError) {
      return UNCLASSIFIED_PENDING_TEXT;
    }
    return unclassifiedNoteText(measurementRows, rowsRelease);
  }, [currentSelectionKey, measurementKey, measurementLoading, measurementRows, releaseDraError, releaseStoreStatus, rowsRelease]);
  const unknownCount = composition.unknown;
  const hasSelection = selectedSamples.length > 0;
  // Select-all stays within the export route's selection limit (luna M8 P2-3). Ids already selected
  // count once (de-duplicated union).
  const allUnlocatedSelected = unlocatedList.every((sample) => selectedSampleIds.includes(sample.id));
  const selectAllUnlocatedFits =
    new Set([...selectedSampleIds, ...unlocatedList.map((sample) => sample.id)]).size <=
    MAX_EXPORT_SELECTED_SAMPLE_IDS;

  useEffect(() => {
    let cancelled = false;
    checkCurrentUserAdminStatus().then((value) => {
      if (!cancelled) setIsAdmin(value);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <div className="w-full h-full flex flex-col">
      <div className="p-4 border-b border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-900/50">
        <p className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
          Map Selection
        </p>
        <h3 className="mt-0.5 text-sm font-bold text-slate-900 dark:text-slate-100">
          Selection &amp; Stats
        </h3>
      </div>
      <div className="flex-1 overflow-y-auto p-4 space-y-3">
        {hasSelection ? (
          <div
            data-testid="matrix-map-left-panel-selection-stats"
            className="space-y-3"
          >
            <div className="rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900/30 p-4">
              <p className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400 mb-2">
                Selection
              </p>
              <p className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                {formatSelectionSummary(selectedSamples.length, composition)}
              </p>
            </div>

            {unknownCount > 0 && (
              <div className="rounded-lg border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-950/30 p-4">
                <p
                  data-testid="matrix-map-left-panel-unclassified-note"
                  className="text-xs text-amber-900 dark:text-amber-100 leading-relaxed"
                >
                  {unknownCount} selected {unknownCount === 1 ? 'station has' : 'stations have'} unclassified status.
                  {' '}
                  {unclassifiedText}
                </p>
              </div>
            )}

            <MatrixMapStatsShell />

            {isAdmin && (
              <div className="space-y-2">
                <button
                  type="button"
                  onClick={() => void exportSelectionCsv({
                    selectedSampleIds,
                    setIsExporting,
                    setExportError,
                  })}
                  disabled={isExporting}
                  className="w-full rounded-md bg-slate-900 dark:bg-slate-100 px-3 py-2 text-xs font-semibold text-white dark:text-slate-900 hover:bg-slate-700 dark:hover:bg-white disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {isExporting ? 'Exporting...' : 'Export selection as CSV'}
                </button>
                {exportError && (
                  <p className="text-xs text-red-600 dark:text-red-400">
                    {exportError}
                  </p>
                )}
              </div>
            )}
          </div>
        ) : hasIdentified ? (
          <IdentifiedFeaturesList
            features={identifiedFeatures}
            primaryIndex={primaryFeatureIndex}
            onPromote={setPrimaryFeatureIndex}
            onClear={clearIdentifiedFeatures}
          />
        ) : (
          <div
            data-testid="matrix-map-left-panel-empty-state"
            className="rounded-lg border border-dashed border-slate-300 dark:border-slate-600 bg-slate-50 dark:bg-slate-900/30 p-4"
          >
            <p className="text-xs font-semibold uppercase tracking-wider text-slate-400 dark:text-slate-500 mb-2">
              No sample selected
            </p>
            <p className="text-xs text-slate-600 dark:text-slate-300 leading-relaxed">
              Select a sample on the map to review composition, media, and
              selection export controls. Use identify mode to inspect WMS
              features without adding samples to the selection.
            </p>
          </div>
        )}
        {unlocatedLoadFailed && (
          <div
            data-testid="matrix-map-left-panel-no-location-error"
            role="alert"
            className="rounded-lg border border-red-300 dark:border-red-800 bg-red-50 dark:bg-red-950/30 p-4 text-xs text-red-900 dark:text-red-100"
          >
            <p className="font-semibold uppercase tracking-wider mb-1">No location</p>
            <p>{UNLOCATED_ERROR_MESSAGE}</p>
          </div>
        )}
        {unlocatedList.length > 0 && (
          <div
            data-testid="matrix-map-left-panel-no-location-group"
            className="rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900/30 p-4"
          >
            <p className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400 mb-1">
              No location ({unlocatedList.length})
            </p>
            <p className="text-xs text-slate-600 dark:text-slate-300 leading-relaxed mb-2">
              No verified location. Not shown on the map.
            </p>
            {selectAllUnlocatedFits ? (
              <button
                type="button"
                onClick={() => addMultipleSamples(unlocatedList.map((sample) => sample.id))}
                className="mb-2 rounded-md border border-slate-300 dark:border-slate-600 px-2 py-1 text-xs font-semibold text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
              >
                Select all without location
              </button>
            ) : allUnlocatedSelected ? null : (
              <p
                data-testid="matrix-map-no-location-select-all-limit"
                className="mb-2 text-xs text-slate-600 dark:text-slate-300"
              >
                Select all is unavailable: the selection would exceed the CSV export limit of {MAX_EXPORT_SELECTED_SAMPLE_IDS} samples. Select samples individually.
              </p>
            )}
            <ul className="max-h-48 space-y-1 overflow-y-auto">
              {unlocatedList.map((sample) => {
                const checked = selectedSampleIds.includes(sample.id);
                return (
                  <li key={sample.id}>
                    <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-800 dark:text-slate-100">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleSampleSelection(sample.id)}
                      />
                      <span>{sample.display_name}</span>
                    </label>
                  </li>
                );
              })}
            </ul>
          </div>
        )}
      </div>
    </div>
  );
}

// Classification (reference / impacted / unknown) describes the samples; it does not decide
// statistical eligibility. Which sentence applies depends on the release state read with the rows:
// - release-controlled rows present: eligibility follows release state; the Statistics block
//   discloses displayed / eligible / excluded counts (S3 notice or eligibility line);
// - release state known and no controlled rows (including deployments without release control):
//   the classification filter is the only way rows leave the statistics (the prior accurate text);
// - release state not known yet (pending / unknown): neither claim is made.
export const UNCLASSIFIED_INCLUDED_TEXT =
  'Unclassified stations are included in the statistics unless you exclude them with the classification filter in the measurement workbench.';
export const UNCLASSIFIED_PENDING_TEXT =
  'Classification does not decide statistical eligibility. Statistics follow the active filters and each source\'s release state once it has loaded.';
export const UNCLASSIFIED_ELIGIBILITY_TEXT =
  'Classification does not decide statistical eligibility. Eligible and excluded rows follow the active filters and each source\'s release state, and are shown under Statistics below. A classification filter cannot override a release exclusion.';

export function unclassifiedNoteText(
  rows: ReadonlyArray<{ source_dra_id: string | null }>,
  rowsRelease: RowsReleaseState | null | undefined,
): string {
  const release = rowsRelease ?? { status: 'pending' as const };
  if (release.status === 'pending' || release.status === 'unknown') return UNCLASSIFIED_PENDING_TEXT;
  if (
    release.status === 'ok' &&
    rows.some((row) => row.source_dra_id !== null && row.source_dra_id in release.byDraId)
  ) {
    return UNCLASSIFIED_ELIGIBILITY_TEXT;
  }
  return UNCLASSIFIED_INCLUDED_TEXT;
}

function countSelectionComposition(samples: Array<{ classification: Classification }>) {
  return samples.reduce(
    (acc, sample) => {
      acc[sample.classification] += 1;
      return acc;
    },
    { reference: 0, impacted: 0, unknown: 0 },
  );
}

function formatSelectionSummary(
  selectedCount: number,
  composition: ReturnType<typeof countSelectionComposition>,
) {
  return `${selectedCount} selected (${composition.reference} reference, ${composition.impacted} impacted, ${composition.unknown} unknown)`;
}

async function exportSelectionCsv({
  selectedSampleIds,
  setIsExporting,
  setExportError,
}: {
  selectedSampleIds: string[];
  setIsExporting: (value: boolean) => void;
  setExportError: (value: string | null) => void;
}) {
  if (typeof window === 'undefined' || selectedSampleIds.length === 0) return;
  setIsExporting(true);
  setExportError(null);
  try {
    const response = await fetch('/api/matrix-map/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        export_type: 'selection',
        selected_sample_ids: selectedSampleIds,
      }),
    });
    if (!response.ok) {
      throw new Error('Selection export failed.');
    }
    await downloadCsvResponse(response);
  } catch (err) {
    setExportError(err instanceof Error ? err.message : 'Selection export failed.');
  } finally {
    setIsExporting(false);
  }
}

async function downloadCsvResponse(response: Response) {
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  const disposition = response.headers.get('content-disposition') ?? '';
  const filenameMatch = /filename="([^"]+)"/.exec(disposition);
  anchor.href = url;
  anchor.download = filenameMatch?.[1] ?? 'matrix-map-selection.csv';
  anchor.click();
  URL.revokeObjectURL(url);
}
