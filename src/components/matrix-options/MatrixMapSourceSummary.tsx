'use client';

// Source summary for the Measurement Workbench (Measurements and Coverage views).
//
// Release text (hold, statistics exclusion, caveat) used to repeat in full on every table row. It
// is now shown ONCE per source here, keyed by source identity (source_dra_id) within the current
// response -- never by title alone, so two sources that share a title stay separate. Rows carry a
// short ordinal badge that points back to their source entry, plus the visible hold / exclusion
// cue. The complete, unaltered caveat and attribution sit in a native <details> element per entry
// (one keyboard action: Enter or Space on its summary), and a row's "Caveat" button is a standard
// disclosure (aria-expanded / aria-controls) that shows the same content in a detail row directly
// under that row. Focus stays on the button, so no scrolling or focus move is needed (project
// scroll-authority rule: no raw scroll APIs in matrix-options product code).
//
// Release state is taken only from the release map read with the rows (RowsReleaseState). Pending
// and unknown states are labelled and never shown as "no release control". Release vocabulary is
// shown only when it applies: in a deployment without release control ('baseline'), or when no
// source in scope is release-controlled, the summary carries attribution only (unchanged look for
// ordinary data, including every member view of non-controlled data). No internal ids are rendered
// as labels.
//
// Plain ASCII only (code point <= 127).

import { cn } from '@/utils/cn';
import type { ReleaseControlledDra } from '@/app/(dashboard)/matrix-map/types';
import type { RowsReleaseState } from '@/lib/matrix-map/s8-release';

export const NO_SOURCE_KEY = '__no_source__';
export const UNTITLED_SOURCE_LABEL = 'Untitled source';
export const NO_SOURCE_LABEL = 'Source not recorded';
export const NO_RELEASE_CONTROL_LABEL = 'No release control recorded';
export const RELEASE_PENDING_LABEL = 'Checking release state';
export const RELEASE_UNKNOWN_LABEL = 'Release state unknown';

export interface SourceRowLike {
  source_dra_id: string | null;
  source_dra_title: string | null;
  source_dra_citation?: string | null;
}

export interface SourceEntry {
  key: string;
  ordinal: number;
  draId: string | null;
  title: string | null;
  citation: string | null;
  rowCount: number;
}

export type SourceIndex = Map<string, SourceEntry>;

export function sourceKeyOf(draId: string | null): string {
  return draId === null ? NO_SOURCE_KEY : draId;
}

/**
 * Index the sources of a row set in first-appearance order. Keyed by source id; a title is
 * attribution only (the first non-empty title / citation seen for that id is kept).
 */
export function buildSourceIndex(rows: readonly SourceRowLike[]): SourceIndex {
  const index: SourceIndex = new Map();
  for (const row of rows) {
    const key = sourceKeyOf(row.source_dra_id);
    let entry = index.get(key);
    if (!entry) {
      entry = {
        key,
        ordinal: index.size + 1,
        draId: row.source_dra_id,
        title: null,
        citation: null,
        rowCount: 0,
      };
      index.set(key, entry);
    }
    entry.rowCount += 1;
    if (entry.title === null && row.source_dra_title) entry.title = row.source_dra_title;
    const citation = row.source_dra_citation ?? null;
    if (entry.citation === null && citation) entry.citation = citation;
  }
  return index;
}

/**
 * Display label. A title that is merely not available in this scope (titleNote set, e.g. Coverage
 * titles known only for the current page) is never called "untitled": it reads "Source N".
 */
export function sourceLabel(
  entry: Pick<SourceEntry, 'draId' | 'title' | 'ordinal'> & { titleNote?: string },
): string {
  if (entry.draId === null) return NO_SOURCE_LABEL;
  if (entry.title !== null) return entry.title;
  return entry.titleNote ? `Source ${entry.ordinal}` : UNTITLED_SOURCE_LABEL;
}

export type SourceReleaseKind = 'controlled' | 'none' | 'pending' | 'unknown';

export function sourceReleaseOf(
  draId: string | null,
  release: RowsReleaseState,
): { kind: SourceReleaseKind; dra: ReleaseControlledDra | null } {
  if (release.status === 'pending') return { kind: 'pending', dra: null };
  if (release.status === 'unknown') return { kind: 'unknown', dra: null };
  // A row without a source is never excluded from statistics (isStatsExcludedRow), so it is shown
  // the same way as any other source without release control.
  if (draId !== null && release.status === 'ok' && draId in release.byDraId) {
    return { kind: 'controlled', dra: release.byDraId[draId] };
  }
  return { kind: 'none', dra: null };
}

