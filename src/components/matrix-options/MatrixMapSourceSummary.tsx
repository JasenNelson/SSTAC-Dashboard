'use client';

// Compact "Sources and notes" summary for the Measurement Workbench (Measurements and Coverage
// views), and the shared source / release helpers used by both tables.
//
// Sources are keyed by source identity (source_dra_id) within the current response -- never by title,
// so two sources that share a title stay separate ("Source 1", "Source 2"). A plain title is shown
// verbatim; a machine-style title (file name, path, hash, internal key, underscore token) or a missing
// one is shown as the local label "Source N" with a descriptor taken only from the rows in this
// response (uniform medium, sample and row / record counts). Titles and citations are never parsed.
// The complete, unaltered title, citation and release caveat are always available under
// "Technical details" in each source's details.
//
// Release state is taken only from the release map read with the rows (RowsReleaseState). The summary
// starts collapsed; its always-visible part states each restriction once (for every source, or naming
// the affected sources), plus every warning. "On hold" is said only for a verified hold; "Excluded from
// statistics" is stated independently for statistics mode S3; a caveat is stated independently of both.
// Rows carry a compact cue only when the rows differ, or when the release state is pending / unknown.
//
// No raw scroll APIs (project scroll-authority rule). Plain ASCII only (code point <= 127).

import { useState, type ReactNode } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';
import { cn } from '@/utils/cn';
import type { ReleaseControlledDra } from '@/app/(dashboard)/matrix-map/types';
import type { RowsReleaseState } from '@/lib/matrix-map/s8-release';

export const NO_SOURCE_KEY = '__no_source__';
export const NO_SOURCE_LABEL = 'Source not recorded';
export const NO_RELEASE_CONTROL_LABEL = 'No release control recorded';
export const RELEASE_PENDING_LABEL = 'Checking release state';
export const RELEASE_UNKNOWN_LABEL = 'Release state unknown';
export const ON_HOLD_LABEL = 'On hold';
export const EXCLUDED_FROM_STATISTICS_LABEL = 'Excluded from statistics';
export const RELEASE_CONTROLLED_LABEL = 'Release-controlled';
export const NOT_PROVIDED_TEXT = 'Not provided in this response';

export interface SourceRowLike {
  source_dra_id: string | null;
  source_dra_title: string | null;
  source_dra_citation?: string | null;
  sample_id?: string;
  medium?: string;
}

export interface SourceEntry {
  key: string;
  ordinal: number;
  draId: string | null;
  title: string | null;
  citation: string | null;
  rowCount: number;
  /** Distinct samples among the rows of this source, or null when not known (Coverage). */
  sampleCount: number | null;
  /** The medium shared by every row of this source; null when rows differ or it is not known. */
  medium: string | null;
  /** Every distinct title / citation received for this source id, in order, including blanks (never merged). */
  // A missing value (null) is recorded too, so rows that mix a value with none count as differing.
  titles?: readonly (string | null)[];
  citations?: readonly (string | null)[];
}

/** True when rows of one source id arrived with differing (or partly missing) titles or citations. */
export function hasMetadataConflict(entry: Pick<SourceEntry, 'titles' | 'citations'>): boolean {
  return (entry.titles?.length ?? 0) > 1 || (entry.citations?.length ?? 0) > 1;
}

export type SourceIndex = Map<string, SourceEntry>;

export const BLANK_TITLE_TEXT = 'Blank (an empty title was received)';
export const BLANK_CITATION_TEXT = 'Blank (an empty citation was received)';
export const NOT_PROVIDED_FOR_SOME_TEXT = 'Not provided for some rows of this source';

/** A received value as shown under Technical details: verbatim, or an explicit blank. */
function receivedText(value: string, blank: string): string {
  return value.trim() === '' ? blank : value;
}

export function sourceKeyOf(draId: string | null): string {
  return draId === null ? NO_SOURCE_KEY : draId;
}

/**
 * Index the sources of a row set in first-appearance order. Keyed by source id. Every distinct title
 * and citation received for an id is kept as received; when they differ the source is shown with its
 * local label and all values are listed (never one picked silently).
 */
