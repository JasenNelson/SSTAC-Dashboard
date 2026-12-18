'use client';

// N1 coverage view (Matrix Options -> Interactive Map -> right panel, "Coverage" state).
// Shows recorded SOURCE POSITIONS (measured / not analyzed / printed less-than / printed token whose
// meaning is not established), never as measurements: no value column, no statistics, and a source
// NA never renders a number. A printed token is never counted or labelled as not analyzed.
//
// Plain ASCII only (code point <= 127).

import { useMemo, useState } from 'react';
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
import { buildReleaseControlMap, MAX_EXPORT_SELECTED_SAMPLE_IDS, releaseNotesFor } from '@/lib/matrix-map/s8-release';
import { useMatrixMapCoverageStore } from '@/stores/matrix-map/coverageStore';

const COVERAGE_HEADERS = [
  'Sample',
  'Date',
  'Analyte (as printed)',
  'Catalog substance',
  'Status',
  'Printed / stored',
  'Source DRA',
  'Release notes',
] as const;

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

export function coverageSummaryText(c: CoverageKindCounts): string {
  return `Recorded source positions for this selection: ${c.measured} measured, ${c.not_analyzed} not analyzed (as printed in the source), ${c.printed_less_than} printed less-than${uninterpretedPart(c.printed_uninterpreted)}. Only sources whose table positions were recorded appear here; for other sources a missing analyte is unknown. Source positions not yet loaded (pending or deferred) are not shown.`;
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
}

