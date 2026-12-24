'use client';

// Record details for the Measurement Workbench tables (Measurements and Coverage).
//
// A row click, or the row's own "Details" button, opens a persistent, wrapped, selectable detail
// area for exactly that record. The area hangs from a zero-height sticky anchor that is the FIRST
// flex child of the workbench body (Coverage renders it through a display: contents slot there). The body clips its overflow, but the browser may still scroll it (for
// example to reveal a focused row near the bottom); a sticky anchor stays at the body's visible top
// whatever that offset is, so the heading is visible as soon as the area opens, whatever the row's
// position or the window height. Its height is capped from the body's measured height. No scroll API
// is used (project scroll-authority rule; focus moves use preventScroll). Opening moves focus to the heading; Close or Escape returns focus
// to the row's button. The region is always in the DOM (hidden while closed) so every button's
// aria-controls names a valid, unique element. Reading never pans the map or changes the selection:
// only the separate "Show on map" action pans, and only for a located match that is in the map data
// currently loaded (the map can pan only to those).
//
// Plain ASCII only (code point <= 127).

import React, { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { cn } from '@/utils/cn';
import { X } from 'lucide-react';
import { COORD_TIER_CAPTION } from '@/lib/matrix-map/coordinate-provenance';
import { LOCATION_QUALITY_LABEL, type SampleLocationState } from './sampleLocation';

/** Collision-free DOM-safe encoding of a row key (letters and digits kept, others as _hex_). */
export function encodeKey(rowKey: string): string {
  return Array.from(rowKey)
    .map((ch) => (/^[A-Za-z0-9]$/.test(ch) ? ch : `_${ch.codePointAt(0)!.toString(16)}_`))
    .join('');
}

/** The scroll-free workbench body (tabIndex -1): the last-resort focus target when a record closes. */
export const WORKBENCH_BODY_ID = 'matrix-map-workbench-body';

export function recordRegionId(scope: 'measurements' | 'coverage'): string {
  return `matrix-map-${scope}-record-detail`;
}

export function recordButtonId(scope: 'measurements' | 'coverage', rowKey: string): string {
  return `matrix-map-${scope}-record-button-${encodeKey(rowKey)}`;
}

/**
 * Stable unique keys for a row list: the base key plus an occurrence suffix, so repeated or missing
 * measurement ids never collide.
 */
export function uniqueRowKeys<T>(rows: readonly T[], baseKey: (row: T) => string): string[] {
  const counts = new Map<string, number>();
  return rows.map((row) => {
    const base = baseKey(row);
    const n = counts.get(base) ?? 0;
    counts.set(base, n + 1);
    return `${base}#${n}`;
  });
}

/** True when a click came from a nested control or ended a text selection (never toggles the row). */
export function isPassiveRowClick(event: { target: EventTarget | null; currentTarget: EventTarget | null }): boolean {
  const target = event.target as Element | null;
  const row = event.currentTarget as Element | null;
  if (target && typeof target.closest === 'function') {
    const control = target.closest('button, a, input, select, textarea, label, summary, [role="button"]');
    if (control && row && row.contains(control) && control !== row) return true;
  }
  if (typeof window !== 'undefined' && typeof window.getSelection === 'function') {
    const selection = window.getSelection();
    if (selection && !selection.isCollapsed && selection.toString().trim() !== '') return true;
  }
  return false;
}

function focusById(id: string): boolean {
  if (typeof document === 'undefined') return false;
  const el = document.getElementById(id);
  if (!el || typeof (el as HTMLElement).focus !== 'function') return false;
  (el as HTMLElement).focus({ preventScroll: true });
  return document.activeElement === el;
}

/**
 * Open-record state for one table. The record stays open while `contextToken` (view, selection,
 * filters, page) is unchanged. A context change resets it. While the rows reload
 * (`availableKeys === 'loading'`) the open record is kept, so the area stays in place and focus is
 * not lost, and the caller shows a neutral "refreshing" state (never the previous values). When the
 * rows return, the record rebinds by key to the current response, or closes if it is gone. Focus
 * moves only on a user-initiated open, never on a rebind.
 */
export function useRecordDisclosure(
  scope: 'measurements' | 'coverage',
  contextToken: string,
  availableKeys: ReadonlySet<string> | 'loading',
  fallbackFocusId: string,
) {
  const [open, setOpen] = useState<{ key: string; token: string } | null>(null);
  const openKey =
    open && open.token === contextToken && (availableKeys === 'loading' || availableKeys.has(open.key))
      ? open.key
      : null;
  const lastOpenKey = useRef<string | null>(null);
  const userClosed = useRef(false);
  const pendingFocus = useRef(false);
  // True only while keyboard focus really is inside the details region (or its focused control was
  // removed). A blur to nothing while that control is still in the page (a click on non-focusable
  // content, or a browser that does not focus buttons on click) means the user moved away: false.
  const focusInRegion = useRef(false);
  useEffect(() => {
    if (typeof document === 'undefined') return;
    const regionEl = () => document.getElementById(recordRegionId(scope));
    const onIn = (event: FocusEvent) => {
      const region = regionEl();
      focusInRegion.current = region !== null && region.contains(event.target as Node);
    };
    const onOut = (event: FocusEvent) => {
      const region = regionEl();
      const target = event.target as Node;
      if (region === null || !region.contains(target) || event.relatedTarget !== null) return;
      queueMicrotask(() => {
        if (target.isConnected) focusInRegion.current = false;
      });
    };
    document.addEventListener('focusin', onIn);
    document.addEventListener('focusout', onOut);
    return () => {
      document.removeEventListener('focusin', onIn);
      document.removeEventListener('focusout', onOut);
    };
  }, [scope]);

  // A view, selection, filter or page change resets the details, and so does a settled response that
  // no longer contains the record: the stored state is kept only while rows reload, so a later retry
  // or refresh that brings the record back never reopens it without a user action.
  useEffect(() => {
    if (open === null) return;
    const stale = open.token !== contextToken || (availableKeys !== 'loading' && !availableKeys.has(open.key));
    // Clear only the record this effect saw: a user open of another record in the meantime survives.
    if (stale) setOpen((prev) => (prev !== null && prev.key === open.key && prev.token === open.token ? null : prev));
  }, [availableKeys, contextToken, open]);

  const toggle = useCallback(
    (key: string) => {
      setOpen((prev) => {
        if (prev && prev.key === key && prev.token === contextToken) {
          userClosed.current = true;
          pendingFocus.current = false;
          return null;
        }
        pendingFocus.current = true;
        return { key, token: contextToken };
      });
    },
    [contextToken],
  );

  const close = useCallback(() => {
    userClosed.current = true;
    pendingFocus.current = false;
    setOpen(null);
  }, []);

  useEffect(() => {
    const previous = lastOpenKey.current;
    lastOpenKey.current = openKey;
    if (openKey !== null) {
      // Only a user-initiated open (or switch to another record) moves focus to the heading.
      if (pendingFocus.current && openKey !== previous) focusById(`${recordRegionId(scope)}-heading`);
      pendingFocus.current = false;
      userClosed.current = false;
      return;
    }
    if (previous !== null) {
      const active = typeof document !== 'undefined' ? document.activeElement : null;
      const region = typeof document !== 'undefined' ? document.getElementById(recordRegionId(scope)) : null;
      // Focus was lost FROM the details (not merely sitting on the page body after the user moved away).
      const focusLost =
        (region !== null && active !== null && region.contains(active)) ||
        ((active === null || active === document.body) && focusInRegion.current);
      focusInRegion.current = false;
      if (userClosed.current || focusLost) {
        // Return focus to the record's own button, or to the table when that row is gone.
        if (!focusById(recordButtonId(scope, previous)) && !focusById(fallbackFocusId)) focusById(WORKBENCH_BODY_ID);
      }
      userClosed.current = false;
    }
  }, [fallbackFocusId, openKey, scope]);

  return { openKey, toggle, close };
}

const FOCUSABLE = 'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])';

/**
 * Keyboard handling inside the open details: Escape closes; Tab and Shift+Tab wrap within the area,
 * so focus never lands on controls painted under it (leave with Close or Escape).
 */
function regionKeyDown(event: React.KeyboardEvent<HTMLDivElement>, onClose: () => void) {
  if (event.key === 'Escape') {
    event.stopPropagation();
    onClose();
    return;
  }
  if (event.key !== 'Tab') return;
  const items = Array.from(event.currentTarget.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
    (el) => !el.closest('[hidden]'),
  );
  if (items.length === 0) return;
  const first = items[0];
  const last = items[items.length - 1];
  const active = document.activeElement as HTMLElement | null;
  const inside = active !== null && items.includes(active);
  if (event.shiftKey && (!inside || active === first)) {
    event.preventDefault();
    last.focus({ preventScroll: true });
  } else if (!event.shiftKey && (!inside || active === last)) {
    event.preventDefault();
    first.focus({ preventScroll: true });
  }
}

export function RecordDetailRegion({
  scope,
  open,
  title,
  onClose,
  children,
  gapCancel = '-mb-3',
}: {
  scope: 'measurements' | 'coverage';
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
  /** Class cancelling the parent's flex gap after this zero-height anchor (e.g. "-mb-3" for gap-3). */
  gapCancel?: string;
}) {
  const id = recordRegionId(scope);
  const anchorRef = useRef<HTMLDivElement | null>(null);
  // The control focused inside the open area. Only when THAT element has been removed from the page
  // (e.g. the record body refreshed) and focus fell to the page does focus return to the heading. A
  // blur to non-focusable content elsewhere also leaves focus on body but keeps the element in the
  // page, so it never pulls focus back (MatrixDashboard documents that blur-to-null case).
  const lastFocused = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (!open) {
      lastFocused.current = null;
      return;
    }
    const el = lastFocused.current;
    if (el !== null && !el.isConnected && typeof document !== 'undefined'
      && (document.activeElement === null || document.activeElement === document.body)) {
      lastFocused.current = null;
      focusById(`${id}-heading`);
    }
  });
  // Height cap from the visible height of the scroll-free body that holds the anchor.
  const [maxHeight, setMaxHeight] = useState<number | null>(null);
  useEffect(() => {
    // The scroll-free body: the nearest ancestor that has a box (a display: contents slot has none).
    let body = anchorRef.current?.parentElement ?? null;
    while (body && typeof window !== 'undefined' && window.getComputedStyle(body).display === 'contents') {
      body = body.parentElement;
    }
    if (!body) return;
    const box = body;
    const measure = () => setMaxHeight(Math.max(160, Math.floor(box.clientHeight * 0.65)));
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(box);
    return () => observer.disconnect();
  }, []);
  return (
    <div ref={anchorRef} data-testid={`matrix-map-${scope}-record-anchor`} className={cn('sticky top-0 z-30 h-0 shrink-0', gapCancel)}>
    <div
      id={id}
      role="region"
      aria-labelledby={`${id}-heading`}
      data-testid={`matrix-map-${scope}-record-detail`}
      hidden={!open}
      onKeyDown={(event) => regionKeyDown(event, onClose)}
      onFocus={(event) => {
        lastFocused.current = event.target as HTMLElement;
      }}
      onBlur={(event) => {
        // Leaving to a real element outside the area: never restore. Blurring to nothing while the
        // control is still in the page (the user clicked elsewhere): never restore either.
        const next = event.relatedTarget as Node | null;
        if (next !== null && !event.currentTarget.contains(next)) {
          lastFocused.current = null;
          return;
        }
        if (next === null) {
          const target = event.target as HTMLElement;
          queueMicrotask(() => {
            if (target.isConnected && lastFocused.current === target) lastFocused.current = null;
          });
        }
      }}
      style={{ maxHeight: maxHeight === null ? '60vh' : `${maxHeight}px` }}
      className="absolute inset-x-0 top-0 overflow-y-auto rounded-b-lg border-2 border-t-0 border-blue-300 bg-white p-4 text-xs text-slate-700 shadow-lg select-text dark:border-blue-800 dark:bg-slate-900 dark:text-slate-200"
    >
      {open && (
        <>
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <h4
                id={`${id}-heading`}
                tabIndex={-1}
                className="text-sm font-bold text-slate-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 dark:text-slate-100"
              >
                Record details
              </h4>
              <p data-testid={`matrix-map-${scope}-record-title`} className="mt-0.5 break-words font-semibold text-slate-700 dark:text-slate-200">
                {title}
              </p>
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close record details"
              title="Close (Escape)"
              className="inline-flex shrink-0 items-center gap-1 rounded-md border border-slate-300 px-2 py-1 font-semibold text-slate-700 hover:bg-slate-100 dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-800"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
              Close
            </button>
          </div>
          <p className="mt-1 text-[10px] text-slate-500 dark:text-slate-400">Press Escape or Close to return to the table.</p>
          <div className="mt-3 space-y-3 break-words">{children}</div>
        </>
      )}
    </div>
    </div>
  );
}