export function buildSourceIndex(rows: readonly SourceRowLike[]): SourceIndex {
  const index: SourceIndex = new Map();
  const samples = new Map<string, Set<string>>();
  const media = new Map<string, { value: string | null; mixed: boolean }>();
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
        sampleCount: null,
        medium: null,
        titles: [],
        citations: [],
      };
      index.set(key, entry);
      samples.set(key, new Set());
    }
    entry.rowCount += 1;
    // The name candidate is the first title with visible text (a blank or space-only title is kept
    // only as a received value under Technical details, the same as in Coverage).
    if (entry.title === null && row.source_dra_title && row.source_dra_title.trim() !== '') entry.title = row.source_dra_title;
    const citation = row.source_dra_citation ?? null;
    if (entry.citation === null && citation) entry.citation = citation;
    const titles = entry.titles as (string | null)[];
    const citations = entry.citations as (string | null)[];
    // Received values are kept exactly, including an empty string (shown as a received blank).
    const receivedTitle = typeof row.source_dra_title === 'string' ? row.source_dra_title : null;
    if (!titles.includes(receivedTitle)) titles.push(receivedTitle);
    if (!citations.includes(citation)) citations.push(citation);
    if (typeof row.sample_id === 'string') samples.get(key)!.add(row.sample_id);
    if (typeof row.medium === 'string') {
      const m = media.get(key);
      if (!m) media.set(key, { value: row.medium, mixed: false });
      else if (m.value !== row.medium) m.mixed = true;
    }
  }
  for (const [key, entry] of index) {
    const set = samples.get(key)!;
    entry.sampleCount = set.size > 0 ? set.size : null;
    const m = media.get(key);
    entry.medium = m && !m.mixed && m.value !== '' ? m.value : null;
  }
  return index;
}

// Generic machine-style markers only (no source-specific rules): a path separator, a known file extension,
// a hexadecimal run of 8 or more mixing letters and digits, or of 16 or more (hash), a UUID, a token joined by underscores, a
// single whitespace-free token with a digit, hyphen or dot (slug, key, version or staging string),
// or a title that reads exactly like a local "Source N" label.
const MACHINE_STYLE_PATTERNS: readonly RegExp[] = [
  /[\\/]/,
  /\.(?:pdf|xlsx?|xlsm|csv|tsv|json|geojson|txt|docx?|md|zip|7z|gz|xml|html?|sql|py|ts|parquet|gpkg|shp|kml|kmz|tiff?|png|jpe?g)\b/i,
  /\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,}\b/i,
  /\b[0-9a-f]{16,}\b/i,
  /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i,
  /\S_\S/,
  /^source \d+$/i,
];

/** True when a title looks like a technical name rather than a readable title. */
export function isMachineStyleTitle(title: string): boolean {
  const trimmed = title.trim();
  if (trimmed === '') return true;
  if (!/\s/.test(trimmed) && /[\d.-]/.test(trimmed)) return true;
  return MACHINE_STYLE_PATTERNS.some((pattern) => pattern.test(trimmed));
}

/** The title to show as the source's name, or null when "Source N" must be used instead. */
export function displayTitleOf(entry: Pick<SourceEntry, 'title'>): string | null {
  if (entry.title === null) return null;
  return isMachineStyleTitle(entry.title) ? null : entry.title.trim();
}

/**
 * Display name (also used for tooltips and accessible labels): a plain title verbatim, otherwise the
 * local label "Source N". Never a technical name.
 */
export function sourceLabel(entry: Pick<SourceEntry, 'draId' | 'title' | 'ordinal' | 'titles'>): string {
  if (entry.draId === null) return NO_SOURCE_LABEL;
  if ((entry.titles?.length ?? 0) > 1) return `Source ${entry.ordinal}`;
  return displayTitleOf(entry) ?? `Source ${entry.ordinal}`;
}

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** Short verified descriptor from the rows in this response (medium when uniform, counts). */
export function sourceDescriptor(entry: SourceSummaryItem, scope: 'measurements' | 'coverage'): string {
  const parts: string[] = [];
  if (scope === 'measurements') {
    if (entry.medium) parts.push(entry.medium);
    if (entry.sampleCount !== null) parts.push(plural(entry.sampleCount, 'sample', 'samples'));
    parts.push(plural(entry.rowCount, 'row', 'rows'));
  } else if (entry.recordCount !== undefined) {
    parts.push(plural(entry.recordCount, 'recorded position', 'recorded positions'));
  }
  return parts.join(', ');
}

