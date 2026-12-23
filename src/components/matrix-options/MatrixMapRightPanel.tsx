'use client';

import { Fragment, useEffect, useMemo, useState } from 'react';
import { Maximize2, Minimize2, Search, X, ChevronDown, ChevronUp } from 'lucide-react';
import { createClient } from '@/lib/supabase/client';
import { checkCurrentUserAdminStatus } from '@/lib/admin-utils';
import { cn } from '@/utils/cn';
import { useMatrixMapSelectionStore } from '@/stores/matrix-map/selectionStore';
import {
  useMatrixMapMeasurementStore,
  type MatrixMapMeasurementRow,
} from '@/stores/matrix-map/measurementStore';
import {
  MATRIX_MAP_CLASSIFICATION_FILTERS,
  MATRIX_MAP_MEDIA,
  MATRIX_MAP_QA_FILTERS,
  getHiddenSelectedSampleIds,
  hasActiveMatrixMapFilters,
  isMatrixMapMedium,
  useMatrixMapFilterStore,
  type MatrixMapFilterState,
  type MatrixMapMedium,
} from '@/stores/matrix-map/filterStore';
import type {
  Classification,
  CoordinateQualityTier,
  MatrixMapData,
  ReleaseControlledDra,
} from '@/app/(dashboard)/matrix-map/types';
import { filterMeasurementRows as filterMeasurementRowsLib } from '@/lib/matrix-map/filter-measurements';
import { COORD_TIER_CAPTION, COORD_TIER_LABEL } from '@/lib/matrix-map/coordinate-provenance';
import {
  buildReleaseControlMap,
  isRpcMissingError,
  parseReleaseControlledDras,
  type RowsReleaseState,
} from '@/lib/matrix-map/s8-release';
import { useMatrixMapReleaseControlStore } from '@/stores/matrix-map/releaseControlStore';
import { useMatrixMapCoverageStore } from '@/stores/matrix-map/coverageStore';
import { MatrixMapCoverageView } from './MatrixMapCoverageView';
import { useCoverageSync } from './useCoverageSync';
import {
  MatrixMapSourceSummary,
  SourceOrdinalBadge,
  buildSourceIndex,
  RowCaveatDetail,
  hasCaveat,
  rowCaveatDetailId,
  rowReleaseCue,
  sourceKeyOf,
  sourceLabel,
  type SourceIndex,
} from './MatrixMapSourceSummary';

const PAGE_SIZE = 100;
const EMPTY_RELEASE_MAP: Record<string, ReleaseControlledDra> = {};
const PENDING_ROWS_RELEASE: RowsReleaseState = { status: 'pending' };

type MatrixMapRpcClient = { schema: (name: string) => { rpc: (fn: string, args?: Record<string, unknown>) => PromiseLike<{ data: unknown; error: unknown }> } };

/**
 * S8: reads measurement rows together with their release classification.
 * - Release store not settled yet (idle/loading): the existing RPC; rows are 'pending' (statistics
 *   withheld, table says "Checking release state"); they are refetched when the store settles.
 * - Otherwise: fetch_measurements_with_release_state returns the rows AND the caller-visible release
 *   map from ONE database snapshot, so a concurrent publication, unpublication, soft delete or
 *   restore can never mislabel them. It is tried even when the store says the S8 RPCs are absent
 *   ('missing'), so a partially exposed schema can never pass controlled rows off as baseline
 *   (luna M8 P2-2). If it is missing too and the store says 'missing', the deployment is pre-S8 and
 *   the rows are 'baseline'; if it is missing while release control exists (a half-applied
 *   deployment) the existing RPC is used and the rows are 'unknown' (fail closed).
 */
async function fetchRowsWithRelease(
  client: MatrixMapRpcClient,
  sampleIds: string[],
): Promise<{ data: unknown; error: unknown; rowsRelease: RowsReleaseState }> {
  const legacy = async (rowsRelease: RowsReleaseState) => {
    const { data, error } = await client
      .schema('matrix_map')
      .rpc('fetch_measurements_for_samples', { p_sample_ids: sampleIds });
    return { data, error, rowsRelease };
  };
  const storeStatus = useMatrixMapReleaseControlStore.getState().status;
  if (storeStatus === 'idle' || storeStatus === 'loading') return legacy({ status: 'pending' });
  const { data, error } = await client
    .schema('matrix_map')
    .rpc('fetch_measurements_with_release_state', { p_sample_ids: sampleIds });
  if (error) {
    if (isRpcMissingError(error as Parameters<typeof isRpcMissingError>[0])) {
      return legacy({ status: storeStatus === 'missing' ? 'baseline' : 'unknown' });
    }
    return { data: null, error, rowsRelease: { status: 'unknown' } };
  }
  const payload = data !== null && typeof data === 'object' && !Array.isArray(data)
    ? (data as { rows?: unknown; release_controlled_dras?: unknown })
    : null;
  const dras = payload ? parseReleaseControlledDras(payload.release_controlled_dras) : null;
  if (!payload || !Array.isArray(payload.rows) || dras === null) {
    return { data: null, error: new Error('unreadable measurements payload'), rowsRelease: { status: 'unknown' } };
  }
  return { data: payload.rows, error: null, rowsRelease: { status: 'ok', byDraId: buildReleaseControlMap(dras) } };
}
// Review-width order: sample, date, substance, result, unit, qualifier and detect status first.
// Medium is a column only when it varies across the filtered rows; when it is uniform it is stated
// once in the source summary instead (never inferred, never hidden when it differs).
const TABLE_HEADERS_BEFORE_MEDIUM = [
  'Sample',
  'Date',
  'Substance',
  'Value',
  'Unit',
  'DL Flag',
  'Censoring',
] as const;
const TABLE_HEADERS_AFTER_MEDIUM = ['Coord Quality', 'Source DRA', 'Release notes'] as const;

function tableHeaders(showMedium: boolean): string[] {
  return [...TABLE_HEADERS_BEFORE_MEDIUM, ...(showMedium ? ['Medium'] : []), ...TABLE_HEADERS_AFTER_MEDIUM];
}

/**
 * Release state for the rows on screen: the map read WITH the rows, and 'pending' while the
 * release store reloads (a newer snapshot may change what these rows show; luna M8 P2-1).
 */
function useDisplayedRowsRelease(): RowsReleaseState {
  const storedRowsRelease = useMatrixMapMeasurementStore((s) => s.rowsRelease ?? PENDING_ROWS_RELEASE);
  const releaseReloading = useMatrixMapReleaseControlStore((s) => s.status === 'loading');
  return releaseReloading ? PENDING_ROWS_RELEASE : storedRowsRelease;
}