/** True when release wording applies to this scope: a state is pending/unknown, or a source is controlled. */
export function releaseVocabularyApplies(
  items: ReadonlyArray<{ draId: string | null }>,
  release: RowsReleaseState,
): boolean {
  if (release.status === 'pending' || release.status === 'unknown') return true;
  if (release.status !== 'ok') return false;
  return items.some((item) => item.draId !== null && item.draId in release.byDraId);
}

/** Short per-row release cue: the approved hold / exclusion wording, without the caveat text. */
export function rowReleaseCue(dra: ReleaseControlledDra): string {
  const parts: string[] = [];
  if (dra.on_hold) parts.push('Held');
  if (dra.statistics_mode === 'S3') parts.push('Excluded from statistics');
  return parts.join('; ');
}

export function hasCaveat(dra: ReleaseControlledDra | null): boolean {
  return Boolean(dra && dra.release_caveat && dra.release_caveat.trim() !== '');
}

/**
 * DOM id for a row's caveat detail row (aria-controls target); scope keeps the two tables apart.
 * Collision-free: letters and digits are kept, every other character (including '_') becomes
 * _<hex code>_, so two different row keys never share an id.
 */
export function rowCaveatDetailId(scope: 'measurements' | 'coverage', rowKey: string): string {
  const encoded = Array.from(rowKey)
    .map((ch) => (/^[A-Za-z0-9]$/.test(ch) ? ch : `_${ch.codePointAt(0)!.toString(16)}_`))
    .join('');
  return `matrix-map-${scope}-caveat-${encoded}`;
}

const BADGE = 'rounded px-1 py-0.5 text-[10px] font-semibold uppercase tracking-wide';
const AMBER = 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200';
const SLATE = 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300';

/**
 * Ordinal badge used both in the summary and on table rows. On rows (label given) the screen-reader
 * text names the source; in the summary (no label) it reads only "Source N" because the visible
 * title follows.
 */
export function SourceOrdinalBadge({ ordinal, label }: { ordinal: number; label?: string }) {
  return (
    <span
      data-testid="matrix-map-source-ordinal"
      title={label}
      className="inline-flex min-w-[1.5rem] justify-center rounded border border-slate-300 px-1 text-[10px] font-semibold text-slate-700 dark:border-slate-600 dark:text-slate-200"
    >
      <span aria-hidden="true">{ordinal}</span>
      <span className="sr-only">{label ? `Source ${ordinal}: ${label}` : `Source ${ordinal}`}</span>
    </span>
  );
}

export function ReleaseBadges({ kind, dra }: { kind: SourceReleaseKind; dra: ReleaseControlledDra | null }) {
  if (kind === 'controlled' && dra) {
    return (
      <span className="inline-flex flex-wrap gap-1">
        <span className={cn(BADGE, AMBER)}>Release-controlled</span>
        {dra.on_hold && <span className={cn(BADGE, AMBER)}>Held</span>}
        {dra.statistics_mode === 'S3' && <span className={cn(BADGE, AMBER)}>Excluded from statistics</span>}
        {hasCaveat(dra) && <span className={cn(BADGE, AMBER)}>Caveat applies</span>}
      </span>
    );
  }
  const text =
    kind === 'pending' ? RELEASE_PENDING_LABEL : kind === 'unknown' ? RELEASE_UNKNOWN_LABEL : NO_RELEASE_CONTROL_LABEL;
  return <span className={cn(BADGE, kind === 'none' ? SLATE : AMBER)}>{text}</span>;
}

export interface SourceSummaryItem extends SourceEntry {
  /** Set when the title is not available in this response scope (e.g. only the current page). */
  titleNote?: string;
}

