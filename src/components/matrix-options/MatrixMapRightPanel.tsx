'use client';

import { useEffect, useMemo, useState, type ReactNode } from 'react';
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
} from '@/app/(dashboard)/matrix-map/types';
import { filterMeasurementRows as filterMeasurementRowsLib } from '@/lib/matrix-map/filter-measurements';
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
  ReleaseBadges,
  RowCue,
  SourceDetailsBody,
  SourceOrdinalBadge,
  buildSourceIndex,
  releaseVocabularyApplies,
  rowCueText,
  sharedRowCue,
  sourceDescriptor,
  sourceKeyOf,
  sourceLabel,
  sourceReleaseOf,
  type SourceIndex,
  type SummaryLine,
} from './MatrixMapSourceSummary';
import {
  censoringField,
  formatMeasurementResult,
  type ResultDisplay,
} from './measurementResult';
import {
  locationCellText,
  resolveSampleLocation,
  type SampleLocationLookup,
  type SampleLocationState,
} from './sampleLocation';
import {
  DetailSection,
  FieldList,
  WORKBENCH_BODY_ID,
  LocationDetail,
  RecordDetailRegion,
  isPassiveRowClick,
  recordButtonId,
  recordRegionId,
  uniqueRowKeys,
  useRecordDisclosure,
} from './MatrixMapRecordDetail';

const PAGE_SIZE = 100;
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
// Review-width order: Sample, Date, Substance, Result, Unit, Coordinates, then the row's Details
// button. Medium and Source are columns only when they vary across ALL filtered rows (before
// pagination); when uniform they are stated once in the source summary instead (never
// inferred, never hidden when they differ). Detection limit, qualifier and censoring status are in
// the row's details; the Result column already reads "<limit" only for a consistent non-detect.
export function tableHeaders(showMedium: boolean, showSource = false): string[] {
  return [
    'Sample',
    'Date',
    'Substance',
    'Result',
    'Unit',
    ...(showMedium ? ['Medium'] : []),
    'Coordinates',
    ...(showSource ? ['Source'] : []),
    'Details',
  ];
}

