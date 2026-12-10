/**
 * Leg 1a M12 F1: the real AuthProvider + the real cross-user guard. Only DEFINITIVE sign-out
 * evidence may hide/reload a page served for user A; a failed auth check (5xx, network, other
 * auth errors) must never reload it. Synthetic ids only. Plain ASCII only.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, act, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { AuthProvider, useAuth, useOptionalAuthIdentity } from '../AuthContext';
import { useUserSwitchGuard } from '@/components/matrix-options/useUserSwitchGuard';
import { useMatrixMapSelectionStore } from '@/stores/matrix-map/selectionStore';

const mockGetUser = vi.fn();
const mockGetSession = vi.fn();
const mockSignOut = vi.fn();
const mockOnAuthStateChange = vi.fn();

vi.mock('@/components/supabase-client', () => ({
  createClient: () => ({
    auth: {
      getUser: mockGetUser,
      getSession: mockGetSession,
      signOut: mockSignOut,
      onAuthStateChange: mockOnAuthStateChange,
    },
  }),
}));

type AuthCallback = (event: string, session: unknown) => void;
let authCallback: AuthCallback | null = null;

function sessionFor(id: string) {
  return { user: { id }, access_token: 'tok', token_type: 'bearer' };
}

function wrapper({ children }: { children: ReactNode }) {
  return <AuthProvider>{children}</AuthProvider>;
}

async function mountGuard(servedUserId: string | null) {
  const reload = vi.fn();
  const hook = renderHook(() => useUserSwitchGuard(servedUserId, useOptionalAuthIdentity(), reload), { wrapper });
  await act(async () => { await Promise.resolve(); });
  await act(async () => { await Promise.resolve(); });
  return { hook, reload };
}

function PageForA({ identity, reload }: { identity: { userId: string | null; signedOut: boolean }; reload: () => void }) {
  const switched = useUserSwitchGuard('user-a', identity, reload);
  return switched ? <div data-testid="page-hidden" /> : <div data-testid="page-for-a" />;
}

// A page served for A, mounted (or not) under the same AuthProvider as the identity source.
function Probe({ mounted, reload }: { mounted: boolean; reload: () => void }) {
  const identity = useOptionalAuthIdentity();
  return mounted ? <PageForA identity={identity} reload={reload} /> : null;
}

function apiError(name: string, status: number) {
  return Object.assign(new Error(name), { name, status });
}

describe('AuthProvider + useUserSwitchGuard (page served for user A)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.sessionStorage.clear();
    authCallback = null;
    mockOnAuthStateChange.mockImplementation((cb: AuthCallback) => {
      authCallback = cb;
      return { data: { subscription: { unsubscribe: vi.fn() } } };
    });
    mockGetSession.mockResolvedValue({ data: { session: null }, error: null });
  });

  it.each([
    ['500 server error', apiError('AuthApiError', 500)],
    ['403 other auth error', apiError('AuthApiError', 403)],
    ['network failure (status 0)', apiError('AuthRetryableFetchError', 0)],
  ])('a failed first getUser (%s) does not hide or reload the page', async (_label, error) => {
    mockGetUser.mockResolvedValue({ data: { user: null }, error });
    const { hook, reload } = await mountGuard('user-a');
    expect(hook.result.current).toBe(false);
    expect(reload).not.toHaveBeenCalled();
  });

  it('a 403 after SIGNED_IN as A does not hide or reload the page', async () => {
    mockGetUser.mockResolvedValue({ data: { user: { id: 'user-a' } }, error: null });
    mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-a') }, error: null });
    const { hook, reload } = await mountGuard('user-a');
    expect(hook.result.current).toBe(false);
    mockGetUser.mockResolvedValue({ data: { user: null }, error: apiError('AuthApiError', 403) });
    await act(async () => {
      document.dispatchEvent(new Event('visibilitychange'));
      await Promise.resolve();
    });
    expect(hook.result.current).toBe(false);
    expect(reload).not.toHaveBeenCalled();
  });

  it('a missing session (AuthSessionMissingError) is definitive: hidden and reloaded once', async () => {
    mockGetUser.mockResolvedValue({ data: { user: null }, error: apiError('AuthSessionMissingError', 400) });
    const { hook, reload } = await mountGuard('user-a');
    expect(hook.result.current).toBe(true);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('a clean "no user" answer is definitive: hidden and reloaded once', async () => {
    mockGetUser.mockResolvedValue({ data: { user: null }, error: null });
    const { hook, reload } = await mountGuard('user-a');
    expect(hook.result.current).toBe(true);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('switched to B, reload suppressed by the loop breaker, then a failed resync: stays hidden (Leg 1a M13 F1)', async () => {
    mockGetUser.mockResolvedValue({ data: { user: { id: 'user-a' } }, error: null });
    mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-a') }, error: null });
    window.sessionStorage.setItem(
      'matrix-options-user-switch-reload-v1',
      JSON.stringify({ owner: 'user-a', at: Date.now() }),
    );
    const { hook, reload } = await mountGuard('user-a');
    act(() => { authCallback?.('SIGNED_IN', sessionFor('user-b')); });
    expect(hook.result.current).toBe(true);
    expect(reload).not.toHaveBeenCalled(); // suppressed
    mockGetUser.mockResolvedValue({ data: { user: null }, error: apiError('AuthApiError', 500) });
    await act(async () => {
      document.dispatchEvent(new Event('visibilitychange'));
      await Promise.resolve();
    });
    expect(hook.result.current).toBe(true);
  });

  it('INITIAL_SESSION without a session is not definitive (auth-js emits it on transient load errors, Leg 1a M13 F2)', async () => {
    mockGetUser.mockResolvedValue({ data: { user: null }, error: apiError('AuthApiError', 500) });
    const { hook, reload } = await mountGuard('user-a');
    act(() => { authCallback?.('INITIAL_SESSION', null); });
    expect(hook.result.current).toBe(false);
    expect(reload).not.toHaveBeenCalled();
  });

  it('signedOut is cleared by an event carrying a session, then not re-set by a failed check (Leg 1a M13 F3)', async () => {
    mockGetUser.mockResolvedValue({ data: { user: { id: 'user-a' } }, error: null });
    mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-a') }, error: null });
    const hook = renderHook(() => useOptionalAuthIdentity(), { wrapper });
    await act(async () => { await Promise.resolve(); });
    await act(async () => { await Promise.resolve(); });
    act(() => { authCallback?.('SIGNED_OUT', null); });
    expect(hook.result.current).toEqual({ userId: null, signedOut: true });
    act(() => { authCallback?.('SIGNED_IN', sessionFor('user-a')); });
    expect(hook.result.current).toEqual({ userId: 'user-a', signedOut: false });
    mockGetUser.mockResolvedValue({ data: { user: null }, error: apiError('AuthApiError', 500) });
    await act(async () => {
      document.dispatchEvent(new Event('visibilitychange'));
      await Promise.resolve();
    });
    // The session is unknown after the failed check: the last confirmed user is kept (Leg 1a M14 F1).
    expect(hook.result.current).toEqual({ userId: 'user-a', signedOut: false });
  });

  it('signedOut is cleared by a successful sync, then not re-set by a failed check (Leg 1a M13 F3)', async () => {
    mockGetUser.mockResolvedValue({ data: { user: null }, error: null }); // clean no-user: definitive
    const hook = renderHook(() => useOptionalAuthIdentity(), { wrapper });
    await act(async () => { await Promise.resolve(); });
    await act(async () => { await Promise.resolve(); });
    expect(hook.result.current).toEqual({ userId: null, signedOut: true });
    mockGetUser.mockResolvedValue({ data: { user: { id: 'user-a' } }, error: null });
    mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-a') }, error: null });
    await act(async () => {
      document.dispatchEvent(new Event('visibilitychange'));
      await Promise.resolve();
    });
    await act(async () => { await Promise.resolve(); });
    expect(hook.result.current).toEqual({ userId: 'user-a', signedOut: false });
    mockGetUser.mockResolvedValue({ data: { user: null }, error: apiError('AuthApiError', 500) });
    await act(async () => {
      document.dispatchEvent(new Event('visibilitychange'));
      await Promise.resolve();
    });
    // The session is unknown after the failed check: the last confirmed user is kept (Leg 1a M14 F1).
    expect(hook.result.current).toEqual({ userId: 'user-a', signedOut: false });
  });

  it.each([500, 429, 403, 401])(
    'B confirmed, then a failed check (%i): a page served for A mounted afterwards (Back) is hidden and reloads (Leg 1a M14 F1)',
    async (status) => {
      mockGetUser.mockResolvedValue({ data: { user: { id: 'user-b' } }, error: null });
      mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-b') }, error: null });
      const reload = vi.fn();
      const { rerender } = render(<AuthProvider><Probe mounted={false} reload={reload} /></AuthProvider>);
      await act(async () => { await Promise.resolve(); });
      await act(async () => { await Promise.resolve(); });
      mockGetUser.mockResolvedValue({ data: { user: null }, error: apiError('AuthApiError', status) });
      await act(async () => {
        document.dispatchEvent(new Event('visibilitychange'));
        await Promise.resolve();
      });
      rerender(<AuthProvider><Probe mounted reload={reload} /></AuthProvider>);
      expect(screen.queryByTestId('page-for-a')).not.toBeInTheDocument();
      expect(screen.getByTestId('page-hidden')).toBeInTheDocument();
      expect(reload).toHaveBeenCalledTimes(1);
    },
  );

  it('the M13 sequence then a Back re-mount under the same provider: the page for A stays hidden (Leg 1a M14 F1)', async () => {
    mockGetUser.mockResolvedValue({ data: { user: { id: 'user-a' } }, error: null });
    mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-a') }, error: null });
    const reload = vi.fn();
    const { rerender } = render(<AuthProvider><Probe mounted reload={reload} /></AuthProvider>);
    await act(async () => { await Promise.resolve(); });
    await act(async () => { await Promise.resolve(); });
    expect(screen.getByTestId('page-for-a')).toBeInTheDocument();
    act(() => { authCallback?.('SIGNED_IN', sessionFor('user-b')); });
    expect(screen.getByTestId('page-hidden')).toBeInTheDocument();
    mockGetUser.mockResolvedValue({ data: { user: null }, error: apiError('AuthApiError', 500) });
    await act(async () => {
      document.dispatchEvent(new Event('visibilitychange'));
      await Promise.resolve();
    });
    rerender(<AuthProvider><Probe mounted={false} reload={reload} /></AuthProvider>); // page unmounted (e.g. redirect)
    rerender(<AuthProvider><Probe mounted reload={reload} /></AuthProvider>); // Back: page for A mounts again
    expect(screen.queryByTestId('page-for-a')).not.toBeInTheDocument();
    expect(screen.getByTestId('page-hidden')).toBeInTheDocument();
  });

  it('SIGNED_IN as B and a failed check in ONE batch still record B (Leg 1a M15 F1 hardening)', async () => {
    mockGetUser.mockResolvedValue({ data: { user: { id: 'user-a' } }, error: null });
    mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-a') }, error: null });
    const reload = vi.fn();
    const { rerender } = render(<AuthProvider><Probe mounted={false} reload={reload} /></AuthProvider>);
    await act(async () => { await Promise.resolve(); });
    await act(async () => { await Promise.resolve(); });
    mockGetUser.mockResolvedValue({ data: { user: null }, error: apiError('AuthApiError', 500) });
    await act(async () => {
      authCallback?.('SIGNED_IN', sessionFor('user-b'));
      document.dispatchEvent(new Event('visibilitychange'));
      await Promise.resolve();
    });
    rerender(<AuthProvider><Probe mounted reload={reload} /></AuthProvider>);
    expect(screen.queryByTestId('page-for-a')).not.toBeInTheDocument();
    expect(screen.getByTestId('page-hidden')).toBeInTheDocument();
  });

  describe('sync-success path ordering (luna M12 P2, Leg 1a M17)', () => {
    async function mountServedA(probe?: (sessionUserId: string | null) => void) {
      mockGetUser.mockResolvedValue({ data: { user: { id: 'user-a' } }, error: null });
      mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-a') }, error: null });
      const reload = vi.fn();
      const h = renderHook(() => {
        const auth = useAuth();
        const id = useOptionalAuthIdentity();
        const switched = useUserSwitchGuard('user-a', id, reload);
        probe?.(auth.user?.id ?? null);
        return { auth, id, switched };
      }, { wrapper });
      await act(async () => { await Promise.resolve(); });
      await act(async () => { await Promise.resolve(); });
      expect(h.result.current.auth.user?.id).toBe('user-a');
      return { ...h, reload };
    }

    it('SIGNED_OUT racing an in-flight getUser(A) in one batch stays signed out and hides the page', async () => {
      const { result, reload } = await mountServedA();
      let resolveUser!: (v: unknown) => void;
      mockGetUser.mockReturnValue(new Promise((r) => { resolveUser = r; }));
      mockGetSession.mockResolvedValue({ data: { session: null }, error: null });
      await act(async () => {
        const p = result.current.auth.refreshSession();
        authCallback?.('SIGNED_OUT', null);
        resolveUser({ data: { user: { id: 'user-a' } }, error: null });
        await p;
      });
      expect(result.current.id).toEqual({ userId: null, signedOut: true });
      expect(result.current.switched).toBe(true);
      expect(reload).toHaveBeenCalledTimes(1);
    });

    it('a stale getUser(A) completing after a rendered SIGNED_OUT does not resurface A', async () => {
      const { result } = await mountServedA();
      let resolveUser!: (v: unknown) => void;
      mockGetUser.mockReturnValue(new Promise((r) => { resolveUser = r; }));
      mockGetSession.mockResolvedValue({ data: { session: null }, error: null });
      let p!: Promise<void>;
      act(() => { p = result.current.auth.refreshSession(); });
      act(() => { authCallback?.('SIGNED_OUT', null); });
      expect(result.current.id).toEqual({ userId: null, signedOut: true });
      await act(async () => { resolveUser({ data: { user: { id: 'user-a' } }, error: null }); await p; });
      expect(result.current.id).toEqual({ userId: null, signedOut: true });
      expect(result.current.switched).toBe(true);
    });

    it('getUser A but getSession B: no render shows session B with A selection', async () => {
      const seen: Array<{ user: string | null; selected: number }> = [];
      const { result } = await mountServedA((u) => {
        seen.push({ user: u, selected: useMatrixMapSelectionStore.getState().selectedSampleIds.length });
      });
      act(() => { useMatrixMapSelectionStore.setState({ selectedSampleId: 's1', selectedSampleIds: ['s1', 's2'] }); });
      mockGetUser.mockResolvedValue({ data: { user: { id: 'user-a' } }, error: null });
      mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-b') }, error: null });
      await act(async () => { await result.current.auth.refreshSession(); });
      expect(seen.some((f) => f.user === 'user-b')).toBe(true);
      expect(seen.filter((f) => f.user === 'user-b' && f.selected > 0)).toEqual([]);
    });

    it('getUser A with a null session: identity stays A, page not hidden', async () => {
      const { result, reload } = await mountServedA();
      mockGetSession.mockResolvedValue({ data: { session: null }, error: null });
      await act(async () => { await result.current.auth.refreshSession(); });
      expect(result.current.id).toEqual({ userId: 'user-a', signedOut: false });
      expect(result.current.switched).toBe(false);
      expect(reload).not.toHaveBeenCalled();
    });

    it('getUser B with a null session: identity is B, the page served for A is hidden', async () => {
      const { result } = await mountServedA();
      mockGetUser.mockResolvedValue({ data: { user: { id: 'user-b' } }, error: null });
      mockGetSession.mockResolvedValue({ data: { session: null }, error: null });
      await act(async () => { await result.current.auth.refreshSession(); });
      expect(result.current.id).toEqual({ userId: 'user-b', signedOut: false });
      expect(result.current.switched).toBe(true);
    });
  });

  describe('latest-operation guard: stale syncs are dropped (luna M14 P1, Leg 1a M18 N1)', () => {
    type UserAnswer = { data: { user: { id: string } | null }; error: unknown };
    function deferredUser() {
      let resolve!: (v: UserAnswer) => void;
      const promise = new Promise<UserAnswer>((r) => { resolve = r; });
      return { promise, resolve };
    }
    async function mountA() {
      mockGetUser.mockResolvedValue({ data: { user: { id: 'user-a' } }, error: null });
      mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-a') }, error: null });
      const h = renderHook(() => ({ auth: useAuth(), id: useOptionalAuthIdentity() }), { wrapper });
      await act(async () => { await Promise.resolve(); });
      await act(async () => { await Promise.resolve(); });
      expect(h.result.current.auth.user?.id).toBe('user-a');
      expect(h.result.current.auth.isLoading).toBe(false);
      return h;
    }

    it('(1) an A sync completing after SIGNED_OUT cannot resurrect A', async () => {
      const { result } = await mountA();
      const d = deferredUser();
      mockGetUser.mockReturnValueOnce(d.promise);
      let p!: Promise<void>;
      act(() => { p = result.current.auth.refreshSession(); });
      act(() => { authCallback?.('SIGNED_OUT', null); });
      // The stale sync still believes A is signed in, session included.
      mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-a') }, error: null });
      await act(async () => { d.resolve({ data: { user: { id: 'user-a' } }, error: null }); await p; });
      expect(result.current.auth.user).toBeNull();
      expect(result.current.id).toEqual({ userId: null, signedOut: true });
      expect(result.current.auth.isLoading).toBe(false);
    });

    it('(1b) an A sync completing after signOut() was initiated (no event) cannot resurrect A', async () => {
      const { result } = await mountA();
      const d = deferredUser();
      mockGetUser.mockReturnValueOnce(d.promise);
      mockSignOut.mockResolvedValue({ error: null });
      let p!: Promise<void>;
      act(() => { p = result.current.auth.refreshSession(); });
      await act(async () => { await result.current.auth.signOut(); });
      mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-a') }, error: null });
      await act(async () => { d.resolve({ data: { user: { id: 'user-a' } }, error: null }); await p; });
      expect(result.current.auth.user).toBeNull();
      expect(result.current.id).toEqual({ userId: null, signedOut: true });
      expect(result.current.auth.isLoading).toBe(false);
    });

    it('(2) an A sync completing after SIGNED_IN B cannot overwrite B', async () => {
      const { result } = await mountA();
      const d = deferredUser();
      mockGetUser.mockReturnValueOnce(d.promise);
      let p!: Promise<void>;
      act(() => { p = result.current.auth.refreshSession(); });
      act(() => { authCallback?.('SIGNED_IN', sessionFor('user-b')); });
      mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-a') }, error: null });
      await act(async () => { d.resolve({ data: { user: { id: 'user-a' } }, error: null }); await p; });
      expect(result.current.auth.user?.id).toBe('user-b');
      expect(result.current.id).toEqual({ userId: 'user-b', signedOut: false });
    });

    it('(3) a current same-user refresh still succeeds', async () => {
      const { result } = await mountA();
      const refreshed = { user: { id: 'user-a' }, access_token: 'tok-refreshed', token_type: 'bearer' };
      mockGetUser.mockResolvedValue({ data: { user: { id: 'user-a' } }, error: null });
      mockGetSession.mockResolvedValue({ data: { session: refreshed }, error: null });
      await act(async () => { await result.current.auth.refreshSession(); });
      expect(result.current.auth.session?.access_token).toBe('tok-refreshed');
      expect(result.current.auth.isLoading).toBe(false);
      expect(result.current.id).toEqual({ userId: 'user-a', signedOut: false });
    });

    it('(4) a superseded sync completing cannot clear loading for a newer sync', async () => {
      const { result } = await mountA();
      const first = deferredUser();
      const second = deferredUser();
      mockGetUser.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
      let p1!: Promise<void>;
      let p2!: Promise<void>;
      act(() => { p1 = result.current.auth.refreshSession(); });
      act(() => { p2 = result.current.auth.refreshSession(); });
      let p1Done = false;
      void p1.then(() => { p1Done = true; });
      expect(result.current.auth.isLoading).toBe(true);
      await act(async () => {
        first.resolve({ data: { user: { id: 'user-a' } }, error: null });
        await Promise.resolve();
        await Promise.resolve();
      });
      expect(result.current.auth.isLoading).toBe(true); // the newer sync is still in flight
      expect(p1Done).toBe(false); // a superseded refresh does not resolve before the newer one answers
      await act(async () => { second.resolve({ data: { user: { id: 'user-a' } }, error: null }); await p2; await p1; });
      expect(result.current.auth.isLoading).toBe(false);
      expect(p1Done).toBe(true);
      expect(result.current.auth.user?.id).toBe('user-a');
    });

    it('(5) a superseded refresh resolves only after the newer sync has applied its answer (Leg 1a M20 F1)', async () => {
      const { result } = await mountA();
      const first = deferredUser();
      const second = deferredUser();
      mockGetUser.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
      let p1!: Promise<void>;
      act(() => { p1 = result.current.auth.refreshSession(); });
      act(() => { void result.current.auth.refreshSession(); });
      // The caller of the FIRST refresh reads state as soon as it resolves (e.g. a session gate).
      // The newer sync's definitive sign-out is applied synchronously (applyUserChange clears the
      // previous user's map selection), so record what the first caller would observe.
      act(() => { useMatrixMapSelectionStore.setState({ selectedSampleId: 's1', selectedSampleIds: ['s1', 's2'] }); });
      let selectionAtResolve = -1;
      const observed = p1.then(() => { selectionAtResolve = useMatrixMapSelectionStore.getState().selectedSampleIds.length; });
      await act(async () => { first.resolve({ data: { user: { id: 'user-a' } }, error: null }); await Promise.resolve(); });
      await act(async () => {
        second.resolve({
          data: { user: null },
          error: Object.assign(new Error('missing'), { name: 'AuthSessionMissingError', status: 400 }),
        });
        await observed;
      });
      expect(selectionAtResolve).toBe(0); // the newer answer was applied before the first refresh resolved
      expect(result.current.id).toEqual({ userId: null, signedOut: true });
    });
  });

  it('signOut() itself is definitive even when no SIGNED_OUT event arrives (Leg 1a M14 F2)', async () => {
    mockGetUser.mockResolvedValue({ data: { user: { id: 'user-a' } }, error: null });
    mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-a') }, error: null });
    mockSignOut.mockResolvedValue({ error: null });
    const hook = renderHook(() => ({ auth: useAuth(), identity: useOptionalAuthIdentity() }), { wrapper });
    await act(async () => { await Promise.resolve(); });
    await act(async () => { await Promise.resolve(); });
    expect(hook.result.current.identity).toEqual({ userId: 'user-a', signedOut: false });
    await act(async () => { await hook.result.current.auth.signOut(); });
    expect(hook.result.current.identity).toEqual({ userId: null, signedOut: true });
  });

  it('SIGNED_OUT after A is definitive; SIGNED_IN as B is a switch', async () => {
    mockGetUser.mockResolvedValue({ data: { user: { id: 'user-a' } }, error: null });
    mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-a') }, error: null });
    const signOutCase = await mountGuard('user-a');
    expect(signOutCase.hook.result.current).toBe(false);
    act(() => { authCallback?.('SIGNED_OUT', null); });
    expect(signOutCase.hook.result.current).toBe(true);
    signOutCase.hook.unmount();

    window.sessionStorage.clear();
    const switchCase = await mountGuard('user-a');
    expect(switchCase.hook.result.current).toBe(false);
    act(() => { authCallback?.('SIGNED_IN', sessionFor('user-b')); });
    expect(switchCase.hook.result.current).toBe(true);
    expect(switchCase.reload).toHaveBeenCalledTimes(1);
  });
});