function SourceDetailsBody({
  item,
  scope,
  kind,
  dra,
  showRelease,
  caveatTestId,
}: {
  item: SourceSummaryItem;
  scope: 'measurements' | 'coverage';
  kind: SourceReleaseKind;
  dra: ReleaseControlledDra | null;
  showRelease: boolean;
  caveatTestId: string;
}) {
  return (
    <dl className="mt-1 space-y-1 pl-3">
      <div>
        <dt className="font-semibold">Source title</dt>
        <dd className="whitespace-pre-wrap">
          {item.draId === null
            ? NO_SOURCE_LABEL
            : item.title ?? (item.titleNote ? `Not available: ${item.titleNote}` : 'Not provided in this response')}
        </dd>
      </div>
      {scope === 'measurements' && (
        <div>
          <dt className="font-semibold">Citation</dt>
          <dd className="whitespace-pre-wrap">{item.citation ?? 'Not provided in this response'}</dd>
        </div>
      )}
      {showRelease && (
        <div>
          <dt className="font-semibold">Release caveat</dt>
          <dd data-testid={caveatTestId} className="whitespace-pre-wrap">
            {kind === 'controlled'
              ? hasCaveat(dra) ? dra!.release_caveat : 'No release caveat recorded'
              : kind === 'none'
                ? NO_RELEASE_CONTROL_LABEL
                : kind === 'pending'
                  ? RELEASE_PENDING_LABEL
                  : RELEASE_UNKNOWN_LABEL}
          </dd>
        </div>
      )}
    </dl>
  );
}

/**
 * Content of a row's caveat detail row: the source's release cues plus its complete caveat and
 * attribution (same content as the summary entry's details). Rendered only for a release-controlled
 * row whose caveat is not blank, so release wording always applies here.
 */
export function RowCaveatDetail({
  item,
  scope,
  release,
}: {
  item: SourceSummaryItem;
  scope: 'measurements' | 'coverage';
  release: RowsReleaseState;
}) {
  const { kind, dra } = sourceReleaseOf(item.draId, release);
  return (
    <div data-testid="matrix-map-row-caveat-detail" className="space-y-1 text-[11px] text-slate-700 dark:text-slate-200">
      <p className="font-semibold">
        Source {item.ordinal}: {sourceLabel(item)}
      </p>
      <ReleaseBadges kind={kind} dra={dra} />
      <SourceDetailsBody
        item={item}
        scope={scope}
        kind={kind}
        dra={dra}
        showRelease
        caveatTestId="matrix-map-row-caveat-text"
      />
    </div>
  );
}

export function MatrixMapSourceSummary({
  scope,
  heading,
  scopeText,
  items,
  release,
  testId,
}: {
  scope: 'measurements' | 'coverage';
  heading: string;
  scopeText: string;
  items: readonly SourceSummaryItem[];
  release: RowsReleaseState;
  testId: string;
}) {
  if (items.length === 0) return null;
  const showRelease = releaseVocabularyApplies(items, release);
  return (
    <section
      data-testid={testId}
      aria-label={heading}
      className="shrink-0 space-y-2 rounded-lg border border-slate-200 bg-white p-3 text-xs dark:border-slate-700 dark:bg-slate-900/30"
    >
      <div>
        <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
          {heading} ({items.length})
        </p>
        <p className="text-[11px] text-slate-500 dark:text-slate-400">{scopeText}</p>
      </div>
      <ul className="max-h-48 space-y-2 overflow-y-auto">
        {items.map((item) => {
          const label = sourceLabel(item);
          const { kind, dra } = sourceReleaseOf(item.draId, release);
          return (
            <li
              key={item.key}
              data-testid="matrix-map-source-entry"
              className="space-y-1 border-b border-slate-100 pb-2 last:border-b-0 last:pb-0 dark:border-slate-800"
            >
              <div className="flex flex-wrap items-start gap-1.5">
                <SourceOrdinalBadge ordinal={item.ordinal} />
                <span className="font-semibold text-slate-800 dark:text-slate-100">{label}</span>
                {item.titleNote && (
                  <span className="text-[11px] text-slate-500 dark:text-slate-400">({item.titleNote})</span>
                )}
                {scope === 'measurements' && (
                  <span className="text-[11px] text-slate-500 dark:text-slate-400">
                    {item.rowCount} {item.rowCount === 1 ? 'row' : 'rows'}
                  </span>
                )}
              </div>
              {showRelease && <ReleaseBadges kind={kind} dra={dra} />}
              <details
                data-testid="matrix-map-source-details"
                className="text-[11px] text-slate-600 dark:text-slate-300"
              >
                <summary className="cursor-pointer font-semibold text-blue-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 dark:text-blue-300">
                  {showRelease ? 'Full caveat and attribution' : 'Attribution'}
                </summary>
                <SourceDetailsBody
                  item={item}
                  scope={scope}
                  kind={kind}
                  dra={dra}
                  showRelease={showRelease}
                  caveatTestId="matrix-map-source-caveat"
                />
              </details>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