/** The single medium shared by every row, or null when rows differ (or there are none). */
export function uniformMedium(rows: readonly { medium: string }[]): string | null {
  if (rows.length === 0) return null;
  const first = rows[0].medium;
  return rows.every((row) => row.medium === first) ? first : null;
}

interface MatrixMapRightPanelProps {
  initialMapData: MatrixMapData;
  substanceKey: string;
  isFocused: boolean;
  onToggleFocus: () => void;
}

type MeasurementRow = MatrixMapMeasurementRow;

interface SubstanceOption {
  id: string;
  key: string | null;
  label: string;
}

export function MatrixMapRightPanel({
  initialMapData: _initialMapData,
  substanceKey,
  isFocused,
  onToggleFocus,
}: MatrixMapRightPanelProps) {
  const selectedSampleIds = useMatrixMapSelectionStore((s) => s.selectedSampleIds);
  const requestPanToSample = useMatrixMapSelectionStore((s) => s.requestPanToSample);
  const removeMultipleSamples = useMatrixMapSelectionStore((s) => s.removeMultipleSamples);
  const setMeasurementLoading = useMatrixMapMeasurementStore((s) => s.setLoading);
  const setMeasurementRows = useMatrixMapMeasurementStore((s) => s.setRows);
  const setMeasurementError = useMatrixMapMeasurementStore((s) => s.setError);
  const clearMeasurements = useMatrixMapMeasurementStore((s) => s.clear);
  const filterState = useMatrixMapFilterStore((s) => s.filterState);
  const setFilterState = useMatrixMapFilterStore((s) => s.setFilterState);
  const resetFilters = useMatrixMapFilterStore((s) => s.resetFilters);
  const setMatchingSampleIds = useMatrixMapFilterStore((s) => s.setMatchingSampleIds);
  const matchingSampleIds = useMatrixMapFilterStore((s) => s.matchingSampleIds);
  const matchingSampleIdsReady = useMatrixMapFilterStore((s) => s.matchingSampleIdsReady);
  const showSelectedDespiteFilters = useMatrixMapFilterStore((s) => s.showSelectedDespiteFilters);
  const setShowSelectedDespiteFilters = useMatrixMapFilterStore((s) => s.setShowSelectedDespiteFilters);
  const [rows, setRows] = useState<MeasurementRow[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [isAdmin, setIsAdmin] = useState(false);
  const [isExporting, setIsExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const [substanceSearch, setSubstanceSearch] = useState('');
  const [isSubstancePickerOpen, setIsSubstancePickerOpen] = useState(false);
  const [activeRowKey, setActiveRowKey] = useState<string | null>(null);
  const [isFiltersExpanded, setIsFiltersExpanded] = useState(false);
  // N1: Measurements / Coverage switch. Coverage is a separate view of source positions.
  const [viewMode, setViewMode] = useState<'measurements' | 'coverage'>('measurements');

  const selectedIdKey = selectedSampleIds.join('|');
  const selectedIdsForFetch = useMemo(
    () => (selectedIdKey ? selectedIdKey.split('|') : []),
    [selectedIdKey],
  );
  const filterKey = createFilterKey(filterState);
  // S8: refetch whenever a release-control load settles, so rows of a DRA that was soft-deleted or
  // unpublished meanwhile disappear instead of lingering with a stale (ordinary) release label.
  const releaseSettledSeq = useMatrixMapReleaseControlStore((s) => s.settledSeq);
  const coverageAvailability = useMatrixMapCoverageStore((s) => s.availability);
  const coverageStatus = useMatrixMapCoverageStore((s) => s.status);
  const coveragePayload = useMatrixMapCoverageStore((s) => s.payload);
  const coverageScope = useMatrixMapCoverageStore((s) => s.scope);
  // The switch exists only when the coverage RPC exists ('absent' = migration not applied: the
  // panel then behaves exactly as before). Shown only after a successful probe/call; never while
  // availability is unknown or absent, not even for an over-cap selection.
  const coverageSwitchVisible = coverageAvailability === 'present';
  const coverageMode = viewMode === 'coverage' && coverageSwitchVisible;
  const { expectedKey: coverageExpectedKey, expectedScope: coverageExpectedScope } = useCoverageSync(
    selectedSampleIds,
    coverageMode,
  );

  useEffect(() => {
    let cancelled = false;

    async function fetchMeasurements() {
      if (selectedIdsForFetch.length === 0) {
        setRows([]);
        setErrorMessage(null);
        setIsLoading(false);
        clearMeasurements();
        setMatchingSampleIds([], false);
        return;
      }

      setIsLoading(true);
      setErrorMessage(null);
      setMeasurementLoading(selectedIdKey);
      try {
        const supabase = createClient();
        const fetched = await fetchRowsWithRelease(supabase, selectedIdsForFetch);
        const { data, error } = fetched;

        if (cancelled) return;
        if (error) {
          setRows([]);
          const message = 'Measurements for this selection could not be loaded. Select the samples again or reload the page.';
          setErrorMessage(message);
          setMeasurementError(selectedIdKey, message);
        } else {
          const nextRows = normalizeMeasurementRows(data);
          setRows(nextRows);
          setMeasurementRows(selectedIdKey, nextRows, fetched.rowsRelease);
        }
      } catch {
        if (cancelled) return;
        setRows([]);
        const message = 'Measurements for this selection could not be loaded. Select the samples again or reload the page.';
        setErrorMessage(message);
        setMeasurementError(selectedIdKey, message);
      } finally {
        if (!cancelled) setIsLoading(false);
      }
    }

    fetchMeasurements();

    return () => {
      cancelled = true;
    };
  }, [
    clearMeasurements,
    releaseSettledSeq,
    selectedIdKey,
    selectedIdsForFetch,
    setMatchingSampleIds,
    setMeasurementError,
    setMeasurementLoading,
    setMeasurementRows,
  ]);

  useEffect(() => {
    let cancelled = false;
    checkCurrentUserAdminStatus().then((value) => {
      if (!cancelled) setIsAdmin(value);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    setPage(1);
  }, [filterKey, selectedIdKey]);

  const filteredRows = useMemo(
    () => filterMeasurementRowsLib(rows, filterState),
    [rows, filterState],
  );


  const matchingSampleIdsForRows = useMemo(
    () => Array.from(new Set(filteredRows.map((row) => row.sample_id))),
    [filteredRows],
  );

  useEffect(() => {
    setMatchingSampleIds(
      matchingSampleIdsForRows,
      selectedSampleIds.length > 0 && !isLoading && !errorMessage,
    );
  }, [
    errorMessage,
    isLoading,
    matchingSampleIdsForRows,
    selectedSampleIds.length,
    setMatchingSampleIds,
  ]);

  // Sources and shared context are derived from ALL filtered rows (before pagination), so the
  // summary and each row's source badge stay the same on every page.
  const sourceIndex = useMemo(() => buildSourceIndex(filteredRows), [filteredRows]);
  const sharedMedium = useMemo(() => uniformMedium(filteredRows), [filteredRows]);
  const displayedRowsRelease = useDisplayedRowsRelease();

  const pageCount = Math.max(1, Math.ceil(filteredRows.length / PAGE_SIZE));
  const currentPage = Math.min(page, pageCount);
  const pageRows = filteredRows.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE);
  const activeFilters =
    hasActiveMatrixMapFilters(filterState) || Boolean(filterState.surveyed_only);
  const substanceOptions = useMemo(() => extractSubstanceOptions(rows), [rows]);
  // availableMedia is computed from UNFILTERED rows so selecting one medium
  // does not disable others that are present in the data. While a fetch is
  // in flight, `rows` still holds the PREVIOUS selection's data (fetch start
  // only flips isLoading), so gate on isLoading to fall back to the accepted
  // all-disabled loading state instead of enabling chips from stale rows.
  const availableMedia = useMemo(() => {
    const media = new Set<MatrixMapMedium>();
    if (isLoading) return media;
    for (const row of rows) {
      if (isMatrixMapMedium(row.medium)) media.add(row.medium);
    }
    return media;
  }, [isLoading, rows]);
  // A chip is disabled if the medium has no data AND is not currently
  // selected. A selected-but-unavailable medium stays enabled so the user
  // can deselect it without a store write from an effect.
  const disabledMedia = useMemo(
    () =>
      MATRIX_MAP_MEDIA.filter(
        (m) => !availableMedia.has(m) && !filterState.mediums.includes(m),
      ),
    [availableMedia, filterState.mediums],
  );
  const selectedSubstanceOptions = useMemo(
    () => substanceOptions.filter((option) => filterState.substance_ids.includes(option.id)),
    [filterState.substance_ids, substanceOptions],
  );
  const calculatorSubstanceOption = useMemo(
    () => substanceOptions.find((option) => option.key === substanceKey) ?? null,
    [substanceKey, substanceOptions],
  );
  const hiddenSelectedSampleIds = useMemo(
    () =>
      getHiddenSelectedSampleIds({
        filterState,
        matchingSampleIds,
        matchingSampleIdsReady,
        selectedSampleIds,
      }),
    [filterState, matchingSampleIds, matchingSampleIdsReady, selectedSampleIds],
  );

  // Measurements-view hint: only after a SUCCESSFUL coverage call for the current scope, from the
  // server's samples_with_positions; absent on any error or while loading.
  const samplesWithPositionsButNoRows = useMemo(() => {
    if (coverageMode || coverageStatus !== 'ok' || !coveragePayload) return 0;
    if (coverageExpectedScope === null || coverageScope !== coverageExpectedScope) return 0;
    if (isLoading || errorMessage) return 0;
    const withRows = new Set(rows.map((row) => row.sample_id));
    const selected = new Set(selectedSampleIds);
    return coveragePayload.samples_with_positions.filter((id) => selected.has(id) && !withRows.has(id)).length;
  }, [
    coverageExpectedScope, coverageMode, coveragePayload, coverageScope, coverageStatus,
    errorMessage, isLoading, rows, selectedSampleIds,
  ]);

  return (
    <div className="h-full w-full min-w-0 flex flex-col">
      <div className="flex items-start justify-between gap-3 border-b border-slate-200 bg-slate-50 p-4 dark:border-slate-700 dark:bg-slate-900/50">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            Map Selection
          </p>
          <h3 className="mt-0.5 text-sm font-bold text-slate-900 dark:text-slate-100">
            Measurement Workbench
          </h3>
        </div>
        <button
          type="button"
          onClick={onToggleFocus}
          aria-label={isFocused ? 'Collapse measurement workbench focus' : 'Focus measurement workbench'}
          title={isFocused ? 'Collapse measurement workbench focus' : 'Focus measurement workbench'}
          className={cn(
            "rounded-md border p-2 transition-colors",
            isFocused 
              ? "border-green-300 bg-green-50 text-green-700 hover:bg-green-100 dark:border-green-800 dark:bg-green-950 dark:text-green-300 dark:hover:bg-green-900"
              : "border-green-300 bg-white text-green-600 hover:bg-green-50 hover:text-green-700 dark:border-green-800 dark:bg-slate-950 dark:text-green-500 dark:hover:bg-green-950"
          )}
        >
          {isFocused ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
        </button>
      </div>

      <div className="flex-1 min-h-0 overflow-hidden p-4 flex flex-col gap-3">
        {!coverageMode && (
        <div className="shrink-0">
          <FilterControls
            filterState={filterState}
            onFilterState={setFilterState}
            onReset={resetFilters}
            substanceOptions={substanceOptions}
            selectedSubstanceOptions={selectedSubstanceOptions}
            calculatorSubstanceOption={calculatorSubstanceOption}
            substanceSearch={substanceSearch}
            onSubstanceSearch={setSubstanceSearch}
            isSubstancePickerOpen={isSubstancePickerOpen}
            onSubstancePickerOpen={setIsSubstancePickerOpen}
            disabledMedia={disabledMedia}
            isExpanded={isFiltersExpanded}
            onToggleExpand={() => setIsFiltersExpanded(!isFiltersExpanded)}
          />
        </div>
        )}

        {selectedSampleIds.length === 0 ? (
          <div
            data-testid="matrix-map-right-panel-empty"
            className="rounded-lg border border-dashed border-slate-300 bg-slate-50 p-4 dark:border-slate-600 dark:bg-slate-900/30 flex-1 flex flex-col items-center justify-center text-center"
          >
            <p className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400 dark:text-slate-500">
              No samples selected
            </p>
            <p className="text-xs leading-relaxed text-slate-600 dark:text-slate-300">
              Select one or more samples on the map to review raw measurements.
            </p>
          </div>
        ) : (
          <div className="flex flex-1 min-h-0 flex-col gap-3">

            {coverageSwitchVisible && (
              <div
                role="group"
                aria-label="Workbench view"
                data-testid="matrix-map-view-switch"
                className="flex shrink-0 gap-1"
              >
                {(['measurements', 'coverage'] as const).map((mode) => (
                  <button
                    key={mode}
                    type="button"
                    aria-pressed={(mode === 'coverage') === coverageMode}
                    onClick={() => setViewMode(mode)}
                    className={cn(
                      'rounded-md border px-3 py-1 text-xs font-semibold',
                      (mode === 'coverage') === coverageMode
                        ? 'border-blue-500 bg-blue-50 text-blue-700 dark:bg-blue-950 dark:text-blue-200'
                        : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-300',
                    )}
                  >
                    {mode === 'coverage' ? 'Coverage' : 'Measurements'}
                  </button>
                ))}
              </div>
            )}

            {coverageMode && (
              <MatrixMapCoverageView
                expectedKey={coverageExpectedKey}
                sampleIds={selectedSampleIds}
                isAdmin={isAdmin}
              />
            )}

            {!coverageMode && samplesWithPositionsButNoRows > 0 && (
              <p
                data-testid="matrix-map-coverage-hint"
                className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600 dark:border-slate-700 dark:bg-slate-900/30 dark:text-slate-300"
              >
                This sample has recorded source positions but no measurements; see Coverage.
              </p>
            )}

            {!coverageMode && hiddenSelectedSampleIds.length > 0 && activeFilters && (
              <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950/30 dark:text-amber-100">
                <p>
                  {hiddenSelectedSampleIds.length} selected {hiddenSelectedSampleIds.length === 1 ? 'sample is' : 'samples are'} outside the active filters.
                </p>
                <div className="mt-2 flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => setShowSelectedDespiteFilters(!showSelectedDespiteFilters)}
                    className="rounded-md border border-amber-300 bg-white px-2 py-1 font-semibold text-amber-900 hover:bg-amber-100 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-100"
                  >
                    {showSelectedDespiteFilters ? 'Hide selected again' : 'Show selected despite filters'}
                  </button>
                  <button
                    type="button"
                    onClick={() => removeMultipleSamples(hiddenSelectedSampleIds)}
                    className="rounded-md border border-amber-300 bg-white px-2 py-1 font-semibold text-amber-900 hover:bg-amber-100 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-100"
                  >
                    Clear hidden selections
                  </button>
                </div>
              </div>
            )}

            {isAdmin && !coverageMode && (
              <div className="space-y-2">
                <button
                  type="button"
                  onClick={() => void exportMeasurementRows({
                    selectedSampleIds,
                    filters: filterState,
                    setIsExporting,
                    setExportError,
                  })}
                  disabled={filteredRows.length === 0 || isExporting}
                  className={cn(
                    'w-full rounded-md px-3 py-2 text-xs font-semibold',
                    filteredRows.length === 0 || isExporting
                      ? 'cursor-not-allowed bg-slate-100 text-slate-400 dark:bg-slate-800 dark:text-slate-500'
                      : 'bg-slate-900 text-white hover:bg-slate-700 dark:bg-slate-100 dark:text-slate-900 dark:hover:bg-white',
                  )}
                >
                  {isExporting ? 'Exporting...' : 'Export current view as CSV'}
                </button>
                {exportError && (
                  <p className="text-xs text-red-600 dark:text-red-400">
                    {exportError}
                  </p>
                )}
              </div>
            )}

            {coverageMode ? null : isLoading ? (
              <div className="rounded-lg border border-slate-200 p-4 text-xs text-slate-500 dark:border-slate-700 dark:text-slate-400">
                Loading measurements...
              </div>
            ) : errorMessage ? (
              <div className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950/30 dark:text-amber-100">
                {errorMessage}
              </div>
            ) : (
              <>
                {filteredRows.length > 0 && (
                  <MatrixMapSourceSummary
                    scope="measurements"
                    testId="matrix-map-measurement-source-summary"
                    heading="Sources in this view"
                    scopeText={measurementScopeText(filteredRows.length, sharedMedium)}
                    items={Array.from(sourceIndex.values())}
                    release={displayedRowsRelease}
                  />
                )}
                <MeasurementTable
                  rows={pageRows}
                  sourceIndex={sourceIndex}
                  showMedium={sharedMedium === null}
                  isFocused={isFocused}
                  activeRowKey={activeRowKey}
                  onRowClick={(row) => {
                    setActiveRowKey(getMeasurementRowKey(row));
                    // Unlocated rows have no map position: highlight the row only, no pan request.
                    if (row.coordinate_quality_tier !== null) requestPanToSample(row.sample_id);
                  }}
                />
                <Pagination
                  currentPage={currentPage}
                  pageCount={pageCount}
                  onPage={setPage}
                />
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function FilterControls({
  filterState,
  onFilterState,
  onReset,
  substanceOptions,
  selectedSubstanceOptions,
  calculatorSubstanceOption,
  substanceSearch,
  onSubstanceSearch,
  isSubstancePickerOpen,
  onSubstancePickerOpen,
  disabledMedia,
  isExpanded,
  onToggleExpand,
}: {
  filterState: MatrixMapFilterState;
  onFilterState: (patch: Partial<MatrixMapFilterState>) => void;
  onReset: () => void;
  substanceOptions: SubstanceOption[];
  selectedSubstanceOptions: SubstanceOption[];
  calculatorSubstanceOption: SubstanceOption | null;
  substanceSearch: string;
  onSubstanceSearch: (value: string) => void;
  isSubstancePickerOpen: boolean;
  onSubstancePickerOpen: (value: boolean) => void;
  disabledMedia: readonly MatrixMapMedium[];
  isExpanded: boolean;
  onToggleExpand: () => void;
}) {
  const activeFilters =
    hasActiveMatrixMapFilters(filterState) || Boolean(filterState.surveyed_only);

  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50 dark:border-slate-700 dark:bg-slate-900/30">
      <button
        type="button"
        aria-expanded={isExpanded}
        aria-controls="filter-controls-panel"
        onClick={onToggleExpand}
        className="flex w-full items-center justify-between p-3 text-xs font-semibold uppercase tracking-wider text-slate-500 hover:text-slate-700 dark:text-slate-400 dark:hover:text-slate-200"
      >
        <span>Map & Data Filters {activeFilters && '(Active)'}</span>
        {isExpanded ? <ChevronUp className="h-4 w-4" aria-hidden="true" /> : <ChevronDown className="h-4 w-4" aria-hidden="true" />}
      </button>
      <div
        id="filter-controls-panel"
        hidden={!isExpanded}
        className="space-y-3 px-3 pb-3 pt-2 border-t border-slate-200 dark:border-slate-700"
      >
      <SubstanceMultiSelect
        options={substanceOptions}
        selectedOptions={selectedSubstanceOptions}
        selectedIds={filterState.substance_ids}
        calculatorSubstanceOption={calculatorSubstanceOption}
        search={substanceSearch}
        onSearch={onSubstanceSearch}
        isOpen={isSubstancePickerOpen}
        onOpen={onSubstancePickerOpen}
        onChange={(substanceIds) => onFilterState({ substance_ids: substanceIds })}
      />
      <MultiChipGroup
        label="Medium"
        values={MATRIX_MAP_MEDIA}
        selectedValues={filterState.mediums}
        onChange={(mediums) => onFilterState({ mediums })}
        disabledValues={disabledMedia}
      />
      <ChipGroup
        label="QA"
        values={MATRIX_MAP_QA_FILTERS}
        value={filterState.qa}
        onChange={(qa) => onFilterState({ qa })}
      />
      <ChipGroup
        label="Classification"
        values={MATRIX_MAP_CLASSIFICATION_FILTERS}
        value={filterState.classification}
        onChange={(classification) => onFilterState({ classification })}
      />
      <div className="grid grid-cols-2 gap-2">
        <label className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
          From
          <input
            type="date"
            value={filterState.date_from}
            onChange={(event) => onFilterState({ date_from: event.target.value })}
            className="mt-1 w-full rounded-md border border-slate-200 bg-white px-2 py-1 text-xs text-slate-700 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-200"
          />
        </label>
        <label className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
          To
          <input
            type="date"
            value={filterState.date_to}
            onChange={(event) => onFilterState({ date_to: event.target.value })}
            className="mt-1 w-full rounded-md border border-slate-200 bg-white px-2 py-1 text-xs text-slate-700 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-200"
          />
        </label>
      </div>
      {(filterState.date_from || filterState.date_to) && (
        <p className="text-[10px] text-slate-400 dark:text-slate-500">
          Undated observations are excluded while a date filter is set.
        </p>
      )}
      {activeFilters && (
        <button
          type="button"
          onClick={onReset}
          className="text-xs font-semibold text-blue-600 hover:text-blue-800 dark:text-blue-300 dark:hover:text-blue-100"
        >
          Clear all filters
        </button>
      )}
      </div>
    </div>
  );
}

function SubstanceMultiSelect({
  options,
  selectedOptions,
  selectedIds,
  calculatorSubstanceOption,
  search,
  onSearch,
  isOpen,
  onOpen,
  onChange,
}: {
  options: SubstanceOption[];
  selectedOptions: SubstanceOption[];
  selectedIds: string[];
  calculatorSubstanceOption: SubstanceOption | null;
  search: string;
  onSearch: (value: string) => void;
  isOpen: boolean;
  onOpen: (value: boolean) => void;
  onChange: (substanceIds: string[]) => void;
}) {
  const selectedIdSet = new Set(selectedIds);
  const visibleOptions = options.filter((option) =>
    `${option.label} ${option.key ?? ''}`.toLowerCase().includes(search.trim().toLowerCase()),
  );

  const updateSelected = (nextIds: string[]) => {
    onChange(Array.from(new Set(nextIds)));
  };

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
          Substance
        </p>
        <span className="text-[11px] text-slate-500 dark:text-slate-400">
          {selectedIds.length} selected
        </span>
      </div>

      {selectedOptions.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {selectedOptions.slice(0, 4).map((option) => (
            <span
              key={option.id}
              className="inline-flex max-w-full items-center gap-1 rounded-md border border-blue-200 bg-blue-50 px-2 py-1 text-[11px] font-semibold text-blue-700 dark:border-blue-800 dark:bg-blue-950 dark:text-blue-200"
            >
              <span className="truncate">{option.label}</span>
              <button
                type="button"
                aria-label={`Remove ${option.label}`}
                onClick={() => updateSelected(selectedIds.filter((id) => id !== option.id))}
                className="text-blue-600 hover:text-blue-900 dark:text-blue-300 dark:hover:text-blue-100"
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          ))}
          {selectedOptions.length > 4 && (
            <span className="rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] font-semibold text-slate-500 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-300">
              +{selectedOptions.length - 4}
            </span>
          )}
        </div>
      )}

      <button
        type="button"
        aria-expanded={isOpen}
        onClick={() => onOpen(!isOpen)}
        className="flex w-full items-center justify-between gap-2 rounded-md border border-slate-200 bg-white px-3 py-2 text-left text-xs font-semibold text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-200 dark:hover:bg-slate-800"
      >
        <span>{selectedIds.length === 0 ? 'All substances' : 'Edit substances'}</span>
        <Search className="h-4 w-4 text-slate-400" />
      </button>

      {isOpen && (
        <div className="rounded-lg border border-slate-200 bg-white p-2 dark:border-slate-700 dark:bg-slate-950">
          <label className="sr-only" htmlFor="matrix-map-substance-search">
            Search substances
          </label>
          <div className="relative">
            <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
            <input
              id="matrix-map-substance-search"
              type="search"
              value={search}
              onChange={(event) => onSearch(event.target.value)}
              placeholder="Search substances"
              className="w-full rounded-md border border-slate-200 bg-white py-1.5 pl-7 pr-2 text-xs text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
            />
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            <button
              type="button"
              disabled={visibleOptions.length === 0}
              onClick={() => updateSelected([...selectedIds, ...visibleOptions.map((option) => option.id)])}
              className="text-[11px] font-semibold text-blue-600 disabled:text-slate-400 dark:text-blue-300 dark:disabled:text-slate-500"
            >
              Select all visible
            </button>
            <button
              type="button"
              disabled={selectedIds.length === 0}
              onClick={() => updateSelected([])}
              className="text-[11px] font-semibold text-slate-600 disabled:text-slate-400 dark:text-slate-300 dark:disabled:text-slate-500"
            >
              Clear
            </button>
            {calculatorSubstanceOption && (
              <button
                type="button"
                onClick={() => updateSelected([calculatorSubstanceOption.id])}
                className="text-[11px] font-semibold text-slate-600 hover:text-slate-900 dark:text-slate-300 dark:hover:text-white"
              >
                Filter to Calculator substance
              </button>
            )}
          </div>
          <div
            role="listbox"
            aria-label="Measurement substances"
            className="mt-2 max-h-40 overflow-y-auto rounded-md border border-slate-100 dark:border-slate-800"
          >
            {visibleOptions.length === 0 ? (
              <p className="p-3 text-xs text-slate-500 dark:text-slate-400">
                No substances found.
              </p>
            ) : (
              visibleOptions.map((option) => (
                <label
                  key={option.id}
                  className="flex cursor-pointer items-center gap-2 border-b border-slate-100 px-2 py-1.5 text-xs text-slate-700 last:border-b-0 hover:bg-slate-50 dark:border-slate-800 dark:text-slate-200 dark:hover:bg-slate-900"
                >
                  <input
                    type="checkbox"
                    checked={selectedIdSet.has(option.id)}
                    onChange={(event) => {
                      if (event.target.checked) {
                        updateSelected([...selectedIds, option.id]);
                      } else {
                        updateSelected(selectedIds.filter((id) => id !== option.id));
                      }
                    }}
                    className="h-3 w-3"
                  />
                  <span>{option.label}</span>
                </label>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function MultiChipGroup<T extends string>({
  label,
  values,
  selectedValues,
  onChange,
  disabledValues,
}: {
  label: string;
  values: readonly T[];
  selectedValues: T[];
  onChange: (value: T[]) => void;
  // Optional: chips in this list are rendered disabled + muted with a
  // "(none)" suffix so screen readers and touch users know the medium has
  // no data in the current selection (tooltip also provided).
  // A selected-but-unavailable value must NOT appear here; the caller is
  // responsible for excluding selected values from the disabled list so
  // the user can still deselect without a spurious store write.
  disabledValues?: readonly T[];
}) {
  const selectedSet = new Set(selectedValues);
  const disabledSet = new Set(disabledValues ?? []);
  return (
    <div>
      <div className="mb-1 flex items-center justify-between gap-2">
        <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
          {label}
        </p>
        {selectedValues.length > 0 && (
          <button
            type="button"
            onClick={() => onChange([])}
            className="text-[11px] font-semibold text-blue-600 dark:text-blue-300"
          >
            All
          </button>
        )}
      </div>
      <div className="flex flex-wrap gap-1">
        {values.map((item) => {
          const selected = selectedSet.has(item);
          const isDisabled = disabledSet.has(item);
          return (
            <button
              key={item}
              type="button"
              disabled={isDisabled}
              title={isDisabled ? 'No measurements for this medium in the current selection' : undefined}
              onClick={() =>
                onChange(
                  selected
                    ? selectedValues.filter((value) => value !== item)
                    : [...selectedValues, item],
                )
              }
              className={cn(
                'rounded-md border px-2 py-1 text-[11px] font-semibold capitalize',
                isDisabled
                  ? 'cursor-not-allowed border-slate-200 bg-white text-slate-400 opacity-60 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-500'
                  : selected
                    ? 'border-blue-500 bg-blue-50 text-blue-700 dark:bg-blue-950 dark:text-blue-200'
                    : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-300',
              )}
            >
              {item}
              {isDisabled && (
                <span className="ml-1 text-[10px] font-normal text-slate-400 dark:text-slate-500">
                  (none)
                </span>
              )}
            </button>
          );
        })}
      </div>
    </div>
  );
}

function ChipGroup<T extends string>({
  label,
  values,
  value,
  onChange,
}: {
  label: string;
  values: readonly T[];
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <div>
      <p className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
        {label}
      </p>
      <div className="flex flex-wrap gap-1">
        {values.map((item) => (
          <button
            key={item}
            type="button"
            onClick={() => onChange(item)}
            className={cn(
              'rounded-md border px-2 py-1 text-[11px] font-semibold capitalize',
              value === item
                ? 'border-blue-500 bg-blue-50 text-blue-700 dark:bg-blue-950 dark:text-blue-200'
                : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-300',
            )}
          >
            {item}
          </button>
        ))}
      </div>
    </div>
  );
}

export function measurementScopeText(filteredCount: number, sharedMedium: string | null): string {
  const rowsText = `For the ${filteredCount} filtered measurement ${filteredCount === 1 ? 'row' : 'rows'} across all pages.`;
  if (sharedMedium === null) return rowsText;
  return `${rowsText} Medium: ${sharedMedium === '' ? 'not recorded' : sharedMedium} (same for every row).`;
}

function MeasurementTable({
  rows,
  sourceIndex,
  showMedium,
  isFocused,
  activeRowKey,
  onRowClick,
}: {
  rows: MeasurementRow[];
  sourceIndex: SourceIndex;
  showMedium: boolean;
  isFocused: boolean;
  activeRowKey: string | null;
  onRowClick: (row: MeasurementRow) => void;
}) {
  // S8: rows are classified ONLY by the release state that was read together with them, and never
  // while the release state is reloading: a newer snapshot may have changed or removed what these
  // rows show, so they say "Checking release state" until refetched (luna M8 P2-1).
  const rowsRelease = useDisplayedRowsRelease();
  // Rows whose caveat disclosure is open (by row key). Opening one shows the complete caveat and
  // attribution in a detail row directly under it; focus stays on the toggle button.
  const [openCaveatRows, setOpenCaveatRows] = useState<ReadonlySet<string>>(() => new Set());
  const toggleCaveatRow = (rowKey: string) =>
    setOpenCaveatRows((prev) => {
      const next = new Set(prev);
      if (next.has(rowKey)) next.delete(rowKey);
      else next.add(rowKey);
      return next;
    });
  const columnCount = tableHeaders(showMedium).length;
  // Fail closed (sol final P2): release-controlled rows must never look ordinary. The per-row
  // release cell is trusted only when the rows came with their release map ('ok') or the
  // deployment is baseline; otherwise every row says the state is not known.
  const releaseKnown = rowsRelease.status === 'ok' || rowsRelease.status === 'baseline';
  const releaseByDra = rowsRelease.status === 'ok' ? rowsRelease.byDraId : EMPTY_RELEASE_MAP;
  const releaseUnknownLabel =
    rowsRelease.status === 'unknown' ? 'Release state unknown' : 'Checking release state';
  if (rows.length === 0) {
    return (
      <div className="rounded-lg border border-slate-200 p-4 text-xs text-slate-500 dark:border-slate-700 dark:text-slate-400">
        No measurements match the current filters.
      </div>
    );
  }

  return (
    <div
      data-testid="matrix-map-measurement-table-scroll"
      className={cn(
        'min-h-[260px] flex-1 overflow-auto rounded-lg border border-slate-200 dark:border-slate-700',
        // NO print: reset here, deliberately. This cap looks like a print-clipping defect and is
        // listed as one in docs/PRINT_CLIPPING_BACKLOG_2026_08_16.md, but adding
        // `print:max-h-none print:overflow-visible` here is a NO-OP: this panel renders only
        // under `case 'Interactive Map'` in MatrixDashboard.tsx, and that branch's tabpanel
        // (MatrixDashboard.tsx, the isMapMode arm) carries `print:hidden` with no print reset of
        // its own. The whole tab is removed from paper, so nothing inside it can clip on paper.
        // A reset was added here and then removed once that was verified; it passed a unit test
        // asserting the class string, which is exactly why a class-level assertion is not
        // evidence about print. Making this table printable requires deciding whether the map
        // tab should print at all -- a design question, not a defect fix.
        isFocused ? 'max-h-[68vh]' : 'max-h-[42vh]',
      )}
      style={{ scrollbarGutter: 'stable both-edges' }}
    >
      <table className="min-w-[760px] text-left text-xs">
        <thead className="text-slate-600 dark:text-slate-300">
          <tr>
            {tableHeaders(showMedium).map((header) => (
              <th
                key={header}
                className="sticky top-0 z-10 bg-slate-100 px-2 py-2 font-semibold dark:bg-slate-900"
              >
                {header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
          {rows.map((row) => {
            const rowKey = getMeasurementRowKey(row);
            const active = activeRowKey === rowKey;
            const rowDra = row.source_dra_id !== null ? releaseByDra[row.source_dra_id] : undefined;
            const isReleaseControlled = rowDra !== undefined;
            const source = sourceIndex.get(sourceKeyOf(row.source_dra_id));
            const sourceName = source ? sourceLabel(source) : (row.source_dra_title ?? '');
            const caveatOpen = openCaveatRows.has(rowKey);
            const showCaveatToggle = releaseKnown && rowDra !== undefined && hasCaveat(rowDra) && source !== undefined;
            return (
              <Fragment key={rowKey}>
              <tr
                className={cn(
                  'cursor-pointer bg-white hover:bg-blue-50 dark:bg-slate-950 dark:hover:bg-blue-950/40',
                  active && 'bg-blue-50 dark:bg-blue-950/40',
                )}
                onClick={() => onRowClick(row)}
              >
                <td className="px-2 py-2 font-semibold text-slate-800 dark:text-slate-100">
                  {row.sample_station_id}
                </td>
                <td className="whitespace-nowrap px-2 py-2 text-slate-600 dark:text-slate-300">
                  {row.date_precision === 'undated' || row.event_date === null ? (
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-500 dark:bg-slate-800 dark:text-slate-400">
                      undated
                    </span>
                  ) : (
                    row.event_date
                  )}
                </td>
                <td className="px-2 py-2 text-slate-600 dark:text-slate-300">{row.substance_display_name}</td>
                <td className="whitespace-nowrap px-2 py-2 text-slate-600 dark:text-slate-300">{formatCell(row.value)}</td>
                <td className="whitespace-nowrap px-2 py-2 text-slate-600 dark:text-slate-300">{row.unit ?? ''}</td>
                <td className="whitespace-nowrap px-2 py-2 text-slate-600 dark:text-slate-300">
                  {/* Qualifier as stored, plus the stored detection limit when there is one (display only). */}
                  {row.qualifier ?? ''}
                  {row.detection_limit !== null && String(row.detection_limit).trim() !== '' && (
                    <>
                      {row.qualifier ? ' ' : null}
                      <span data-testid="matrix-map-row-detection-limit" className="text-[10px] text-slate-500 dark:text-slate-400">
                        DL {formatCell(row.detection_limit)}
                      </span>
                    </>
                  )}
                </td>
                <td className="px-2 py-2 text-slate-600 dark:text-slate-300">
                  {/* censored is boolean | null. A two-state ternary would render an UNKNOWN
                      detect/non-detect status as a confirmed detection, which is an assertion
                      the data does not support. Degrade honestly, the way filter-measurements.ts
                      already does with its explicit === comparisons. */}
                  {row.censored === null ? (
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-500 dark:bg-slate-800 dark:text-slate-400">
                      unknown
                    </span>
                  ) : row.censored ? (
                    'Censored'
                  ) : (
                    'Detected'
                  )}
                </td>
                {showMedium && (
                  <td className="px-2 py-2 capitalize text-slate-600 dark:text-slate-300">{row.medium}</td>
                )}
                <td
                  className="px-2 py-2 capitalize text-slate-600 dark:text-slate-300"
                  title={
                    row.coordinate_quality_tier === null || row.coordinate_quality_tier === 'high'
                      ? undefined
                      : COORD_TIER_CAPTION[row.coordinate_quality_tier]
                  }
                >
                  {row.coordinate_quality_tier === null ? (
                    'No location'
                  ) : (
                    <>
                      <span>{COORD_TIER_LABEL[row.coordinate_quality_tier]}</span>
                      {row.coordinate_quality_tier !== 'high' && (
                        <span className="ml-1 normal-case text-[10px] text-slate-500 dark:text-slate-400">(approximate)</span>
                      )}
                    </>
                  )}
                </td>
                <td className="px-2 py-2 text-slate-600 dark:text-slate-300">
                  <span className="inline-flex max-w-[14rem] items-start gap-1">
                    {source && <SourceOrdinalBadge ordinal={source.ordinal} label={sourceName} />}
                    <span className="truncate" title={sourceName} aria-hidden={source ? true : undefined}>
                      {sourceName}
                    </span>
                  </span>
                  {isReleaseControlled && (
                    <span
                      data-testid="matrix-map-release-controlled-marker"
                      title="Release-controlled DRA"
                      className="ml-1 rounded bg-amber-100 px-1 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-amber-800 dark:bg-amber-900/40 dark:text-amber-200"
                    >
                      Release-controlled
                    </span>
                  )}
                </td>
                <td className="px-2 py-2 text-slate-600 dark:text-slate-300">
                  {releaseKnown ? (
                    rowDra ? (
                      <span className="inline-flex flex-wrap items-center gap-1">
                        {rowReleaseCue(rowDra) !== '' && <span>{rowReleaseCue(rowDra)}</span>}
                        {hasCaveat(rowDra) && source && (
                          <button
                            type="button"
                            data-testid="matrix-map-row-caveat"
                            aria-label={`Full caveat for source ${source.ordinal}`}
                            aria-expanded={caveatOpen}
                            aria-controls={caveatOpen ? rowCaveatDetailId('measurements', rowKey) : undefined}
                            onClick={(event) => {
                              event.stopPropagation();
                              toggleCaveatRow(rowKey);
                            }}
                            className="rounded border border-amber-300 px-1 text-[10px] font-semibold text-amber-800 hover:bg-amber-50 dark:border-amber-700 dark:text-amber-200"
                          >
                            Caveat
                          </button>
                        )}
                      </span>
                    ) : null
                  ) : (
                    <span
                      data-testid="matrix-map-release-unknown"
                      className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-amber-800 dark:bg-amber-900/40 dark:text-amber-200"
                    >
                      {releaseUnknownLabel}
                    </span>
                  )}
                </td>
              </tr>
              {showCaveatToggle && caveatOpen && source && (
                <tr id={rowCaveatDetailId('measurements', rowKey)} className="bg-amber-50/60 dark:bg-amber-950/20">
                  <td colSpan={columnCount} className="px-3 py-2">
                    <RowCaveatDetail item={source} scope="measurements" release={rowsRelease} />
                  </td>
                </tr>
              )}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Pagination({
  currentPage,
  pageCount,
  onPage,
}: {
  currentPage: number;
  pageCount: number;
  onPage: (page: number) => void;
}) {
  return (
    <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
      <button
        type="button"
        disabled={currentPage <= 1}
        onClick={() => onPage(currentPage - 1)}
        className="rounded-md border border-slate-200 px-2 py-1 disabled:opacity-40 dark:border-slate-700"
      >
        Previous
      </button>
      <span>
        Page {currentPage} of {pageCount}
      </span>
      <button
        type="button"
        disabled={currentPage >= pageCount}
        onClick={() => onPage(currentPage + 1)}
        className="rounded-md border border-slate-200 px-2 py-1 disabled:opacity-40 dark:border-slate-700"
      >
        Next
      </button>
    </div>
  );
}

function normalizeMeasurementRows(value: unknown): MeasurementRow[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((item) => normalizeMeasurementRow(item))
    .filter((item): item is MeasurementRow => item !== null);
}

function normalizeMeasurementRow(value: unknown): MeasurementRow | null {
  if (!value || typeof value !== 'object') return null;
  const row = value as Record<string, unknown>;
  if (typeof row.sample_id !== 'string') return null;
  return {
    sample_id: row.sample_id,
    sample_display_name: stringField(row.sample_display_name) || stringField(row.display_name) || row.sample_id,
    sample_station_id: stringField(row.sample_station_id) || stringField(row.station_id) || row.sample_id,
    sample_event_id: nullableString(row.sample_event_id),
    // nullableString (NOT stringField): an undated row must stay null so the filter null-guard works.
    event_date: nullableString(row.event_date),
    // Honor the RPC's date_precision when present; otherwise derive it (null event_date -> undated).
    // This keeps the UI correct even before the date_precision column is added to the RPC.
    date_precision:
      nullableString(row.date_precision) ??
      (nullableString(row.event_date) === null ? 'undated' : 'exact'),
    measurement_id: nullableString(row.measurement_id),
    medium: stringField(row.medium),
    substance_id: nullableString(row.substance_id),
    substance_key: nullableString(row.substance_key),
    substance_display_name: stringField(row.substance_display_name) || stringField(row.substance) || '',
    value: scalarField(row.value),
    unit: nullableString(row.unit),
    detection_limit: scalarField(row.detection_limit),
    qualifier: nullableString(row.qualifier),
    censored: typeof row.censored === 'boolean' ? row.censored : null,
    coordinate_quality_tier: coordinateTier(row.coordinate_quality_tier),
    classification: classification(row.classification),
    source_dra_id: nullableString(row.source_dra_id),
    source_dra_title: nullableString(row.source_dra_title) || nullableString(row.dra_title),
    source_dra_citation: nullableString(row.source_dra_citation),
  };
}

// filterMeasurementRows was extracted verbatim to
// src/lib/matrix-map/filter-measurements.ts (Phase 1) so the left stats panel
// and the right workbench share identical filter logic.
// This file now imports filterMeasurementRowsLib from that module (see top of file).

function extractSubstanceOptions(rows: MeasurementRow[]) {
  const options = new Map<string, SubstanceOption>();
  for (const row of rows) {
    if (!row.substance_id) continue;
    options.set(row.substance_id, {
      id: row.substance_id,
      key: row.substance_key,
      label: row.substance_display_name || row.substance_key || row.substance_id,
    });
  }
  return Array.from(options.values()).sort((a, b) => a.label.localeCompare(b.label));
}

function createFilterKey(filterState: MatrixMapFilterState) {
  return JSON.stringify(filterState);
}

function getMeasurementRowKey(row: MeasurementRow) {
  if (row.measurement_id) return row.measurement_id;
  // No measurement_id (defensive fallback): event_date is null for undated rows, so use an explicit
  // sentinel plus the event/unit/value discriminators to avoid React-key collisions among multiple
  // undated rows for the same sample + substance.
  return [
    row.sample_id,
    row.substance_id ?? row.substance_display_name,
    row.event_date ?? 'undated',
    row.sample_event_id ?? '',
    row.unit ?? '',
    row.value ?? '',
  ].join('-');
}

function stringField(value: unknown) {
  return typeof value === 'string' ? value : '';
}

function nullableString(value: unknown) {
  return typeof value === 'string' ? value : null;
}

function scalarField(value: unknown) {
  if (typeof value === 'number' || typeof value === 'string') return value;
  return null;
}

function coordinateTier(value: unknown): CoordinateQualityTier | null {
  // null (no verified location) must NOT be coerced to 'low' (which would read "Manual").
  if (value === null || value === undefined) return null;
  return value === 'high' || value === 'medium' || value === 'low' ? value : 'low';
}

function classification(value: unknown): Classification {
  return value === 'reference' || value === 'impacted' || value === 'unknown'
    ? value
    : 'unknown';
}

async function exportMeasurementRows({
  selectedSampleIds,
  filters,
  setIsExporting,
  setExportError,
}: {
  selectedSampleIds: string[];
  filters: MatrixMapFilterState;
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
        export_type: 'measurements',
        selected_sample_ids: selectedSampleIds,
        filters,
      }),
    });
    if (!response.ok) {
      throw new Error('Measurement export failed.');
    }
    await downloadCsvResponse(response);
  } catch (err) {
    setExportError(err instanceof Error ? err.message : 'Measurement export failed.');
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
  anchor.download = filenameMatch?.[1] ?? 'matrix-map-measurements.csv';
  anchor.click();
  URL.revokeObjectURL(url);
}

function formatCell(value: string | number | null) {
  return value === null ? '' : String(value);
}