export function MatrixMapCoverageView({ expectedKey, sampleIds, isAdmin }: Props) {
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

  const releaseByDra = useMemo(
    () => buildReleaseControlMap(payload?.release_controlled_dras ?? []),
    [payload],
  );

  if (status === 'overcap') return <StateBox testId="matrix-map-coverage-overcap" tone="amber">{COVERAGE_OVERCAP_TEXT}</StateBox>;
  // Only an answer for the CURRENT key is shown; anything else is a pending state.
  const fresh = expectedKey !== null && heldKey === expectedKey;
  if (!fresh || status === 'idle' || status === 'loading') {
    return <StateBox testId="matrix-map-coverage-loading">Loading coverage records...</StateBox>;
  }
  if (status === 'unavailable' || status === 'absent' || !payload) {
    return (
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
      </StateBox>
    );
  }

  const unfiltered = payload.counts_by_kind.unfiltered;
  const unfilteredTotal = coverageTotal(unfiltered);
  const filtersActive = kinds.length > 0 || columns.length > 0;
  const pageCount = Math.max(1, Math.ceil(payload.filtered_total / COVERAGE_PAGE_SIZE));
  const currentPage = Math.min(page, pageCount - 1);
  const titleByDra = new Map<string, string>();
  for (const row of payload.positions) {
    if (row.source_dra_id && row.source_dra_title) titleByDra.set(row.source_dra_id, row.source_dra_title);
  }
  const exportCapped = sampleIds.length > MAX_EXPORT_SELECTED_SAMPLE_IDS;

  return (
    <div data-testid="matrix-map-coverage-view" className="flex flex-1 min-h-0 flex-col gap-3">
      <div className="space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3 dark:border-slate-700 dark:bg-slate-900/30">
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

      {unfilteredTotal > 0 && (
        <div data-testid="matrix-map-coverage-summary" className="space-y-1 text-xs text-slate-600 dark:text-slate-300">
          <p>{coverageSummaryText(unfiltered)}</p>
          {payload.counts_by_dra.length > 1 && (
            <ul data-testid="matrix-map-coverage-per-dra" className="list-disc pl-4">
              {payload.counts_by_dra.map((dra) => (
                <li key={dra.source_dra_id}>
                  {titleByDra.get(dra.source_dra_id) ?? dra.source_dra_id}: {dra.measured} measured, {dra.not_analyzed} not analyzed, {dra.printed_less_than} printed less-than{uninterpretedPart(dra.printed_uninterpreted)}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {isAdmin && (
        <div className="space-y-2">
          <button
            type="button"
            onClick={() => void exportCoverageRows({ sampleIds, kinds, columns, setIsExporting, setExportError })}
            disabled={payload.filtered_total === 0 || isExporting || exportCapped}
            className={cn(
              'w-full rounded-md px-3 py-2 text-xs font-semibold',
              payload.filtered_total === 0 || isExporting || exportCapped
                ? 'cursor-not-allowed bg-slate-100 text-slate-400 dark:bg-slate-800 dark:text-slate-500'
                : 'bg-slate-900 text-white hover:bg-slate-700 dark:bg-slate-100 dark:text-slate-900 dark:hover:bg-white',
            )}
          >
            {isExporting ? 'Exporting...' : 'Export coverage CSV'}
          </button>
          {exportCapped && (
            <p data-testid="matrix-map-coverage-export-cap" className="text-xs text-amber-700 dark:text-amber-300">
              {COVERAGE_EXPORT_CAP_TEXT}
            </p>
          )}
          <p data-testid="matrix-map-coverage-export-note" className="text-[11px] text-slate-500 dark:text-slate-400">
            {COVERAGE_EXPORT_NOTE}
          </p>
          {exportError && <p className="text-xs text-red-600 dark:text-red-400">{exportError}</p>}
        </div>
      )}

      {unfilteredTotal === 0 ? (
        <StateBox testId="matrix-map-coverage-empty">{COVERAGE_EMPTY_TEXT}</StateBox>
      ) : payload.filtered_total === 0 ? (
        <StateBox testId="matrix-map-coverage-empty-filtered">No recorded source positions match the current coverage filters.</StateBox>
      ) : (
        <>
          <div
            data-testid="matrix-map-coverage-table-scroll"
            className="min-h-[200px] flex-1 overflow-auto rounded-lg border border-slate-200 dark:border-slate-700"
          >
            <table className="min-w-[1080px] text-left text-xs">
              <thead className="text-slate-600 dark:text-slate-300">
                <tr>
                  {COVERAGE_HEADERS.map((header) => (
                    <th key={header} className="sticky top-0 z-10 bg-slate-100 px-2 py-2 font-semibold dark:bg-slate-900">
                      {header}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {payload.positions.map((row) => {
                  const isReleaseControlled = row.source_dra_id !== null && row.source_dra_id in releaseByDra;
                  return (
                    <tr key={row.source_occurrence_id} className="bg-white dark:bg-slate-950">
                      <td className="px-2 py-2 font-semibold text-slate-800 dark:text-slate-100">{row.sample_station_id}</td>
                      <td className="px-2 py-2 text-slate-600 dark:text-slate-300">
                        {row.date_precision === 'undated' || row.event_date === null ? 'undated' : row.event_date}
                      </td>
                      <td className="px-2 py-2 text-slate-600 dark:text-slate-300" title={row.source_table_label}>
                        {row.printed_analyte}
                      </td>
                      <td className="px-2 py-2 text-slate-600 dark:text-slate-300">
                        {row.substance_display_name || row.substance_key || COVERAGE_NO_BINDING_TEXT}
                      </td>
                      <td className="px-2 py-2 text-slate-600 dark:text-slate-300">{COVERAGE_STATUS_LABEL[row.position_kind]}</td>
                      <td className="px-2 py-2 text-slate-600 dark:text-slate-300">{printedStoredText(row)}</td>
                      <td className="px-2 py-2 text-slate-600 dark:text-slate-300">
                        {row.source_dra_title ?? row.source_dra_id ?? ''}
                        {isReleaseControlled && (
                          <span
                            data-testid="matrix-map-coverage-release-controlled-marker"
                            className="ml-1 rounded bg-amber-100 px-1 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-amber-800 dark:bg-amber-900/40 dark:text-amber-200"
                          >
                            Release-controlled
                          </span>
                        )}
                      </td>
                      <td className="px-2 py-2 text-slate-600 dark:text-slate-300">
                        {releaseNotesFor(row.source_dra_id, releaseByDra)}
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
        </>
      )}
    </div>
  );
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