const MEASUREMENT_TABLE_REGION_ID = 'matrix-map-measurement-table-region';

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
  /**
   * Locations of the samples already delivered to this user for the current data snapshot (see
   * sampleLocation.ts). Null or absent: every coordinate reads "Location unavailable" (fail closed).
   */
  locationLookup?: SampleLocationLookup | null;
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
  locationLookup = null,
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
  const [isFiltersExpanded, setIsFiltersExpanded] = useState(false);
  // N1: Measurements / Coverage switch. Coverage is a separate view of source positions.
  const [viewMode, setViewMode] = useState<'measurements' | 'coverage'>('measurements');

  const selectedIdKey = selectedSampleIds.join('|');
  // "Sources and notes" open state: kept across pages, filters and reloads. Any change of selection or
  // view starts it collapsed again (reset during render when the key changes, so returning to an
  // earlier selection or view never restores an old choice).
  const summaryKey = `${selectedIdKey}::${viewMode}`;
  const [summaryOpenState, setSummaryOpenState] = useState<{ key: string; open: boolean }>({ key: summaryKey, open: false });
  if (summaryOpenState.key !== summaryKey) setSummaryOpenState({ key: summaryKey, open: false });
  const summaryExpanded = summaryOpenState.key === summaryKey && summaryOpenState.open;
  const setSummaryExpanded = (open: boolean) => setSummaryOpenState({ key: summaryKey, open });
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
  const pageStart = (currentPage - 1) * PAGE_SIZE;
  // Unique keys over ALL filtered rows (repeated or missing measurement ids never collide).
  const rowKeys = useMemo(() => measurementRowKeys(filteredRows), [filteredRows]);
  const pageEntries = useMemo<PageEntry[]>(
    () =>
      filteredRows.slice(pageStart, pageStart + PAGE_SIZE).map((row, i) => ({
        row,
        key: rowKeys[pageStart + i],
        position: pageStart + i + 1,
      })),
    [filteredRows, pageStart, rowKeys],
  );
  const showSourceColumn = sourceIndex.size > 1;
  const sharedCue = useMemo(
    () => sharedRowCue(filteredRows.map((row) => row.source_dra_id), displayedRowsRelease),
    [filteredRows, displayedRowsRelease],
  );
  const locationBySample = useMemo(() => {
    const out = new Map<string, SampleLocationState>();
    for (const row of filteredRows) {
      const key = `${row.sample_id}|${row.coordinate_quality_tier ?? 'none'}`;
      if (!out.has(key)) out.set(key, resolveSampleLocation(locationLookup, row.sample_id, row.coordinate_quality_tier));
    }
    return out;
  }, [filteredRows, locationLookup]);
  const locationOf = (row: MeasurementRow): SampleLocationState =>
    locationBySample.get(`${row.sample_id}|${row.coordinate_quality_tier ?? 'none'}`) ??
    resolveSampleLocation(locationLookup, row.sample_id, row.coordinate_quality_tier);
  const summaryLines = useMemo(
    () => measurementSummaryLines(filteredRows, displayedRowsRelease, sharedCue, locationBySample),
    [filteredRows, displayedRowsRelease, sharedCue, locationBySample],
  );
  // While the rows reload the open record is kept (shown as refreshing, never with old values).
  const availableRecordKeys = useMemo<ReadonlySet<string> | 'loading'>(
    () => (isLoading ? 'loading' : new Set(errorMessage ? [] : pageEntries.map((entry) => entry.key))),
    [errorMessage, isLoading, pageEntries],
  );
  const recordContext = `${coverageMode ? 'coverage' : 'measurements'}::${selectedIdKey}::${filterKey}::${currentPage}`;
  const disclosure = useRecordDisclosure('measurements', recordContext, availableRecordKeys, MEASUREMENT_TABLE_REGION_ID);
  const openEntry =
    coverageMode || isLoading ? null : pageEntries.find((entry) => entry.key === disclosure.openKey) ?? null;
  const recordOpen = !coverageMode && disclosure.openKey !== null;
  const [coverageRecordOpen, setCoverageRecordOpen] = useState(false);
  // Coverage renders its details region into this slot (display: contents), so its sticky anchor is
  // a direct flex child of the scroll-clipped workbench body, exactly like the Measurements one.
  const [coverageDetailSlot, setCoverageDetailSlot] = useState<HTMLDivElement | null>(null);
  // Controls painted under an open record details area are inert (never focused or clicked unseen).
  const underDetails = recordOpen || (coverageMode && coverageRecordOpen);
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
      <div className="flex items-start justify-between gap-3 border-b border-slate-200 bg-slate-50 px-4 py-2 dark:border-slate-700 dark:bg-slate-900/50">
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

      {/* The body scrolls vertically only when its content cannot fit (narrow or zoomed windows), so
          paging and every control stay reachable; the record details anchor is sticky at its top. */}
      <div id={WORKBENCH_BODY_ID} tabIndex={-1} role="group" aria-label="Measurement workbench" className="relative flex-1 min-h-0 overflow-x-hidden overflow-y-auto p-3 flex flex-col gap-1.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-500">
        {/* Record details: FIRST child so its sticky anchor stays at the body's visible top. */}
        {coverageMode && (
          <div ref={setCoverageDetailSlot} className="contents" data-testid="matrix-map-coverage-record-slot" />
        )}
        {!coverageMode && selectedSampleIds.length > 0 && (
          <RecordDetailRegion
            scope="measurements"
            gapCancel="-mb-1.5"
            open={recordOpen}
            title={openEntry ? measurementRecordTitle(openEntry.row) : 'Refreshing this record'}
            onClose={disclosure.close}
          >
            {recordOpen && !openEntry && (
              <p data-testid="matrix-map-measurements-record-refreshing">Loading the current values for this record.</p>
            )}
            {openEntry && (
              <MeasurementRecordBody
                row={openEntry.row}
                source={sourceIndex.get(sourceKeyOf(openEntry.row.source_dra_id)) ?? null}
                release={displayedRowsRelease}
                location={locationOf(openEntry.row)}
                onShowOnMap={() => requestPanToSample(openEntry.row.sample_id)}
              />
            )}
          </RecordDetailRegion>
        )}
        {!coverageMode && (
        <div className="shrink-0 space-y-1" inert={underDetails || undefined}>
          {/* One toolbar row: the filters disclosure and (admin, with a selection) the CSV export; the
              expanded filter panel opens below it at full width. */}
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
            trailing={isAdmin && selectedSampleIds.length > 0 ? (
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
                  'shrink-0 rounded-md px-3 py-2 text-xs font-semibold',
                  filteredRows.length === 0 || isExporting
                    ? 'cursor-not-allowed bg-slate-100 text-slate-400 dark:bg-slate-800 dark:text-slate-500'
                    : 'bg-slate-900 text-white hover:bg-slate-700 dark:bg-slate-100 dark:text-slate-900 dark:hover:bg-white',
                )}
              >
                {isExporting ? 'Exporting...' : 'Export current view as CSV'}
              </button>
            ) : null}
          />
          {isAdmin && selectedSampleIds.length > 0 && exportError && (
            <p className="text-xs text-red-600 dark:text-red-400">
              {exportError}
            </p>
          )}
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
          <div className="flex flex-1 min-h-0 flex-col gap-1.5">

            {coverageSwitchVisible && (
              <div
                role="group"
                aria-label="Workbench view"
                data-testid="matrix-map-view-switch"
                inert={underDetails || undefined}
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
                locationLookup={locationLookup}
                onRecordOpenChange={setCoverageRecordOpen}
                detailSlot={coverageDetailSlot}
                summaryExpanded={summaryExpanded}
                onSummaryExpandedChange={setSummaryExpanded}
              />
            )}

            {!coverageMode && samplesWithPositionsButNoRows > 0 && (
              <p
                data-testid="matrix-map-coverage-hint"
                inert={underDetails || undefined}
                className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600 dark:border-slate-700 dark:bg-slate-900/30 dark:text-slate-300"
              >
                This sample has recorded source positions but no measurements; see Coverage.
              </p>
            )}

            {!coverageMode && hiddenSelectedSampleIds.length > 0 && activeFilters && (
              <div inert={underDetails || undefined} className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950/30 dark:text-amber-100">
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
                    warnings={summaryLines.warnings}
                    notes={summaryLines.notes}
                    inert={underDetails}
                    expanded={summaryExpanded}
                    onExpandedChange={setSummaryExpanded}
                  />
                )}
                {/* The table and pager are inert while a record's details are open: rows painted under
                    the details can never be focused or clicked unseen (close with Close or Escape). */}
                <div className="contents" inert={underDetails || undefined} data-testid="matrix-map-measurement-table-block">
                <MeasurementTable
                  entries={pageEntries}
                  sourceIndex={sourceIndex}
                  showMedium={sharedMedium === null}
                  showSource={showSourceColumn}
                  showRowCues={sharedCue === null}
                  openKey={disclosure.openKey}
                  onToggle={disclosure.toggle}
                  locationOf={locationOf}
                />
                <Pagination
                  currentPage={currentPage}
                  pageCount={pageCount}
                  onPage={setPage}
                />
                </div>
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
  trailing = null,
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
  /** Shown at the end of the toggle row (the admin CSV export); the panel below keeps the full width. */
  trailing?: ReactNode;
}) {
  const activeFilters =
    hasActiveMatrixMapFilters(filterState) || Boolean(filterState.surveyed_only);

  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50 dark:border-slate-700 dark:bg-slate-900/30">
      <div className="flex items-center gap-2 pr-1">
      <button
        type="button"
        aria-expanded={isExpanded}
        aria-controls="filter-controls-panel"
        onClick={onToggleExpand}
        className="flex min-w-0 flex-1 items-center justify-between p-3 text-left text-xs font-semibold uppercase tracking-wider text-slate-500 hover:text-slate-700 dark:text-slate-400 dark:hover:text-slate-200"
      >
        <span>Map & Data Filters {activeFilters && '(Active)'}</span>
        {isExpanded ? <ChevronUp className="h-4 w-4 shrink-0" aria-hidden="true" /> : <ChevronDown className="h-4 w-4 shrink-0" aria-hidden="true" />}
      </button>
      {trailing}
      </div>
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

/** The scoped count line: filtered rows over ALL pages, and the medium when every row shares it. */
export function measurementScopeText(filteredCount: number, sharedMedium: string | null): string {
  const rowsText = `${filteredCount} filtered ${filteredCount === 1 ? 'row' : 'rows'} (all pages)`;
  if (sharedMedium === null) return `${rowsText}.`;
  return `${rowsText}; medium: ${sharedMedium === '' ? 'not recorded' : sharedMedium}.`;
}

interface PageEntry {
  row: MeasurementRow;
  key: string;
  /** 1-based position among ALL filtered rows (used in the row button's unique accessible name). */
  position: number;
}

function displayDate(row: MeasurementRow): string {
  return row.date_precision === 'undated' || row.event_date === null ? 'undated' : row.event_date;
}

export function measurementRecordTitle(row: MeasurementRow): string {
  return `${row.substance_display_name || 'Substance not named'} at ${row.sample_station_id}, ${displayDate(row)}`;
}

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

/**
 * Summary lines over ALL filtered rows (before pagination). Warnings are always visible: restrictions
 * that differ between rows, incomplete or inconsistent results, unavailable or conflicting locations
 * (a pending or unreadable release state is the summary's own visible cue). Notes (shown when
 * expanded) explain the rest. Every
 * count comes from the same normalized rows and result formatter as the table, never from text.
 */
export function measurementSummaryLines(
  rows: readonly MeasurementRow[],
  release: RowsReleaseState,
  sharedCue: string | null,
  locationBySample: ReadonlyMap<string, SampleLocationState>,
): { warnings: SummaryLine[]; notes: SummaryLine[] } {
  const warnings: SummaryLine[] = [];
  const notes: SummaryLine[] = [];
  if (rows.length === 0) return { warnings, notes };
  // Pending and unknown are already stated once, visibly, by the summary's release cue; the
  // explanation goes with the notes so the compact part never repeats it.
  if (release.status === 'pending') {
    notes.push({ key: 'release-pending', text: 'Release state is still being checked; every row is marked until it is known.' });
  } else if (release.status === 'unknown') {
    notes.push({ key: 'release-unknown', text: 'Release state could not be read; every row is marked "Release state unknown".' });
  } else if (sharedCue === null) {
    warnings.push({ key: 'release-mixed', text: 'Release restrictions differ between rows; each affected row is marked in its Details column.' });
  }
  const counts: Record<ResultDisplay['kind'], number> = {
    measured: 0, less_than: 0, limit_unavailable: 0, status_unknown: 0, check: 0,
  };
  for (const row of rows) counts[formatMeasurementResult(row).kind] += 1;
  const flagged: string[] = [];
  if (counts.check > 0) flagged.push(`${counts.check} "Check result"`);
  if (counts.limit_unavailable > 0) flagged.push(`${counts.limit_unavailable} "Limit unavailable"`);
  if (counts.status_unknown > 0) flagged.push(`${counts.status_unknown} "Status unknown"`);
  if (flagged.length > 0) {
    warnings.push({ key: 'results', text: `Incomplete or inconsistent results: ${flagged.join(', ')}. They are not shown as detections; open a row to see the values received.` });
  }
  let unavailable = 0;
  let conflict = 0;
  for (const row of rows) {
    const loc = locationBySample.get(`${row.sample_id}|${row.coordinate_quality_tier ?? 'none'}`);
    if (loc?.state === 'unavailable') unavailable += 1;
    if (loc?.state === 'conflict') conflict += 1;
  }
  if (unavailable > 0) warnings.push({ key: 'loc-unavailable', text: `Coordinates unavailable for ${plural(unavailable, 'row', 'rows')}; no location is guessed.` });
  if (conflict > 0) warnings.push({ key: 'loc-conflict', text: `Location conflict for ${plural(conflict, 'row', 'rows')}; no coordinates are shown for them.` });
  if (counts.less_than > 0) {
    notes.push({ key: 'less-than', text: `${plural(counts.less_than, 'result is', 'results are')} below the detection limit, shown as "<" and the limit.` });
  }
  if (sharedCue !== null && sharedCue !== '' && release.status === 'ok') {
    notes.push({ key: 'release-all', text: `All ${plural(rows.length, 'row', 'rows')}: ${sharedCue}. Rows are not marked individually.` });
  }
  return { warnings, notes };
}

function ResultCell({ display }: { display: ResultDisplay }) {
  if (display.kind === 'measured' || display.kind === 'less_than') {
    return (
      <span data-testid="matrix-map-row-result" data-result-kind={display.kind} className="inline-flex flex-wrap items-center gap-1">
        <span>{display.text}</span>
        {display.qualifierNote && (
          <span data-testid="matrix-map-row-result-qualifier" className="rounded bg-slate-100 px-1 text-[10px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
            {display.qualifierNote}
          </span>
        )}
      </span>
    );
  }
  return (
    <span
      data-testid="matrix-map-row-result"
      data-result-kind={display.kind}
      className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800 dark:bg-amber-900/40 dark:text-amber-200"
    >
      {display.text}
    </span>
  );
}

function LocationCell({ location }: { location: SampleLocationState }) {
  const { primary, qualifier } = locationCellText(location);
  const flagged = location.state === 'unavailable' || location.state === 'conflict';
  return (
    <span data-testid="matrix-map-row-location" data-location-state={location.state} className="block">
      <span className={cn('block whitespace-nowrap', flagged && 'font-semibold text-amber-800 dark:text-amber-200')}>{primary}</span>
      {qualifier && <span className="block text-[10px] text-slate-500 dark:text-slate-400">{qualifier}</span>}
    </span>
  );
}

function MeasurementRecordBody({
  row,
  source,
  release,
  location,
  onShowOnMap,
}: {
  row: MeasurementRow;
  source: ReturnType<SourceIndex['get']> | null;
  release: RowsReleaseState;
  location: SampleLocationState;
  onShowOnMap: () => void;
}) {
  const display = formatMeasurementResult(row);
  const received = (value: string | number | null) => (value === null ? 'Not provided' : String(value) === '' ? 'Blank' : String(value));
  const items = source ? [source] : [];
  const showRelease = releaseVocabularyApplies(items, release);
  const { kind, dra } = sourceReleaseOf(row.source_dra_id, release);
  return (
    <>
      <DetailSection heading="Result">
        <p data-testid="matrix-map-record-result" className="mb-1">
          <span className="font-semibold">{display.text}</span>
          {display.qualifierNote ? ` (${display.qualifierNote})` : ''}
          {row.unit && (display.kind === 'measured' || display.kind === 'less_than') ? ` ${row.unit}` : ''}. {display.explanation}
        </p>
        <FieldList
          fields={[
            { label: 'Value received', value: received(row.value), testId: 'matrix-map-record-value' },
            { label: 'Unit', value: received(row.unit) },
            { label: 'Qualifier', value: received(row.qualifier) },
            { label: 'Detection limit', value: received(row.detection_limit), testId: 'matrix-map-record-detection-limit' },
            { ...censoringField(display, row.censored), testId: 'matrix-map-record-censoring' },
            { label: 'Medium', value: row.medium === '' ? 'Not recorded' : row.medium },
            { label: 'Date', value: displayDate(row) },
          ]}
        />
      </DetailSection>
      <LocationDetail scope="measurements" location={location} onShowOnMap={onShowOnMap} />
      {source ? (
        <DetailSection heading="Source">
          <p className="flex flex-wrap items-center gap-1.5">
            <SourceOrdinalBadge ordinal={source.ordinal} />
            <span className="font-semibold">{sourceLabel(source)}</span>
            <span className="text-[11px] text-slate-500 dark:text-slate-400">{sourceDescriptor(source, 'measurements')}</span>
          </p>
          {showRelease && <div className="mt-1"><ReleaseBadges kind={kind} dra={dra} /></div>}
          <SourceDetailsBody
            item={source}
            scope="measurements"
            release={release}
            showRelease={showRelease}
            caveatTestId="matrix-map-record-caveat-text"
          />
        </DetailSection>
      ) : (
        <DetailSection heading="Source">
          <p>Source not recorded.</p>
        </DetailSection>
      )}
    </>
  );
}

function MeasurementTable({
  entries,
  sourceIndex,
  showMedium,
  showSource,
  showRowCues,
  openKey,
  onToggle,
  locationOf,
}: {
  entries: PageEntry[];
  sourceIndex: SourceIndex;
  showMedium: boolean;
  showSource: boolean;
  /** False when every filtered row shares the same release statement (then stated once in the summary). */
  showRowCues: boolean;
  openKey: string | null;
  onToggle: (key: string) => void;
  locationOf: (row: MeasurementRow) => SampleLocationState;
}) {
  // S8: rows are classified ONLY by the release state that was read together with them, and never
  // while the release state is reloading: a newer snapshot may have changed or removed what these
  // rows show, so they say "Checking release state" until refetched (luna M8 P2-1). Pending and
  // unknown always keep a per-row cue (fail closed: a release-controlled row never looks ordinary).
  const rowsRelease = useDisplayedRowsRelease();
  const headers = tableHeaders(showMedium, showSource);
  if (entries.length === 0) {
    return (
      <div className="rounded-lg border border-slate-200 p-4 text-xs text-slate-500 dark:border-slate-700 dark:text-slate-400">
        No measurements match the current filters.
      </div>
    );
  }

  return (
    <div
      id={MEASUREMENT_TABLE_REGION_ID}
      data-testid="matrix-map-measurement-table-scroll"
      role="region"
      aria-label="Measurement rows"
      tabIndex={0}
      // The table fills the space left in the workbench (no fixed height cap). The whole map tab is
      // print:hidden (MatrixDashboard.tsx), so nothing here prints; see
      // docs/PRINT_CLIPPING_BACKLOG_2026_08_16.md for why no print reset belongs here.
      className="min-h-[9rem] flex-1 overflow-auto rounded-lg border border-slate-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 dark:border-slate-700"
      style={{ scrollbarGutter: 'stable both-edges' }}
    >
      <table className="min-w-[640px] w-full text-left text-xs">
        <thead className="text-slate-600 dark:text-slate-300">
          <tr>
            {headers.map((header) => (
              <th
                key={header}
                scope="col"
                className="sticky top-0 z-10 bg-slate-100 px-2 py-2 font-semibold dark:bg-slate-900"
              >
                {header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
          {entries.map(({ row, key, position }) => {
            const open = openKey === key;
            const source = sourceIndex.get(sourceKeyOf(row.source_dra_id));
            const sourceName = source ? sourceLabel(source) : '';
            const cue = rowCueText(row.source_dra_id, rowsRelease);
            const keepCue = cue !== '' && (showRowCues || rowsRelease.status === 'pending' || rowsRelease.status === 'unknown');
            const display = formatMeasurementResult(row);
            return (
              <tr
                key={key}
                data-testid="matrix-map-measurement-row"
                aria-selected={open || undefined}
                className={cn(
                  'cursor-pointer bg-white align-top hover:bg-blue-50 dark:bg-slate-950 dark:hover:bg-blue-950/40',
                  open && 'bg-blue-50 dark:bg-blue-950/40',
                )}
                onClick={(event) => {
                  if (isPassiveRowClick(event)) return;
                  onToggle(key);
                }}
              >
                <td className="px-2 py-1.5 font-semibold text-slate-800 dark:text-slate-100">
                  {row.sample_station_id}
                </td>
                <td className="whitespace-nowrap px-2 py-1.5 text-slate-600 dark:text-slate-300">
                  {row.date_precision === 'undated' || row.event_date === null ? (
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-500 dark:bg-slate-800 dark:text-slate-400">
                      undated
                    </span>
                  ) : (
                    row.event_date
                  )}
                </td>
                <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">{row.substance_display_name}</td>
                <td className="whitespace-nowrap px-2 py-1.5 text-slate-600 dark:text-slate-300">
                  <ResultCell display={display} />
                </td>
                <td className="whitespace-nowrap px-2 py-1.5 text-slate-600 dark:text-slate-300">{row.unit ?? ''}</td>
                {showMedium && (
                  <td className="px-2 py-1.5 capitalize text-slate-600 dark:text-slate-300">{row.medium}</td>
                )}
                <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">
                  <LocationCell location={locationOf(row)} />
                </td>
                {showSource && (
                  <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">
                    <span className="inline-flex max-w-[12rem] items-start gap-1">
                      {source && <SourceOrdinalBadge ordinal={source.ordinal} label={sourceName} />}
                      <span className="truncate" aria-hidden={source ? true : undefined}>
                        {sourceName}
                      </span>
                    </span>
                  </td>
                )}
                <td className="px-2 py-1.5 text-slate-600 dark:text-slate-300">
                  <span className="inline-flex flex-wrap items-center gap-1">
                    {/* Persistent row attribution: the compact source badge stays on every row; the
                        named Source column appears only when the rows have more than one source. */}
                    {!showSource && source && <SourceOrdinalBadge ordinal={source.ordinal} />}
                    <button
                      type="button"
                      id={recordButtonId('measurements', key)}
                      data-testid="matrix-map-row-details"
                      aria-label={`Details for row ${position}: ${row.substance_display_name || 'substance not named'}, ${row.sample_station_id}, ${displayDate(row)}`}
                      aria-expanded={open}
                      aria-controls={recordRegionId('measurements')}
                      onClick={(event) => {
                        event.stopPropagation();
                        onToggle(key);
                      }}
                      className="rounded border border-blue-300 px-1.5 py-0.5 text-[10px] font-semibold text-blue-700 hover:bg-blue-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 dark:border-blue-700 dark:text-blue-200"
                    >
                      Details
                    </button>
                    {keepCue && <RowCue text={cue} testId="matrix-map-row-release-cue" />}
                  </span>
                </td>
              </tr>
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
    // Never fall back to the internal sample id: it would become a display name and accessible label.
    sample_station_id: stringField(row.sample_station_id) || stringField(row.station_id) || 'Sample not named',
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
    // Keep a received empty title as received (shown as a blank under Technical details).
    source_dra_title: typeof row.source_dra_title === 'string' ? row.source_dra_title : nullableString(row.dra_title),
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

/**
 * Unambiguous content identity of a row: every field of the normalized row, in a fixed order (JSON, so
 * two rows share it only when they are identical in every field).
 */
const MEASUREMENT_KEY_FIELDS: ReadonlyArray<keyof MeasurementRow> = [
  'measurement_id', 'sample_id', 'sample_display_name', 'sample_station_id', 'sample_event_id', 'event_date',
  'date_precision', 'medium', 'substance_id', 'substance_key', 'substance_display_name', 'value', 'unit',
  'detection_limit', 'qualifier', 'censored', 'coordinate_quality_tier', 'classification', 'source_dra_id',
  'source_dra_title', 'source_dra_citation',
];
function measurementContentKey(row: MeasurementRow): string {
  return JSON.stringify(MEASUREMENT_KEY_FIELDS.map((field) => row[field]));
}

/**
 * Stable record keys over ALL filtered rows. A measurement id that occurs once is the key. A missing or
 * repeated id uses the full content identity, so a reorder in a refresh can never rebind open details
 * to a different record; only rows identical in every field share a base and get an occurrence suffix
 * (rebinding between identical rows shows identical content).
 */
export function measurementRowKeys(rows: readonly MeasurementRow[]): string[] {
  const idCounts = new Map<string, number>();
  for (const row of rows) {
    if (row.measurement_id) idCounts.set(row.measurement_id, (idCounts.get(row.measurement_id) ?? 0) + 1);
  }
  return uniqueRowKeys(rows, (row) =>
    row.measurement_id && idCounts.get(row.measurement_id) === 1 ? `id:${row.measurement_id}` : `row:${measurementContentKey(row)}`,
  );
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
  // null (no verified location) must NOT be coerced to 'low' (which would read "Manual"). An
  // unrecognised tier is not a verified location either: it becomes null, so the location display
  // fails closed (conflict / unavailable, or "No location" only for a confirmed unlocated sample) and
  // never claims a quality or offers Show on map. The tier is used only by this panel's display.
  if (value === null || value === undefined) return null;
  return value === 'high' || value === 'medium' || value === 'low' ? value : null;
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
