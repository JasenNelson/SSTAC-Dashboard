'use client';

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import type { Session, User } from '@supabase/supabase-js';
import { createClient } from '@/components/supabase-client';
import { useMatrixMapReleaseControlStore } from '@/stores/matrix-map/releaseControlStore';
import { useMatrixMapSelectionStore } from '@/stores/matrix-map/selectionStore';
import { useMatrixMapMeasurementStore } from '@/stores/matrix-map/measurementStore';
import { useMatrixMapCoverageStore } from '@/stores/matrix-map/coverageStore';

// Error statuses that indicate a transient network or server blip.
// On these errors we must NOT null-out the session -- the user is likely
// still logged in but the network request failed.
function isRetryableAuthError(error: { name?: string; status?: number } | null | undefined): boolean {
  if (!error) return false;
  if (error.name === 'AuthRetryableFetchError') return true;
  // status 0 = network-level failure (offline, CORS abort, timeout)
  if (error.status === 0) return true;
  // Gateway / upstream errors
  if (error.status === 502 || error.status === 503 || error.status === 504) return true;
  return false;
}

interface AuthContextValue {
  session: Session | null;
  user: User | null;
  isLoading: boolean;
  /** Non-null when the most recent getUser() attempt failed AND was non-retryable,
   *  or when a retryable error occurred but no prior session was available to keep.
   *  Consumers can use this to distinguish "definitely logged out" from "could not verify". */
  authError: Error | null;
  /** True when a retryable error happened but we preserved the prior session.
   *  The UI can optionally show a soft "reconnecting..." badge. */
  authUnverified: boolean;
  /** True only on DEFINITIVE evidence that nobody is signed in: a SIGNED_OUT event, signOut(),
   *  or getUser() reporting no user / a missing session (AuthSessionMissingError).
   *  A failed check (network, 5xx, other auth errors) never sets it. */
  signedOut: boolean;
  /** Last user id confirmed by a session or by a successful getUser(), kept while the session is
   *  unknown (a failed check) and cleared only by a definitive sign-out (which also takes
   *  precedence over it). Used only for cross-user page isolation. */
  lastConfirmedUserId: string | null;
  supabase: ReturnType<typeof createClient>;
  refreshSession: () => Promise<void>;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export function AuthProvider({ children }: { children: ReactNode }) {
  const supabase = useMemo(() => createClient(), []);
  const [session, setSession] = useState<Session | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [signedOut, setSignedOut] = useState(false);
  const [lastConfirmedUserId, setLastConfirmedUserId] = useState<string | null>(null);
  // Definitive sign-out: nobody is signed in, and no previously confirmed user is assumed.
  const markSignedOut = useCallback(() => {
    setSignedOut(true);
    setLastConfirmedUserId(null);
  }, []);
  const [authError, setAuthError] = useState<Error | null>(null);
  const [authUnverified, setAuthUnverified] = useState(false);

  // Keep a ref to the current session so syncSession can read it without
  // being listed as a dependency (avoids re-registering listeners on every
  // session change).
  const sessionRef = useRef<Session | null>(null);
  sessionRef.current = session;

  // Latest-operation guard (luna M14, Leg 1a M18 N1). Every sync captures an epoch when it
  // starts; if the epoch has moved by the time an await returns, the sync drops ALL its state
  // updates (including isLoading). The epoch moves when a newer sync starts, on a definitive
  // SIGNED_OUT, when signOut() is initiated, and on an auth event for a different authenticated
  // user than the latest known one, so a stale result cannot resurrect a signed-out user or
  // overwrite a newer user. Loading is cleared by whichever operation is current (the newer sync,
  // the auth event, or signOut() while no newer sync started), and refreshSession() of a
  // superseded sync resolves only after the latest sync has answered (see syncSession).
  const syncEpochRef = useRef(0);
  const invalidateSyncs = useCallback(() => {
    syncEpochRef.current += 1;
  }, []);
  // Latest authenticated user id known synchronously (auth event or completed sync), used to
  // detect an authenticated user change in the event handler without waiting for a render.
  const authUserIdRef = useRef<string | null>(null);

  // Last authenticated user id seen by either detection point (auth event or session sync).
  // When it moves from a non-null id to a different id or to null, the previous user's map
  // selection and measurement rows must not survive. null -> A (initial sign-in) and token
  // refreshes for the same user never reset.
  const lastUserIdRef = useRef<string | null>(null);
  const noteUserId = useCallback((nextId: string | null) => {
    const prev = lastUserIdRef.current;
    lastUserIdRef.current = nextId;
    if (prev !== null && prev !== nextId) {
      useMatrixMapSelectionStore.getState().clearSampleSelection();
      useMatrixMapMeasurementStore.getState().clear();
      useMatrixMapCoverageStore.getState().clear();
    }
  }, []);

  // Synchronous reset for a user change detected by syncSession: runs BEFORE setSession, so the
  // previous user's map/release state is gone before the next render (no one-frame window).
  const applyUserChange = useCallback((nextId: string | null) => {
    useMatrixMapReleaseControlStore.getState().resetUnlessUser(nextId);
    noteUserId(nextId);
  }, [noteUserId]);

  const latestSyncRef = useRef<Promise<void> | null>(null);
  // Settles after an in-flight signOut() has applied its final state (luna M16 P1).
  const signOutPendingRef = useRef<Promise<void> | null>(null);
  const runSync = useCallback(async () => {
    const epoch = ++syncEpochRef.current; // supersedes any older in-flight sync
    const isCurrent = () => epoch === syncEpochRef.current;
    // A sync never commits while a sign-out is in flight: it waits for the sign-out to settle and
    // then re-checks its epoch. A completed sign-out bumps the epoch (the sync is dropped); a failed
    // one does not (the sync proceeds and settles loading itself).
    const stillCurrent = async () => {
      let pending = signOutPendingRef.current;
      while (pending) {
        await pending.catch(() => undefined);
        if (signOutPendingRef.current === pending) break;
        pending = signOutPendingRef.current;
      }
      return isCurrent();
    };
    try {
      setIsLoading(true);
      const { data: { user }, error } = await supabase.auth.getUser();
      if (!(await stillCurrent())) return; // invalidated while waiting: drop everything

      if (error) {
        if (isRetryableAuthError(error)) {
          if (sessionRef.current) {
            // Transient failure WITH a prior session to preserve: keep the
            // session live and flag it unverified (UI stays logged in; the
            // online/visibilitychange re-sync will reconfirm). Do NOT setSession.
            setAuthUnverified(true);
            setAuthError(null);
          } else {
            // No prior session to preserve: a transient failure here is just
            // "not logged in and could not verify". Treat it as a definitive
            // no-session state so the secondary client-side redirect is NOT
            // suppressed (authUnverified would otherwise block it). Not a definitive sign-out, so the
            // per-user map state is not reset here (luna M11 P2-1).
            setSession(null);
            setAuthUnverified(false);
            setAuthError(null);
          }
          return;
        }
        // Terminal auth error (e.g. invalid JWT, refresh token revoked). Only a missing session is
        // definitive evidence of "signed out"; any other failure is "could not verify".
        // Per-user map state is reset only on that definitive signal (luna M11 P2-1).
        if (error.name === 'AuthSessionMissingError') {
          authUserIdRef.current = null;
          markSignedOut();
          applyUserChange(null);
        }
        setSession(null);
        setAuthError(new Error(error.message ?? 'Auth error'));
        setAuthUnverified(false);
        return;
      }

      if (!user) {
        // Clean "no user" response with no error = definitively logged out.
        authUserIdRef.current = null;
        markSignedOut();
        applyUserChange(null);
        setSession(null);
        setAuthError(null);
        setAuthUnverified(false);
        return;
      }

      // User confirmed. Fetch the full session object.
      const { data: { session: freshSession } } = await supabase.auth.getSession();
      if (!(await stillCurrent())) return; // invalidated while waiting: drop everything
      // Per-user state follows the session about to be rendered, falling back to the
      // getUser()-verified id when getSession() returns none (an inconsistent answer is not a
      // sign-out; luna M12 P2), so state is reset BEFORE a different user's session renders.
      // Only an actual session may clear signedOut: a stale getUser() result must never overwrite a
      // newer definitive SIGNED_OUT (Leg 1a M17 F1). lastConfirmedUserId follows the same verified
      // id (so a page served for another user is still recognised as foreign); it cannot resurface
      // a signed-out user because useOptionalAuthIdentity checks signedOut first. Recorded here,
      // not only at render, so a failed check batched with this update can never drop it
      // (Leg 1a M15 F1 hardening).
      const verifiedId = freshSession?.user?.id ?? user.id;
      authUserIdRef.current = verifiedId;
      applyUserChange(verifiedId);
      setLastConfirmedUserId(verifiedId);
      if (freshSession) setSignedOut(false);
      setSession(freshSession);
      setAuthError(null);
      setAuthUnverified(false);
    } finally {
      // A superseded or invalidated sync never clears loading for a newer operation.
      if (isCurrent()) setIsLoading(false);
    }
  }, [supabase, applyUserChange, markSignedOut]);

  // A superseded sync settles only once the sync that superseded it (the latest, which decides
  // the current state) has answered, so a caller awaiting refreshSession() never resolves before
  // a check has been applied (Leg 1a M20 F1: PrivateReleaseSessionGate reads state right after
  // refreshSession resolves). If that latest sync fails, the superseded caller fails with it
  // (fail closed; Leg 1a M21 N1). A sync invalidated only by an auth event or by signOut() (no
  // newer sync) settles at once: that operation already wrote state. Known cost (Leg 1a M21 N2):
  // a stalled latest sync also delays the superseded caller (the gate then refuses at its own
  // deadline).
  const syncSession = useCallback(async () => {
    const mine = runSync();
    latestSyncRef.current = mine;
    let ownFailed = false;
    let ownError: unknown;
    try {
      await mine;
    } catch (e) {
      ownFailed = true;
      ownError = e;
    }
    let latest = latestSyncRef.current;
    while (latest && latest !== mine) {
      const waitOn: Promise<void> = latest;
      let latestFailed = false;
      let latestError: unknown;
      try {
        await waitOn;
      } catch (e) {
        latestFailed = true;
        latestError = e;
      }
      if (latestSyncRef.current === waitOn) {
        if (latestFailed) throw latestError;
        break;
      }
      latest = latestSyncRef.current;
    }
    if (ownFailed) throw ownError;
  }, [runSync]);

  useEffect(() => {
    void syncSession();

    const {
      data: { subscription },
    } = supabase.auth.onAuthStateChange((event, updatedSession) => {
      // Latest-operation guard: a definitive sign-out or a different authenticated user makes any
      // in-flight sync stale (its result predates this event).
      const eventUserId = updatedSession?.user?.id ?? null;
      if (event === 'SIGNED_OUT' || (updatedSession && eventUserId !== authUserIdRef.current)) {
        invalidateSyncs();
      }
      if (updatedSession) authUserIdRef.current = eventUserId;
      else if (event === 'SIGNED_OUT') authUserIdRef.current = null;
      // S8: drop the previous user's release-control state (DRA ids, caveat text, unlocated list).
      if (event === 'SIGNED_OUT') useMatrixMapReleaseControlStore.getState().reset();
      // ...and on ANY auth event that changes the user id (no SIGNED_OUT in between).
      // Only an event carrying a session, or SIGNED_OUT, is evidence of who is signed in. A null
      // session on any other event (e.g. INITIAL_SESSION after a transient load error) is not a
      // user change and must not reset the current user's map state (luna M11 P2-1).
      if (updatedSession || event === 'SIGNED_OUT') {
        useMatrixMapReleaseControlStore.getState().resetUnlessUser(updatedSession?.user?.id ?? null);
        noteUserId(updatedSession?.user?.id ?? null);
      }
      // INITIAL_SESSION(null) is NOT definitive: auth-js also emits it when loading the stored
      // session failed transiently (Leg 1a M13 F2). Only SIGNED_OUT is.
      if (updatedSession) {
        setSignedOut(false);
        setLastConfirmedUserId(updatedSession.user.id); // see the sync-success note above
      } else if (event === 'SIGNED_OUT') markSignedOut();
      setSession(updatedSession);
      setAuthError(null);
      setAuthUnverified(false);
      setIsLoading(false);
    });

    // Re-validate when the user comes back online.
    const handleOnline = () => { void syncSession(); };

    // Re-validate when the tab becomes visible again (catches mobile
    // background -> foreground transitions and laptop lid-open events).
    const handleVisibilityChange = () => {
      if (document.visibilityState === 'visible') {
        void syncSession();
      }
    };

    window.addEventListener('online', handleOnline);
    document.addEventListener('visibilitychange', handleVisibilityChange);

    return () => {
      subscription.unsubscribe();
      window.removeEventListener('online', handleOnline);
      document.removeEventListener('visibilitychange', handleVisibilityChange);
    };
  }, [supabase, syncSession, noteUserId, markSignedOut, invalidateSyncs]);

  // Also covers user changes that arrive through syncSession rather than an auth event.
  const currentUserId = session?.user?.id ?? null;
  // Remember the last user a session confirmed (adjust-state-during-render; guarded). A failed
  // check that nulls the session keeps it; only markSignedOut() clears it (Leg 1a M14 F1).
  if (currentUserId !== null && currentUserId !== lastConfirmedUserId) {
    setLastConfirmedUserId(currentUserId);
  }
  // Per-user state follows the same identity as the cross-user guard: the session user, else null
  // only after a definitive sign-out, else the last confirmed user (a failed check is not a user
  // change; luna M11 P2-1).
  const stateOwnerId = currentUserId ?? (signedOut ? null : lastConfirmedUserId);
  useEffect(() => {
    useMatrixMapReleaseControlStore.getState().resetUnlessUser(stateOwnerId);
    noteUserId(stateOwnerId);
  }, [stateOwnerId, noteUserId]);

  const signOut = useCallback(async () => {
    // Initiating a sign-out invalidates any in-flight sync, so a stale result cannot restore the
    // user afterwards. When the sign-out completes, the epoch is bumped AGAIN before the final
    // signed-out state is applied, so a sync started DURING the sign-out is stale too (luna M16 P1;
    // such a sync waits for this to settle before it may commit). Loading then settles here. If the
    // sign-out call rejects, loading is cleared only while no newer sync started (that sync settles
    // it itself; Leg 1a M20 F2).
    invalidateSyncs();
    const startEpoch = syncEpochRef.current;
    authUserIdRef.current = null;
    const done = (async () => {
      try {
        await supabase.auth.signOut();
        invalidateSyncs();
        authUserIdRef.current = null;
        markSignedOut();
        setSession(null);
        setAuthError(null);
        setAuthUnverified(false);
        setIsLoading(false);
      } finally {
        if (startEpoch === syncEpochRef.current) setIsLoading(false);
      }
    })();
    signOutPendingRef.current = done;
    try {
      await done;
    } finally {
      if (signOutPendingRef.current === done) signOutPendingRef.current = null;
    }
  }, [supabase, markSignedOut, invalidateSyncs]);

  const value = useMemo<AuthContextValue>(
    () => ({
      session,
      user: session?.user ?? null,
      isLoading,
      authError,
      authUnverified,
      signedOut,
      lastConfirmedUserId,
      supabase,
      refreshSession: syncSession,
      signOut,
    }),
    [session, isLoading, authError, authUnverified, signedOut, lastConfirmedUserId, supabase, syncSession, signOut],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
}

/** Current authenticated user id, or null when signed out or rendered outside an AuthProvider. */
export function useOptionalAuthUserId(): string | null {
  const context = useContext(AuthContext);
  return context?.user?.id ?? null;
}

/**
 * Identity for cross-user page isolation ONLY (useUserSwitchGuard); data loading keeps using
 * useOptionalAuthUserId. userId is the session user, or, while the session is unknown (loading or
 * a failed check), the last user a session or a successful getUser() confirmed (a stale sync
 * result can no longer override a newer auth event: see the latest-operation guard; Leg 1a M18
 * N1, luna M14): a failed check never makes the browser look
 * anonymous, so a page rendered for someone else is still recognised as foreign (Leg 1a M14 F1).
 * signedOut is true only on DEFINITIVE evidence that nobody is signed in (userId is then null).
 * Outside an AuthProvider: { userId: null, signedOut: false }.
 */
export function useOptionalAuthIdentity(): { userId: string | null; signedOut: boolean } {
  const context = useContext(AuthContext);
  const sessionUserId = context?.user?.id ?? null;
  if (sessionUserId !== null) return { userId: sessionUserId, signedOut: false };
  if (context?.signedOut) return { userId: null, signedOut: true };
  return { userId: context?.lastConfirmedUserId ?? null, signedOut: false };
}