/** A labelled list of received fields; every value wraps and stays selectable. */
export function FieldList({ fields }: { fields: ReadonlyArray<{ label: string; value: ReactNode; testId?: string }> }) {
  return (
    <dl className="grid grid-cols-[minmax(7rem,max-content)_1fr] gap-x-3 gap-y-1">
      {fields.map((field) => (
        <div key={field.label} className="contents">
          <dt className="font-semibold text-slate-600 dark:text-slate-300">{field.label}</dt>
          <dd data-testid={field.testId} className="min-w-0 whitespace-pre-wrap break-words">
            {field.value}
          </dd>
        </div>
      ))}
    </dl>
  );
}

export function DetailSection({ heading, children }: { heading: string; children: ReactNode }) {
  return (
    <section>
      <h5 className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">{heading}</h5>
      {children}
    </section>
  );
}

/** Location of the record's sample, with its qualification kept next to the coordinates. */
export function LocationDetail({
  location,
  onShowOnMap,
  scope,
}: {
  location: SampleLocationState;
  onShowOnMap: () => void;
  scope: 'measurements' | 'coverage';
}) {
  return (
    <DetailSection heading="Location">
      <div data-testid={`matrix-map-${scope}-record-location`} className="space-y-1">
        {location.state === 'located' && (
          <>
            <p>
              Latitude {location.point.lat}, longitude {location.point.lon}
            </p>
            <p>
              <span className="font-semibold">{LOCATION_QUALITY_LABEL[location.point.tier]}.</span>{' '}
              {COORD_TIER_CAPTION[location.point.tier]}
            </p>
            {location.onMap ? (
              <button
                type="button"
                data-testid={`matrix-map-${scope}-show-on-map`}
                onClick={onShowOnMap}
                className="rounded-md border border-blue-300 px-2 py-1 font-semibold text-blue-700 hover:bg-blue-50 dark:border-blue-700 dark:text-blue-200 dark:hover:bg-blue-950"
              >
                Show on map
              </button>
            ) : (
              <p data-testid={`matrix-map-${scope}-not-on-map`} className="text-slate-500 dark:text-slate-400">
                Not in the area currently loaded on the map, so it cannot be shown from here. Move the map to that area first.
              </p>
            )}
          </>
        )}
        {location.state === 'unlocated' && <p>No location: this sample has no verified location recorded.</p>}
        {location.state === 'unavailable' && <p>Location unavailable. {location.reason}</p>}
        {location.state === 'conflict' && <p>Location conflict. {location.reason} No coordinates are shown.</p>}
      </div>
    </DetailSection>
  );
}
