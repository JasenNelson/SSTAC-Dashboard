'use client';

import { useEffect, useRef, useState } from 'react';

function reloadPage(): void {
  window.location.reload();
}

export interface AuthIdentity {
  /** Current authenticated user id, or null. */
  userId: string | null;
  /**
   * True only on definitive evidence that nobody is signed in (sign-out event, signOut(),
   * getUser reporting no user / a missing session). A null userId with signedOut false means
   * "not known" (loading or a failed check) and is never treated as a switch.
   */
  signedOut: boolean;
}

/** sessionStorage key of the last automatic reload (loop breaker). */
export const USER_SWITCH_RELOAD_KEY = 'matrix-options-user-switch-reload-v1';
/** At most one automatic reload per served user within this window. */
export const USER_SWITCH_RELOAD_WINDOW_MS = 30_000;

function recentlyReloadedFor(owner: string, now: number): boolean {
  try {
    const raw = window.sessionStorage.getItem(USER_SWITCH_RELOAD_KEY);
    if (!raw) return false;
    const parsed = JSON.parse(raw) as { owner?: unknown; at?: unknown };
    return parsed.owner === owner && typeof parsed.at === 'number' && now - parsed.at < USER_SWITCH_RELOAD_WINDOW_MS;
  } catch {
    return false;
  }
}

function recordReload(owner: string, now: number): void {
  try {
    window.sessionStorage.setItem(USER_SWITCH_RELOAD_KEY, JSON.stringify({ owner, at: now }));
  } catch {
    // Storage unavailable: the reload still happens; the loop breaker is best effort.
  }
}

/**
 * Cross-user isolation for the Matrix Options Database pages (luna M10 P1, Leg 1a M11 F1,
 * Leg 1a M12 F1).
 *
 * The page's map data (initialMapData, the accumulated knownSamples, the mounted map) was rendered
 * by the server for ONE user, servedUserId. Admin-only rows such as held S8 samples must never be
 * shown to anyone else, including after an in-place sign-in as another user (no SIGNED_OUT here)
 * or when a cached page for the previous user is restored (Back/Forward). So the owner is the
 * SERVED user, not whoever the client first sees.
 *
 * - servedUserId set: switched as soon as the current user id is a different non-null id, or
 *   nobody is DEFINITIVELY signed in. A failed or pending auth check is never a switch.
 * - servedUserId null (served anonymously: no user data in the page): the first signed-in user
 *   adopts the page; any later change from that user is a switch.
 *
 * Returns true from the FIRST render in which the page is not the current user's, so the caller
 * renders nothing of it. An effect then reloads the page once so the server renders for the
 * current user. Loop breaker: at most one automatic reload per served user within
 * USER_SWITCH_RELOAD_WINDOW_MS; after that the caller keeps rendering nothing (fail closed) and
 * offers a manual reload. Once switched, the page stays switched until a full reload.
 */
export function useUserSwitchGuard(
  servedUserId: string | null,
  identity: AuthIdentity,
  reload: () => void = reloadPage,
): boolean {
  const [owner, setOwner] = useState<string | null>(servedUserId);
  // Page with no owner yet (served anonymously): adopt the first known user, either a served user
  // delivered by a refresh or the first signed-in user (adjust-state-during-render; guarded so it
  // runs at most once).
  const adopt = servedUserId ?? identity.userId;
  if (owner === null && adopt !== null) {
    setOwner(adopt);
  }
  const effectiveOwner = owner ?? adopt;
  // A refreshed payload served for a DIFFERENT user than the page owner (router.refresh delivers
  // new props without remounting) is foreign even while AuthContext still reports the old user
  // (final sol P1-b): it is never rendered.
  const servedForSomeoneElse =
    servedUserId !== null && effectiveOwner !== null && servedUserId !== effectiveOwner;
  const switchedNow =
    servedForSomeoneElse ||
    (effectiveOwner !== null &&
      (identity.userId !== null ? identity.userId !== effectiveOwner : identity.signedOut));
  // LATCH (Leg 1a M13 F1): once switched, stay switched until a full reload. A later failed auth
  // check (session nulled, signedOut false) must never un-hide a page rendered for another user,
  // neither while the loop breaker suppresses the reload nor between reload() and unload.
  const [latched, setLatched] = useState(false);
  if (switchedNow && !latched) {
    setLatched(true);
  }
  const switched = latched || switchedNow;
  // Hold the latest reload in a ref so an inline callback never re-triggers the effect.
  const reloadRef = useRef(reload);
  useEffect(() => {
    reloadRef.current = reload;
  }, [reload]);
  useEffect(() => {
    if (!switched || effectiveOwner === null) return;
    const now = Date.now();
    if (recentlyReloadedFor(effectiveOwner, now)) return;
    recordReload(effectiveOwner, now);
    reloadRef.current();
  }, [switched, effectiveOwner]);
  return switched;
}