/** Why the name is "Source N", or null when the title itself is shown. */
export function titleStatusNote(entry: SourceSummaryItem): string | null {
  if (entry.draId === null) return null;
  if ((entry.titles?.length ?? 0) > 1) return 'differing or partly missing titles were received for this source, all shown in technical details';
  if (entry.title === null && entry.titles?.length === 1 && entry.titles[0] !== null) return 'the title received is blank';
  if (entry.title === null) return entry.titleNote ? `title ${entry.titleNote}` : 'title not provided in this response';
  return isMachineStyleTitle(entry.title) ? 'technical title, shown in technical details' : null;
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

/** Restriction parts of a release-controlled source (hold and S3 stated independently). */
export function restrictionParts(dra: ReleaseControlledDra): string[] {
  const parts: string[] = [];
  if (dra.on_hold === true) parts.push(ON_HOLD_LABEL);
  if (dra.statistics_mode === 'S3') parts.push(EXCLUDED_FROM_STATISTICS_LABEL);
  return parts;
}

/** Short per-row release cue: the approved hold / exclusion wording, without the caveat text. */
export function rowReleaseCue(dra: ReleaseControlledDra): string {
  return restrictionParts(dra).join('; ');
}

/**
 * Compact cue for one row under a release state: '' for ordinary rows (and for every row in a
 * deployment without release control), the restriction text for a controlled source (or
 * "Release-controlled" when it has none), and the pending / unknown label otherwise.
 */
export function rowCueText(draId: string | null, release: RowsReleaseState): string {
  const { kind, dra } = sourceReleaseOf(draId, release);
  if (kind === 'pending') return RELEASE_PENDING_LABEL;
  if (kind === 'unknown') return RELEASE_UNKNOWN_LABEL;
  if (kind === 'controlled' && dra) return rowReleaseCue(dra) || RELEASE_CONTROLLED_LABEL;
  return '';
}

/**
 * The cue shared by every row, or null when rows differ. Pending and unknown states always return
 * null: they are fail-closed states and every row keeps its own cue.
 */
export function sharedRowCue(draIds: ReadonlyArray<string | null>, release: RowsReleaseState): string | null {
  if (release.status === 'pending' || release.status === 'unknown') return null;
  if (draIds.length === 0) return '';
  const first = rowCueText(draIds[0], release);
  return draIds.every((id) => rowCueText(id, release) === first) ? first : null;
}

export function hasCaveat(dra: ReleaseControlledDra | null): boolean {
  return Boolean(dra && dra.release_caveat && dra.release_caveat.trim() !== '');
}

const BADGE = 'rounded px-1 py-0.5 text-[10px] font-semibold uppercase tracking-wide';
const AMBER = 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200';
const SLATE = 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300';

/** Compact row cue chip (rendered only when the cue is not empty). */
export function RowCue({ text, testId }: { text: string; testId: string }) {
  if (text === '') return null;
  return (
    <span data-testid={testId} className={cn(BADGE, AMBER, 'whitespace-normal')}>
      {text}
    </span>
  );
}

/**
 * Ordinal badge used in the summary, the record details and on table rows. With a label (the named
 * Source column, several sources) the screen-reader text and tooltip name the source; without one
 * (the summary, and the compact per-row badge of a single-source table) it reads only "Source N".
 */
export function SourceOrdinalBadge({ ordinal, label }: { ordinal: number; label?: string }) {
  return (
    <span
      data-testid="matrix-map-source-ordinal"
      title={label ? `Source ${ordinal}: ${label}` : undefined}
      className="inline-flex min-w-[1.5rem] shrink-0 justify-center rounded border border-slate-300 px-1 text-[10px] font-semibold text-slate-700 dark:border-slate-600 dark:text-slate-200"
    >
      <span aria-hidden="true">{ordinal}</span>
      <span className="sr-only">{label ? `Source ${ordinal}: ${label}` : `Source ${ordinal}`}</span>
    </span>
  );
}

/** Restriction badges, one element per statement (never concatenated into one string). */
export function ReleaseBadges({ kind, dra }: { kind: SourceReleaseKind; dra: ReleaseControlledDra | null }) {
  if (kind === 'controlled' && dra) {
    return (
      <span className="inline-flex flex-wrap gap-1">
        <span data-testid="matrix-map-source-badge" className={cn(BADGE, AMBER)}>{RELEASE_CONTROLLED_LABEL}</span>
        {restrictionParts(dra).map((part) => (
          <span key={part} data-testid="matrix-map-source-badge" className={cn(BADGE, AMBER)}>{part}</span>
        ))}
        {hasCaveat(dra) && <span data-testid="matrix-map-source-badge" className={cn(BADGE, AMBER)}>{CAVEAT_APPLIES_LABEL}</span>}
      </span>
    );
  }
  const text =
    kind === 'pending' ? RELEASE_PENDING_LABEL : kind === 'unknown' ? RELEASE_UNKNOWN_LABEL : NO_RELEASE_CONTROL_LABEL;
  return <span data-testid="matrix-map-source-badge" className={cn(BADGE, kind === 'none' ? SLATE : AMBER)}>{text}</span>;
}

export interface SourceSummaryItem extends SourceEntry {
  /** Set when the title is not available in this response scope (e.g. only the current page). */
  titleNote?: string;
  /** Coverage: number of recorded positions of this source in the whole response. */
  recordCount?: number;
}

function releaseCaveatText(kind: SourceReleaseKind, dra: ReleaseControlledDra | null): string {
  if (kind === 'controlled') return hasCaveat(dra) ? dra!.release_caveat! : 'No release caveat recorded';
  if (kind === 'none') return NO_RELEASE_CONTROL_LABEL;
  return kind === 'pending' ? RELEASE_PENDING_LABEL : RELEASE_UNKNOWN_LABEL;
}

/**
 * Source details: plain notes first (what applies, what is unavailable), then the complete, unaltered
 * title, citation and release caveat under "Technical details".
 */
export function SourceDetailsBody({
  item,
  scope,
  release,
  showRelease,
  caveatTestId,
}: {
  item: SourceSummaryItem;
  scope: 'measurements' | 'coverage';
  release: RowsReleaseState;
  showRelease: boolean;
  caveatTestId: string;
}) {
  const { kind, dra } = sourceReleaseOf(item.draId, release);
  const descriptor = sourceDescriptor(item, scope);
  const titleNote = titleStatusNote(item);
  const restrictions = kind === 'controlled' && dra ? restrictionParts(dra) : [];
  return (
    <div className="mt-1 space-y-2 pl-3">
      <ul className="list-disc space-y-0.5 pl-4">
        {descriptor !== '' && <li>In this view: {descriptor}.</li>}
        {titleNote && <li>Name shown as &quot;Source {item.ordinal}&quot;: {titleNote}.</li>}
        {hasMetadataConflict(item) && (
          <li data-testid="matrix-map-source-metadata-conflict">
            This source arrived with differing or partly missing titles or citations in this response; every value is listed below and none is chosen.
          </li>
        )}
        {showRelease && kind === 'controlled' && (
          <li>
            {restrictions.length > 0 ? `${restrictions.join('. ')}.` : 'Release-controlled; no hold or statistics exclusion recorded.'}
            {hasCaveat(dra) ? ' A release caveat applies (full text below).' : ''}
          </li>
        )}
        {showRelease && (kind === 'pending' || kind === 'unknown') && (
          <li>{kind === 'pending' ? 'Release state is still being checked.' : 'Release state could not be read.'}</li>
        )}
        {scope === 'coverage' && <li>Citation: not included in coverage records.</li>}
      </ul>
      <div>
        <p className="font-semibold">Technical details</p>
        <dl className="mt-1 space-y-1">
          <div>
            <dt className="font-semibold">Original title</dt>
            <dd className="whitespace-pre-wrap break-words" data-testid="matrix-map-source-original-title">
              {(item.titles?.length ?? 0) > 1 || (item.titles?.length === 1 && item.titles[0] !== null)
                ? item.titles!.map((t, i) => <span key={i} className="block">{t === null ? NOT_PROVIDED_FOR_SOME_TEXT : receivedText(t, BLANK_TITLE_TEXT)}</span>)
                : item.title ?? (item.draId === null
                  ? NO_SOURCE_LABEL
                  : item.titleNote ? `Not available: ${item.titleNote}` : NOT_PROVIDED_TEXT)}
            </dd>
          </div>
          {scope === 'measurements' && (
            <div>
              <dt className="font-semibold">Citation</dt>
              <dd className="whitespace-pre-wrap break-words" data-testid="matrix-map-source-citation">
                {(item.citations?.length ?? 0) > 1 || (item.citations?.length === 1 && item.citations[0] !== null)
                  ? item.citations!.map((c, i) => <span key={i} className="block">{c === null ? NOT_PROVIDED_FOR_SOME_TEXT : receivedText(c, BLANK_CITATION_TEXT)}</span>)
                  : item.citation ?? NOT_PROVIDED_TEXT}
              </dd>
            </div>
          )}
          {showRelease && (
            <div>
              <dt className="font-semibold">Release caveat</dt>
              <dd data-testid={caveatTestId} className="whitespace-pre-wrap break-words">
                {releaseCaveatText(kind, dra)}
              </dd>
            </div>
          )}
        </dl>
      </div>
    </div>
  );
}

/** Display names used by more than one source, mapped to the first ordinal that used them. */
function sharedNames(items: readonly SourceSummaryItem[]): Map<string, number> {
  const first = new Map<string, number>();
  const shared = new Map<string, number>();
  for (const item of items) {
    const label = sourceLabel(item);
    if (/^Source \d+$/.test(label)) continue;
    const seen = first.get(label);
    if (seen === undefined) first.set(label, item.ordinal);
    else shared.set(label, seen);
  }
  return shared;
}

/** A short line shown in the summary: a stable key and plain text (built from structured inputs, never parsed). */
export interface SummaryLine {
  key: string;
  text: ReactNode;
}

/** One release statement for the compact area, said once, for every source or for the named subset. */
export interface ReleaseCueGroup {
  label: string;
  /** Ordinals of the sources it applies to, or 'all' when every source in scope has it. */
  sources: 'all' | number[];
}

function sourcesText(ordinals: readonly number[]): string {
  return ordinals.length === 1 ? `Source ${ordinals[0]}` : `Sources ${ordinals.join(', ')}`;
}

/**
 * Release statements for the compact area, each once. Pending and unknown states apply to every row.
 * Otherwise each statement is evaluated per source, independently: hold, statistics exclusion and
 * caveat never imply one another, and "Release-controlled" is said only for a controlled source with
 * neither a hold nor an exclusion (the same rule as the row cue). A statement shared by every source is
 * said once without names; otherwise the affected sources are named. Nothing when no source in scope
 * is release-controlled (no release vocabulary for ordinary data).
 */
export function releaseCueGroups(items: readonly SourceSummaryItem[], release: RowsReleaseState): ReleaseCueGroup[] {
  if (items.length === 0) return [];
  if (release.status === 'pending') return [{ label: RELEASE_PENDING_LABEL, sources: 'all' }];
  if (release.status === 'unknown') return [{ label: RELEASE_UNKNOWN_LABEL, sources: 'all' }];
  const tests: ReadonlyArray<[string, (dra: ReleaseControlledDra) => boolean]> = [
    [RELEASE_CONTROLLED_LABEL, (dra) => restrictionParts(dra).length === 0],
    [ON_HOLD_LABEL, (dra) => dra.on_hold === true],
    [EXCLUDED_FROM_STATISTICS_LABEL, (dra) => dra.statistics_mode === 'S3'],
    [CAVEAT_APPLIES_LABEL, (dra) => hasCaveat(dra)],
  ];
  const groups: ReleaseCueGroup[] = [];
  for (const [label, applies] of tests) {
    const affected = items.filter((item) => {
      const { kind, dra } = sourceReleaseOf(item.draId, release);
      return kind === 'controlled' && dra !== null && applies(dra);
    });
    if (affected.length === 0) continue;
    groups.push({ label, sources: affected.length === items.length ? 'all' : affected.map((item) => item.ordinal) });
  }
  return groups;
}

/** Attribution problems, visible in the compact area: missing source, title or citation, differing metadata. */
export function attributionWarnings(items: readonly SourceSummaryItem[], scope: 'measurements' | 'coverage'): SummaryLine[] {
  const out: SummaryLine[] = [];
  const unit = scope === 'measurements' ? ['row', 'rows'] : ['recorded position', 'recorded positions'];
  for (const item of items) {
    if (item.draId !== null) continue;
    const n = scope === 'measurements' ? item.rowCount : item.recordCount;
    out.push({
      key: 'no-source',
      text: n !== undefined && n > 0 ? `Source not recorded for ${plural(n, unit[0], unit[1])}.` : 'Source not recorded for some records.',
    });
  }
  const untitled = items.filter((item) => item.draId !== null && item.title === null && !item.titleNote && !hasMetadataConflict(item));
  if (untitled.length > 0) out.push({ key: 'no-title', text: `Title blank or not provided: ${sourcesText(untitled.map((i) => i.ordinal))}.` });
  // Measurements rows carry a citation; a source whose citation is missing or blank is said so (Coverage
  // records never carry one, which its source details state).
  if (scope === 'measurements') {
    const uncited = items.filter((item) => item.draId !== null && !hasMetadataConflict(item)
      && (item.citation === null || item.citation.trim() === ''));
    if (uncited.length > 0) out.push({ key: 'no-citation', text: `Citation blank or not provided: ${sourcesText(uncited.map((i) => i.ordinal))}.` });
  }
  const conflicting = items.filter((item) => item.draId !== null && hasMetadataConflict(item));
  if (conflicting.length > 0) {
    out.push({ key: 'conflict', text: `Differing or partly missing titles or citations received: ${sourcesText(conflicting.map((i) => i.ordinal))}.` });
  }
  return out;
}

export const CAVEAT_APPLIES_LABEL = 'Caveat applies';
export const SOURCES_AND_NOTES_LABEL = 'Sources and notes';

/**
 * Compact source summary for both workbench views. Always visible, in one short area: the disclosure
 * "Sources and notes (N)", the scoped count line, each release statement once (named sources when they
 * differ) and every warning. The disclosure (a button with aria-expanded; keyboard and touch) reveals
 * the explanatory notes and the per-source list with each source's restrictions and its details. The
 * expanded part stays mounted (hidden when collapsed); only it scrolls (up to 40vh tall), and the
 * compact part is never clipped (when space is short the workbench body scrolls instead).
 */
export function MatrixMapSourceSummary({
  scope,
  heading,
  scopeText,
  items,
  release,
  testId,
  notes = [],
  warnings = [],
  inert = false,
  expanded: expandedProp,
  onExpandedChange,
}: {
  scope: 'measurements' | 'coverage';
  heading: string;
  /** The scoped count line (always visible). */
  scopeText: ReactNode;
  items: readonly SourceSummaryItem[];
  release: RowsReleaseState;
  testId: string;
  /** Explanatory notes, shown when expanded. */
  notes?: readonly SummaryLine[];
  /** Warnings, always visible (incomplete results, location problems, coverage limits). */
  warnings?: readonly SummaryLine[];
  /** True while the record details cover this summary (its controls are then not reachable). */
  inert?: boolean;
  /** Controlled open state (the panel keeps it across pages); uncontrolled (collapsed first) without it. */
  expanded?: boolean;
  onExpandedChange?: (expanded: boolean) => void;
}) {
  const [ownExpanded, setOwnExpanded] = useState(false);
  const expanded = expandedProp ?? ownExpanded;
  const setExpanded = (next: boolean) => {
    if (expandedProp === undefined) setOwnExpanded(next);
    onExpandedChange?.(next);
  };
  if (items.length === 0) return null;
  const showRelease = releaseVocabularyApplies(items, release);
  const shared = sharedNames(items);
  const cues = showRelease ? releaseCueGroups(items, release) : [];
  const allWarnings = [...attributionWarnings(items, scope), ...warnings];
  const regionId = `${testId}-details`;
  return (
    <section
      data-testid={testId}
      aria-labelledby={`${testId}-heading`}
      inert={inert || undefined}
      className="flex flex-col rounded-lg border border-slate-200 bg-white text-xs dark:border-slate-700 dark:bg-slate-900/30"
    >
      {/* The compact part never shrinks or scrolls: when space is short the workbench body scrolls. */}
      <div className="shrink-0 space-y-1 px-2 py-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <h4 id={`${testId}-heading`} className="m-0 text-xs font-semibold">
            <button
              type="button"
              data-testid={`${testId}-toggle`}
              aria-expanded={expanded}
              aria-controls={regionId}
              onClick={() => setExpanded(!expanded)}
              className="inline-flex min-h-[24px] items-center gap-1 rounded px-1 text-blue-700 hover:bg-blue-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 dark:text-blue-300 dark:hover:bg-blue-950/40"
            >
              {expanded ? <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" /> : <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />}
              {SOURCES_AND_NOTES_LABEL} ({items.length})
            </button>
          </h4>
          <span data-testid={`${testId}-scope`} className="text-[11px] text-slate-700 dark:text-slate-200">{scopeText}</span>
        {cues.length > 0 && (
          <ul data-testid={`${testId}-cues`} aria-label="Release restrictions" className="flex flex-wrap gap-1">
            {cues.map((cue) => (
              <li
                key={cue.label}
                data-testid="matrix-map-summary-cue"
                data-scope={cue.sources === 'all' ? 'all' : 'some'}
                className={cn(BADGE, AMBER, 'whitespace-normal')}
              >
                {cue.sources === 'all' ? cue.label : `${cue.label}: ${sourcesText(cue.sources)}`}
              </li>
            ))}
          </ul>
        )}
        </div>
        {allWarnings.length > 0 && (
          <ul data-testid={`${testId}-warnings`} className="space-y-0.5 text-[11px] font-medium text-amber-900 dark:text-amber-100">
            {allWarnings.map((line) => (
              <li key={line.key}>{line.text}</li>
            ))}
          </ul>
        )}
      </div>
      <div
        id={regionId}
        data-testid={`${testId}-expanded`}
        hidden={!expanded}
        className="max-h-[40vh] space-y-2 overflow-y-auto border-t border-slate-200 px-3 py-2 dark:border-slate-700"
      >
        {notes.length > 0 && (
          <ul data-testid={`${testId}-notes`} className="list-disc space-y-0.5 pl-4 text-[11px] text-slate-700 dark:text-slate-200">
            {notes.map((note) => (
              <li key={note.key}>{note.text}</li>
            ))}
          </ul>
        )}
        <h5 className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
          {heading}
        </h5>
        <ul className="space-y-2">
          {items.map((item) => {
            const label = sourceLabel(item);
            const sameAs = shared.get(label);
            const { kind, dra } = sourceReleaseOf(item.draId, release);
            const descriptor = sourceDescriptor(item, scope);
            return (
              <li
                key={item.key}
                data-testid="matrix-map-source-entry"
                className="space-y-1 border-b border-slate-100 pb-2 last:border-b-0 last:pb-0 dark:border-slate-800"
              >
                <div className="flex flex-wrap items-start gap-1.5">
                  <SourceOrdinalBadge ordinal={item.ordinal} />
                  <span data-testid="matrix-map-source-name" className="break-words font-semibold text-slate-800 dark:text-slate-100">
                    {label}
                  </span>
                  {descriptor !== '' && (
                    <span className="text-[11px] text-slate-500 dark:text-slate-400">{descriptor}</span>
                  )}
                  {sameAs !== undefined && sameAs !== item.ordinal && (
                    <span className="text-[11px] text-slate-500 dark:text-slate-400">(same title as Source {sameAs}; a different source)</span>
                  )}
                </div>
                {showRelease && <ReleaseBadges kind={kind} dra={dra} />}
                <details data-testid="matrix-map-source-details" className="text-[11px] text-slate-600 dark:text-slate-300">
                  <summary className="cursor-pointer font-semibold text-blue-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 dark:text-blue-300">
                    Source details
                  </summary>
                  <SourceDetailsBody
                    item={item}
                    scope={scope}
                    release={release}
                    showRelease={showRelease}
                    caveatTestId="matrix-map-source-caveat"
                  />
                </details>
              </li>
            );
          })}
        </ul>
      </div>
    </section>
  );
}
