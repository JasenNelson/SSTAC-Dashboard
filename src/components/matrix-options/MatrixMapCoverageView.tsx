'use client';

// N1 coverage view (Matrix Options -> Interactive Map -> right panel, "Coverage" state).
// Shows recorded SOURCE POSITIONS (measured / not analyzed / printed less-than / printed token whose
// meaning is not established), never as measurements: no value column, no statistics, and a source
// NA never renders a number. A printed token is never counted or labelled as not analyzed.
//
// Plain ASCII only (code point <= 127).

import React, { useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { ChevronDown, ChevronUp } from 'lucide-react';
import { cn } from '@/utils/cn';
import {
  COVERAGE_PAGE_SIZE,
  COVERAGE_MAX_SELECTED_IDS,
  COVERAGE_STATUS_LABEL,
  analyteAxisOf,
  columnFilterValue,
  type CoverageKindCounts,
  type PositionKind,
  type SourcePositionRow,
} from '@/lib/matrix-map/coverage';
import { buildReleaseControlMap, MAX_EXPORT_SELECTED_SAMPLE_IDS, type RowsReleaseState } from '@/lib/matrix-map/s8-release';
import { useMatrixMapCoverageStore } from '@/stores/matrix-map/coverageStore';
import {
  MatrixMapSourceSummary,
  ReleaseBadges,
  RowCue,
  SourceDetailsBody,
  SourceOrdinalBadge,
  releaseVocabularyApplies,
  rowCueText,
  sharedRowCue,
  sourceDescriptor,
  sourceKeyOf,
  sourceLabel,
  sourceReleaseOf,
  type SourceSummaryItem,
  type SummaryLine,
} from './MatrixMapSourceSummary';
import { resolveSampleLocation, type SampleLocationLookup, type SampleLocationState } from './sampleLocation';
import {
  DetailSection,
  FieldList,
  LocationDetail,
  RecordDetailRegion,
  isPassiveRowClick,
  recordButtonId,
  recordRegionId,
  uniqueRowKeys,
  useRecordDisclosure,
} from './MatrixMapRecordDetail';
import { useMatrixMapSelectionStore } from '@/stores/matrix-map/selectionStore';

/** Coverage headers; Source only when more than one source is in the response. */
export function coverageHeaders(showSource: boolean): string[] {
  return [
    'Sample',
    'Date',
    'Analyte (as printed)',
    'Catalog substance',
    'Status',
    'Printed / stored',
    ...(showSource ? ['Source'] : []),
    'Details',
  ];
}

const COVERAGE_TABLE_REGION_ID = 'matrix-map-coverage-table-region';
const COVERAGE_FILTERS_PANEL_ID = 'matrix-map-coverage-filters-panel';
const COVERAGE_EXPORT_NOTE_ID = 'matrix-map-coverage-export-note';

const KIND_CHIPS: ReadonlyArray<{ label: string; kind: PositionKind | null }> = [
  { label: 'All', kind: null },
  { label: 'Measured', kind: 'MEASURED' },
  { label: 'Not analyzed', kind: 'NOT_ANALYZED' },
  { label: 'Printed less-than', kind: 'PRINTED_LESS_THAN' },
  { label: 'Printed token', kind: 'PRINTED_UNINTERPRETED' },
];

/** Total of every kind (a printed token is a recorded position, never dropped from the total). */
export function coverageTotal(c: CoverageKindCounts): number {
  return c.measured + c.not_analyzed + c.printed_less_than + c.printed_uninterpreted;
}

/** Appended only when present, so S8-only selections render exactly as before. */
function uninterpretedPart(n: number): string {
  return n > 0 ? `, ${n} printed ${n === 1 ? 'token' : 'tokens'} (meaning not established)` : '';
}

export const COVERAGE_EMPTY_TEXT = 'No recorded source positions for this selection.';
export const COVERAGE_UNAVAILABLE_TEXT = 'Coverage records unavailable';
export const COVERAGE_OVERCAP_TEXT = `Coverage records unavailable for more than ${COVERAGE_MAX_SELECTED_IDS} samples`;
export const COVERAGE_NO_BINDING_TEXT = 'No catalog binding for this record';
export const COVERAGE_EXPORT_CAP_TEXT =
  `Coverage CSV export is limited to ${MAX_EXPORT_SELECTED_SAMPLE_IDS} selected samples.`;

export const COVERAGE_EXPORT_NOTE =
  `The CSV exports the filtered records of up to ${MAX_EXPORT_SELECTED_SAMPLE_IDS} selected samples. A cell starting with '-', '=', '+', '@', a tab or a carriage return is prefixed with an apostrophe.`;

export const COVERAGE_TITLE_NOT_ON_PAGE = 'title not shown on this page';
export const COVERAGE_SOURCE_SCOPE_TEXT =
  'Sources of all recorded positions in this selection (all pages). Titles come only from the records on the current page.';

/**
 * Source entries for the Coverage view. The source list and release state come from the whole
 * response (counts_by_dra is unfiltered; release_controlled_dras travels with it); titles are known
 * only for sources that appear on the current page, and that is labelled, never inferred.
 */
export function coverageSourceItems(
  countsByDra: ReadonlyArray<{ source_dra_id: string } & Partial<CoverageKindCounts>>,
  pageRows: ReadonlyArray<{ source_dra_id: string | null; source_dra_title: string | null }>,
): SourceSummaryItem[] {
  // Every distinct title per source id on this page (never one picked silently; see buildSourceIndex).
  const titles = new Map<string, (string | null)[]>();
  const onPage = new Set<string>();
  for (const row of pageRows) {
    const key = sourceKeyOf(row.source_dra_id);
    onPage.add(key);
    const received = typeof row.source_dra_title === 'string' ? row.source_dra_title : null;
    const list = titles.get(key) ?? [];
    if (!list.includes(received)) list.push(received);
    titles.set(key, list);
  }
  const items = new Map<string, SourceSummaryItem>();
  const records = new Map<string, number>();
  for (const dra of countsByDra) {
    if (typeof dra.measured === 'number') {
      records.set(sourceKeyOf(dra.source_dra_id), coverageTotal(dra as CoverageKindCounts));
    }
  }
  const add = (draId: string | null) => {
    const key = sourceKeyOf(draId);
    if (items.has(key)) return;
    const pageTitles = titles.get(key) ?? [];
    const title = pageTitles.find((t): t is string => t !== null && t.trim() !== '') ?? null;
    items.set(key, {
      key,
      ordinal: items.size + 1,
      draId,
      title,
      citation: null,
      rowCount: 0,
      sampleCount: null,
      medium: null,
      titles: pageTitles,
      recordCount: records.get(key),
      // "Not shown on this page" only when the source truly has no record on this page; a source
      // that is on the page without a title is simply untitled.
      titleNote: draId !== null && title === null && !onPage.has(key) ? COVERAGE_TITLE_NOT_ON_PAGE : undefined,
    });
  };
  for (const dra of countsByDra) add(dra.source_dra_id);
  for (const row of pageRows) add(row.source_dra_id);
  return Array.from(items.values());
}

/**
 * The always-visible count line: the selection's recorded positions by kind (unfiltered), and, only
 * while coverage filters are active, the separate number of filtered matches.
 */
export function coverageScopeText(c: CoverageKindCounts, filteredTotal: number, filtersActive: boolean): string {
  const base = `Selection: ${coverageTotal(c)} recorded source positions (${c.measured} measured, ${c.not_analyzed} not analyzed, ${c.printed_less_than} printed less-than${uninterpretedPart(c.printed_uninterpreted)}).`;
  return filtersActive ? `${base} ${filteredTotal} match the current coverage filters.` : base;
}

export const COVERAGE_INCOMPLETE_TEXT =
  'Coverage may be incomplete; a missing result is not proof the analyte is absent.';

/** Always-visible Coverage warnings, from the unfiltered counts (never from page rows or text). */
export function coverageWarnings(c: CoverageKindCounts, sharedCue: string | null): SummaryLine[] {
  const out: SummaryLine[] = [];
  if (c.printed_less_than > 0 && c.printed_uninterpreted > 0) {
    out.push({ key: 'printed', text: 'Printed less-than values and printed tokens are shown as printed: not as detection limits, and tokens have no established meaning.' });
  } else if (c.printed_less_than > 0) {
    out.push({ key: 'printed', text: 'Printed less-than values are shown as printed, not as detection limits.' });
  } else if (c.printed_uninterpreted > 0) {
    out.push({ key: 'printed', text: 'Printed tokens are shown as printed; their meaning is not established.' });
  }
  out.push({ key: 'incomplete', text: COVERAGE_INCOMPLETE_TEXT });
  if (sharedCue === null) {
    out.push({ key: 'release-mixed', text: 'Release restrictions differ between sources; each affected record is marked in its Details column.' });
  }
  return out;
}

/** The "Printed / stored" cell text for one position. A NOT_ANALYZED position never shows a number. */
export function printedStoredText(row: SourcePositionRow): string {
  if (row.position_kind === 'MEASURED') {
    const stored = [row.stored_measurement_value, row.stored_measurement_unit]
      .filter((part): part is string => part !== null && part !== '')
      .join(' ');
    const extras: string[] = [];
    if (row.stored_measurement_qualifier) extras.push(`qualifier ${row.stored_measurement_qualifier}`);
    if (row.stored_measurement_censored === 'true') extras.push('censored');
    return [`${row.printed_text}; stored ${stored}`.trimEnd(), ...extras].join('; ');
  }
  if (row.position_kind === 'PRINTED_LESS_THAN') {
    return `${row.printed_text}${row.printed_unit ? ` ${row.printed_unit}` : ''} (printed)`;
  }
  if (row.position_kind === 'PRINTED_UNINTERPRETED') {
    return `${row.printed_text}${row.printed_unit ? ` ${row.printed_unit}` : ''} (printed; meaning not established)`;
  }
  return row.printed_text;
}

/** Facet group heading: unchanged for column-axis sources; names rows when a transposed table is present. */
export function analyteFacetHeading(sourceAnalyteIds: readonly string[]): string {
  return sourceAnalyteIds.some((id) => analyteAxisOf(id) === 'row') ? 'Analyte column or row' : 'Analyte column';
}

interface Props {
  expectedKey: string | null;
  sampleIds: string[];
  isAdmin: boolean;
  /** See MatrixMapRightPanel: locations for the current snapshot, or null (fail closed). */
  locationLookup?: SampleLocationLookup | null;
  /** Told whether a record details area is open (the panel makes the controls it covers inert). */
  onRecordOpenChange?: (open: boolean) => void;
  /**
   * The panel's slot that is the FIRST child of the workbench body (display: contents). The details
   * region is rendered there, so its sticky anchor is constrained by the scrolling body itself, not by
   * this view's own box. Without a slot (standalone use) it renders inline.
   */
  detailSlot?: HTMLElement | null;
  /** "Sources and notes" open state held by the panel (kept across pages and reloads). */
  summaryExpanded?: boolean;
  onSummaryExpandedChange?: (expanded: boolean) => void;
}

/**
 * Catalog substance label: the catalog display name only. A binding without a display name says so;
 * the internal catalog key is never shown.
 */
export function coverageCatalogLabel(row: Pick<SourcePositionRow, 'substance_display_name' | 'substance_key'>): string {
  if (row.substance_display_name) return row.substance_display_name;
  return row.substance_key ? 'Catalog name not provided' : COVERAGE_NO_BINDING_TEXT;
}

/** Display label for a position's sample: never blank and never the internal id. */
export function coverageSampleLabel(row: Pick<SourcePositionRow, 'sample_station_id'>): string {
  return row.sample_station_id.trim() === '' ? 'Sample not named' : row.sample_station_id;
}

/** Location of a recorded position's sample; Coverage reports only located / unlocated. */
export function coverageLocationOf(
  lookup: SampleLocationLookup | null,
  row: Pick<SourcePositionRow, 'sample_id' | 'coordinate_state'>,
): SampleLocationState {
  if (row.coordinate_state === 'located') return resolveSampleLocation(lookup, row.sample_id, 'located');
  if (row.coordinate_state === 'unlocated') return resolveSampleLocation(lookup, row.sample_id, null);
  return { state: 'unavailable', reason: 'The location state received for this record is not recognised.' };
}

export function MatrixMapCoverageView({
  expectedKey,
  sampleIds,
  isAdmin,
  locationLookup = null,
  onRecordOpenChange,
  detailSlot = null,
  summaryExpanded,
  onSummaryExpandedChange,
}: Props) {
  const status = useMatrixMapCoverageStore((s) => s.status);
  const heldKey = useMatrixMapCoverageStore((s) => s.key);
  const payload = useMatrixMapCoverageStore((s) => s.payload);
  const kinds = useMatrixMapCoverageStore((s) => s.kinds);
  const columns = useMatrixMapCoverageStore((s) => s.columns);
  const page = useMatrixMapCoverageStore((s) => s.page);
  const setKinds = useMatrixMapCoverageStore((s) => s.setKinds);
  const setColumns = useMatrixMapCoverageStore((s) => s.setColumns);
  const setPage = useMatrixMapCoverageStore((s) => s.setPage);
  const resetFilters = useMatrixMapCoverageStore((s) => s.resetFilters);
  const retry = useMatrixMapCoverageStore((s) => s.retry);
  const [isExporting, setIsExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const requestPanToSample = useMatrixMapSelectionStore((s) => s.requestPanToSample);

  const releaseByDra = useMemo(
    () => buildReleaseControlMap(payload?.release_controlled_dras ?? []),
    [payload],
  );
  const coverageRelease = useMemo<RowsReleaseState>(() => ({ status: 'ok', byDraId: releaseByDra }), [releaseByDra]);
  const sourceItems = useMemo(
    () => (payload ? coverageSourceItems(payload.counts_by_dra, payload.positions) : []),
    [payload],
  );
  const fresh = expectedKey !== null && heldKey === expectedKey;
  const showable = fresh && status === 'ok' && payload !== null;
  const reloading = status === 'loading' || status === 'idle' || (!fresh && status !== 'overcap');
  const positionKeys = useMemo(
    () => (payload ? uniqueRowKeys(payload.positions, (row) => row.source_occurrence_id) : []),
    [payload],
  );
  // While coverage reloads the open record is kept (shown as refreshing, never with old values).
  const availableKeys = useMemo<ReadonlySet<string> | 'loading'>(
    () => (reloading ? 'loading' : new Set(showable ? positionKeys : [])),
    [positionKeys, reloading, showable],
  );
  // Uniform statement over every source in the whole response (counts_by_dra is unfiltered) and any
  // source on the current page, so an inconsistent payload can never hide a restricted source.
  const sharedCue = useMemo(() => {
    if (!payload) return '';
    const ids = new Set<string | null>(payload.counts_by_dra.map((dra) => dra.source_dra_id));
    for (const row of payload.positions) ids.add(row.source_dra_id);
    return sharedRowCue(Array.from(ids), coverageRelease);
  }, [coverageRelease, payload]);
  const disclosure = useRecordDisclosure(
    'coverage',
    // Selection, filters and page only: a release reload (which changes expectedKey) is a refresh of
    // the same record, never a context change.
    `${sampleIds.join('|')}::${kinds.join(',')}::${columns.join(',')}::${page}`,
    availableKeys,
    COVERAGE_TABLE_REGION_ID,
  );
  const recordOpen = disclosure.openKey !== null;
  useEffect(() => {
    onRecordOpenChange?.(recordOpen);
  }, [onRecordOpenChange, recordOpen]);
  useEffect(() => () => onRecordOpenChange?.(false), [onRecordOpenChange]);
  const sourceByKey = new Map(sourceItems.map((item) => [item.key, item]));
  const openIndex = !showable || disclosure.openKey === null ? -1 : positionKeys.indexOf(disclosure.openKey);
  const openRow = openIndex >= 0 && payload ? payload.positions[openIndex] : null;
  const region = (
    <RecordDetailRegion
      scope="coverage"
      gapCancel="-mb-1.5"
      open={disclosure.openKey !== null}
      title={openRow ? `${openRow.printed_analyte} at ${coverageSampleLabel(openRow)}, ${coverageDate(openRow)}` : 'Refreshing this record'}
      onClose={disclosure.close}
    >
      {disclosure.openKey !== null && !openRow && (
        <p data-testid="matrix-map-coverage-record-refreshing">Loading the current values for this record.</p>
      )}
      {openRow && (
        <CoverageRecordBody
          row={openRow}
          source={sourceByKey.get(sourceKeyOf(openRow.source_dra_id)) ?? null}
          release={coverageRelease}
          location={coverageLocationOf(locationLookup, openRow)}
          onShowOnMap={() => requestPanToSample(openRow.sample_id)}
        />
      )}
    </RecordDetailRegion>
  );
  // Every state keeps the (possibly hidden) details region mounted, so aria-controls stays valid and
  // a reload never unmounts an open record's focus target.
  const placedRegion = detailSlot ? createPortal(region, detailSlot) : region;
  const shell = (content: React.ReactNode) => (
    <div className="flex flex-1 min-h-0 flex-col gap-1.5">
      {placedRegion}
      {content}
    </div>
  );

  if (status === 'overcap') return shell(<StateBox testId="matrix-map-coverage-overcap" tone="amber">{COVERAGE_OVERCAP_TEXT}</StateBox>);
  // Only an answer for the CURRENT key is shown; anything else is a pending state.
  if (!fresh || status === 'idle' || status === 'loading') {
    return shell(<StateBox testId="matrix-map-coverage-loading">Loading coverage records...</StateBox>);
  }
  if (status === 'unavailable' || status === 'absent' || !payload) {
    return shell(
      <StateBox testId="matrix-map-coverage-unavailable" tone="amber">
        <p>{COVERAGE_UNAVAILABLE_TEXT}</p>
        {status === 'unavailable' && (
          <button
            type="button"
            onClick={retry}
            className="mt-2 rounded-md border border-amber-400 px-2 py-1 text-xs font-semibold"
          >
            Retry
          </button>
        )}
      </StateBox>,
    );
  }

  const unfiltered = payload.counts_by_kind.unfiltered;
  const unfilteredTotal = coverageTotal(unfiltered);
  const filtersActive = kinds.length > 0 || columns.length > 0;
  const pageCount = Math.max(1, Math.ceil(payload.filtered_total / COVERAGE_PAGE_SIZE));
  const currentPage = Math.min(page, pageCount - 1);
  const exportCapped = sampleIds.length > MAX_EXPORT_SELECTED_SAMPLE_IDS;
  const showSource = sourceItems.length > 1;
  const headers = coverageHeaders(showSource);
  const warnings = coverageWarnings(unfiltered, sharedCue);
  const notes: SummaryLine[] = [];
  if (sharedCue !== null && sharedCue !== '') notes.push({ key: 'release-all', text: `All recorded positions in this selection: ${sharedCue}.` });
  notes.push({ key: 'printed', text: 'Printed text and units are shown exactly as printed.' });
  notes.push({ key: 'recorded', text: 'Only sources whose table positions were recorded appear here; for other sources a missing analyte is unknown. Source positions not yet loaded (pending or deferred) are not shown.' });
  notes.push({ key: 'titles', text: COVERAGE_SOURCE_SCOPE_TEXT });
  if (payload.counts_by_dra.length > 1) {
    notes.push({ key: 'per-source', text: (
      <>
        Recorded positions by source:
        <ul data-testid="matrix-map-coverage-per-dra" className="list-disc pl-4">
          {payload.counts_by_dra.map((dra) => (
            <li key={dra.source_dra_id}>
              {perDraLabel(sourceByKey.get(sourceKeyOf(dra.source_dra_id)))}: {dra.measured} measured, {dra.not_analyzed} not analyzed, {dra.printed_less_than} printed less-than{uninterpretedPart(dra.printed_uninterpreted)}
            </li>
          ))}
        </ul>
      </>
    ) });
  }
  if (isAdmin) {
    notes.push({ key: 'export', text: <span data-testid="matrix-map-coverage-export-note">{COVERAGE_EXPORT_NOTE}</span> });
  }
  const activeParts = [
    ...kinds.map((kind) => KIND_CHIPS.find((chip) => chip.kind === kind)?.label ?? kind),
    ...(columns.length > 0 ? [`${columns.length} ${columns.length === 1 ? 'analyte' : 'analytes'}`] : []),
  ];

  return (
    <div data-testid="matrix-map-coverage-view" className="flex flex-1 min-h-0 flex-col gap-1.5">
      {/* Record details (portalled to the workbench body's first-child slot when available). */}
      {placedRegion}
      <div inert={recordOpen || undefined} className="shrink-0 space-y-1">
      {/* One toolbar row: the coverage filters disclosure (with its active cue) and the CSV export; the
          expanded filter panel opens below it at full width. */}
      <div className="rounded-lg border border-slate-200 bg-slate-50 dark:border-slate-700 dark:bg-slate-900/30">
        <div className="flex items-center gap-2 pr-1">
        <button
          type="button"
          data-testid="matrix-map-coverage-filters-toggle"
          aria-expanded={filtersOpen}
          aria-controls={COVERAGE_FILTERS_PANEL_ID}
          onClick={() => setFiltersOpen(!filtersOpen)}
          className="flex min-w-0 flex-1 items-center justify-between gap-2 px-3 py-2 text-left text-xs font-semibold uppercase tracking-wider text-slate-500 hover:text-slate-700 dark:text-slate-400 dark:hover:text-slate-200"
        >
          <span>
            Coverage filters
            {filtersActive && (
              <span data-testid="matrix-map-coverage-filters-active" className="normal-case tracking-normal text-blue-700 dark:text-blue-300">
                {' '}(Active: {activeParts.join(', ')})
              </span>
            )}
          </span>
          {filtersOpen ? <ChevronUp className="h-4 w-4 shrink-0" aria-hidden="true" /> : <ChevronDown className="h-4 w-4 shrink-0" aria-hidden="true" />}
        </button>
        {isAdmin && (
          <button
            type="button"
            onClick={() => void exportCoverageRows({ sampleIds, kinds, columns, setIsExporting, setExportError })}
            disabled={payload.filtered_total === 0 || isExporting || exportCapped}
            aria-describedby={COVERAGE_EXPORT_NOTE_ID}
            className={cn(
              'shrink-0 rounded-md px-3 py-2 text-xs font-semibold',
              payload.filtered_total === 0 || isExporting || exportCapped
                ? 'cursor-not-allowed bg-slate-100 text-slate-400 dark:bg-slate-800 dark:text-slate-500'
                : 'bg-slate-900 text-white hover:bg-slate-700 dark:bg-slate-100 dark:text-slate-900 dark:hover:bg-white',
            )}
          >
            {isExporting ? 'Exporting...' : 'Export coverage CSV'}
          </button>
        )}
        {/* The export note is the button's description (always present); it is also listed, visibly,
            under Sources and notes. */}
        {isAdmin && <span id={COVERAGE_EXPORT_NOTE_ID} className="sr-only">{COVERAGE_EXPORT_NOTE}</span>}
        </div>
        <div id={COVERAGE_FILTERS_PANEL_ID} hidden={!filtersOpen} className="space-y-2 border-t border-slate-200 p-3 dark:border-slate-700">
        <div>
          <p className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">Status</p>
          <div className="flex flex-wrap gap-1">
            {KIND_CHIPS.map((chip) => {
              const selected = chip.kind === null ? kinds.length === 0 : kinds.length === 1 && kinds[0] === chip.kind;
              return (
                <button
                  key={chip.label}
                  type="button"
                  aria-pressed={selected}
                  onClick={() => setKinds(chip.kind === null ? [] : [chip.kind])}
                  className={cn(
                    'rounded-md border px-2 py-1 text-[11px] font-semibold',
                    selected
                      ? 'border-blue-500 bg-blue-50 text-blue-700 dark:bg-blue-950 dark:text-blue-200'
                      : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-300',
                  )}
                >
                  {chip.label}
                </button>
              );
            })}
          </div>
        </div>
        {payload.column_facets.length > 0 && (
          <div>
            <p className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              {analyteFacetHeading(payload.column_facets.map((f) => f.source_analyte_id))}
            </p>
            <div
              role="group"
              aria-label="Analytes"
              className="max-h-32 overflow-y-auto rounded-md border border-slate-100 bg-white dark:border-slate-800 dark:bg-slate-950"
            >
              {payload.column_facets.map((facet) => {
                const value = columnFilterValue(facet.source_table_id, facet.source_analyte_id);
                const label = facet.bound_catalog_names.length > 0
                  ? `${facet.printed_label} [bound records: ${facet.bound_catalog_names.join(', ')}]`
                  : facet.printed_label;
                return (
                  <label
                    key={value}
                    title={facet.source_table_label}
                    className="flex cursor-pointer items-center gap-2 border-b border-slate-100 px-2 py-1.5 text-xs text-slate-700 last:border-b-0 dark:border-slate-800 dark:text-slate-200"
                  >
                    <input
                      type="checkbox"
                      className="h-3 w-3"
                      checked={columns.includes(value)}
                      onChange={(event) =>
                        setColumns(event.target.checked ? [...columns, value] : columns.filter((c) => c !== value))
                      }
                    />
                    <span>{label}</span>
                  </label>
                );
              })}
            </div>
          </div>
        )}
        {filtersActive && (
          <button
            type="button"
            onClick={resetFilters}
            className="text-xs font-semibold text-blue-600 hover:text-blue-800 dark:text-blue-300 dark:hover:text-blue-100"
          >
            Clear coverage filters
          </button>
        )}
        </div>
      </div>
      {isAdmin && exportCapped && (
        <p data-testid="matrix-map-coverage-export-cap" className="text-xs text-amber-700 dark:text-amber-300">
          {COVERAGE_EXPORT_CAP_TEXT}
        </p>
      )}
      {isAdmin && exportError && <p className="text-xs text-red-600 dark:text-red-400">{exportError}</p>}
      </div>

      {unfilteredTotal > 0 && (
        <MatrixMapSourceSummary
          scope="coverage"
          testId="matrix-map-coverage-source-summary"
          heading="Sources in this view"
          scopeText={<span data-testid="matrix-map-coverage-summary">{coverageScopeText(unfiltered, payload.filtered_total, filtersActive)}</span>}
          items={sourceItems}
          release={coverageRelease}
          warnings={warnings}
          notes={notes}
          inert={recordOpen}
          expanded={summaryExpanded}
          onExpandedChange={onSummaryExpandedChange}
        />
      )}

      {unfilteredTotal === 0 ? (
        // No summary is shown without recorded positions, so the coverage limit is stated here.
        <StateBox testId="matrix-map-coverage-empty">
          <p>{COVERAGE_EMPTY_TEXT}</p>
          <p data-testid="matrix-map-coverage-empty-limit" className="mt-1 font-medium text-amber-900 dark:text-amber-100">{COVERAGE_INCOMPLETE_TEXT}</p>
        </StateBox>
      ) : payload.filtered_total === 0 ? (
        <StateBox testId="matrix-map-coverage-empty-filtered">No recorded source positions match the current coverage filters.</StateBox>
      ) : (
        // Inert while a record's details are open (see the Measurements table).
        <div className="contents" inert={recordOpen || undefined} data-testid="matrix-map-coverage-table-block">
          <div
            id={COVERAGE_TABLE_REGION_ID}
            data-testid="matrix-map-coverage-table-scroll"
            role="region"
            aria-label="Coverage records"
            tabIndex={0}
            className="min-h-[9rem] flex-1 overflow-auto rounded-lg border border-slate-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 dark:border-slate-700"
          >
            <table className="min-w-[760px] w-full text-left text-xs">
              <thead className="text-slate-600 dark:text-slate-300">
                <tr>
                  {headers.map((header) => (
                    <th key={header} scope="col" className="sticky top-0 z-10 whitespace-nowrap bg-slate-100 px-2 py-2 font-semibold dark:bg-slate-900">
                      {header}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {payload.positions.map((row, i) => {
                  const key = positionKeys[i];
                  const open = disclosure.openKey === key;
                  const source = sourceByKey.get(sourceKeyOf(row.source_dra_id));
                  const sourceName = source ? sourceLabel(source) : '';
                  const cue = rowCueText(row.source_dra_id, coverageRelease);
                  const position = currentPage * COVERAGE_PAGE_SIZE + i + 1;
                  return (
                    <tr
                      key={key}
                      data-testid="matrix-map-coverage-row"
                      aria-selected={open || undefined}
                      className={cn(
                        'cursor-pointer bg-white align-top hover:bg-blue-50 dark:bg-slate-950 dark:hover:bg-blue-950/40',
                        open && 'bg-blue-50 dark:bg-blue-950/40',
                      )}
                      onClick={(event) => {
                        if (isPassiveRowClick(event)) return;
                        disclosure.toggle(key);
                      }}
                    >
                      <td className="whitespace-nowrap px-2 py-1.5 font-semibold text-slate-800 dark:text-slate-100">{coverageSampleLabel(row)}</td>
                      <td className="whitespace-nowrap px-2 py-1.5 text-slate-600 dark:text-slate-300">{coverageDate(row)}</td>
                      <td className="min-w-[8rem] px-2 py-1.5 text-slate-600 dark:text-slate-300">{row.printed_analyte}</td>
                      <td className="min-w-[8rem] px-2 py-1.5 text-slate-600 dark:text-slate-300">
                        {coverageCatalogLabel(row)}
                      </td>
                      <td className="min-w-[7rem] px-2 py-1.5 text-slate-600 dark:text-slate-300">{COVERAGE_STATUS_LABEL[row.position_kind]}</td>
                      <td className="whitespace-nowrap px-2 py-1.5 text-slate-600 dark:text-slate-300">{printedStoredText(row)}</td>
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
                      <td className="min-w-[6.5rem] px-2 py-1.5 text-slate-600 dark:text-slate-300">
                        <span className="inline-flex flex-wrap items-center gap-1">
                          {/* Persistent row attribution (see the Measurements table). */}
                          {!showSource && source && <SourceOrdinalBadge ordinal={source.ordinal} />}
                          <button
                            type="button"
                            id={recordButtonId('coverage', key)}
                            data-testid="matrix-map-coverage-row-details"
                            aria-label={`Details for record ${position}: ${row.printed_analyte}, ${coverageSampleLabel(row)}, ${coverageDate(row)}`}
                            aria-expanded={open}
                            aria-controls={recordRegionId('coverage')}
                            onClick={(event) => {
                              event.stopPropagation();
                              disclosure.toggle(key);
                            }}
                            className="rounded border border-blue-300 px-1.5 py-0.5 text-[10px] font-semibold text-blue-700 hover:bg-blue-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 dark:border-blue-700 dark:text-blue-200"
                          >
                            Details
                          </button>
                          {sharedCue === null && <RowCue text={cue} testId="matrix-map-coverage-row-release-cue" />}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
            <button
              type="button"
              disabled={currentPage <= 0}
              onClick={() => setPage(currentPage - 1)}
              className="rounded-md border border-slate-200 px-2 py-1 disabled:opacity-40 dark:border-slate-700"
            >
              Previous
            </button>
            <span data-testid="matrix-map-coverage-page">
              Page {currentPage + 1} of {pageCount} ({payload.filtered_total} records)
            </span>
            <button
              type="button"
              disabled={currentPage >= pageCount - 1}
              onClick={() => setPage(currentPage + 1)}
              className="rounded-md border border-slate-200 px-2 py-1 disabled:opacity-40 dark:border-slate-700"
            >
              Next
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function coverageDate(row: Pick<SourcePositionRow, 'date_precision' | 'event_date'>): string {
  return row.date_precision === 'undated' || row.event_date === null ? 'undated' : row.event_date;
}

function asPrinted(value: string | null): string {
  if (value === null) return 'Not provided';
  return value === '' ? 'Blank' : value;
}

/**
 * Record details for one recorded source position. Printed fields are shown exactly as received;
 * nothing here passes through the measurement result formatter.
 */
function CoverageRecordBody({
  row,
  source,
  release,
  location,
  onShowOnMap,
}: {
  row: SourcePositionRow;
  source: SourceSummaryItem | null;
  release: RowsReleaseState;
  location: SampleLocationState;
  onShowOnMap: () => void;
}) {
  const items = source ? [source] : [];
  const showRelease = releaseVocabularyApplies(items, release);
  const { kind, dra } = sourceReleaseOf(row.source_dra_id, release);
  const fields: Array<{ label: string; value: string; testId?: string }> = [
    { label: 'Status', value: COVERAGE_STATUS_LABEL[row.position_kind] },
    { label: 'Analyte as printed', value: row.printed_analyte },
    { label: 'Catalog substance', value: coverageCatalogLabel(row) },
    { label: 'Printed text', value: asPrinted(row.printed_text), testId: 'matrix-map-coverage-record-printed' },
    { label: 'Printed unit', value: asPrinted(row.printed_unit) },
  ];
  if (row.printed_threshold !== null) {
    fields.push({ label: 'Printed threshold', value: `${row.printed_threshold} (as printed; detection-limit meaning not established)` });
  }
  if (row.position_kind === 'MEASURED') {
    fields.push(
      { label: 'Stored value', value: asPrinted(row.stored_measurement_value) },
      { label: 'Stored unit', value: asPrinted(row.stored_measurement_unit) },
      { label: 'Stored qualifier', value: asPrinted(row.stored_measurement_qualifier) },
      { label: 'Stored censoring', value: asPrinted(row.stored_measurement_censored) },
    );
  }
  fields.push(
    { label: 'Date', value: coverageDate(row) },
    { label: 'Source table', value: row.source_table_label },
    { label: 'Source page', value: String(row.source_page) },
  );
  return (
    <>
      <DetailSection heading="Recorded position">
        <FieldList fields={fields} />
      </DetailSection>
      <LocationDetail scope="coverage" location={location} onShowOnMap={onShowOnMap} />
      <DetailSection heading="Source">
        {source ? (
          <>
            <p className="flex flex-wrap items-center gap-1.5">
              <SourceOrdinalBadge ordinal={source.ordinal} />
              <span className="font-semibold">{sourceLabel(source)}</span>
              <span className="text-[11px] text-slate-500 dark:text-slate-400">{sourceDescriptor(source, 'coverage')}</span>
            </p>
            {showRelease && <div className="mt-1"><ReleaseBadges kind={kind} dra={dra} /></div>}
            <SourceDetailsBody
              item={source}
              scope="coverage"
              release={release}
              showRelease={showRelease}
              caveatTestId="matrix-map-coverage-record-caveat-text"
            />
          </>
        ) : (
          <p>Source not recorded.</p>
        )}
      </DetailSection>
    </>
  );
}

function perDraLabel(item: SourceSummaryItem | undefined): string {
  if (!item) return 'Source';
  const label = sourceLabel(item);
  return item.title === null && item.titleNote ? `${label} (${item.titleNote})` : label;
}

function StateBox({ children, testId, tone }: { children: React.ReactNode; testId: string; tone?: 'amber' }) {
  return (
    <div
      data-testid={testId}
      className={cn(
        'rounded-lg border p-4 text-xs',
        tone === 'amber'
          ? 'border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950/30 dark:text-amber-100'
          : 'border-slate-200 text-slate-500 dark:border-slate-700 dark:text-slate-400',
      )}
    >
      {children}
    </div>
  );
}

async function exportCoverageRows({
  sampleIds,
  kinds,
  columns,
  setIsExporting,
  setExportError,
}: {
  sampleIds: string[];
  kinds: PositionKind[];
  columns: string[];
  setIsExporting: (value: boolean) => void;
  setExportError: (value: string | null) => void;
}) {
  if (typeof window === 'undefined' || sampleIds.length === 0 || sampleIds.length > MAX_EXPORT_SELECTED_SAMPLE_IDS) return;
  setIsExporting(true);
  setExportError(null);
  try {
    const response = await fetch('/api/matrix-map/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        export_type: 'coverage',
        selected_sample_ids: sampleIds,
        coverage_filters: { kinds, columns },
      }),
    });
    if (response.status === 409) {
      throw new Error('Coverage export refused: the data changed while exporting; try again.');
    }
    if (!response.ok) throw new Error('Coverage export failed.');
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    const disposition = response.headers.get('content-disposition') ?? '';
    const filenameMatch = /filename="([^"]+)"/.exec(disposition);
    anchor.href = url;
    anchor.download = filenameMatch?.[1] ?? 'matrix-map-coverage.csv';
    anchor.click();
    URL.revokeObjectURL(url);
  } catch (err) {
    setExportError(err instanceof Error ? err.message : 'Coverage export failed.');
  } finally {
    setIsExporting(false);
  }
}
