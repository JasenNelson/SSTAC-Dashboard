/**
 * Latest-operation (sync epoch) guard: one test per guard element, adopted from Leg 1a M20's kill
 * tests, plus the signOut() loading cases (Leg 1a M20 F2). Synthetic ids only. Plain ASCII only.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import type { ReactNode } from 'react';
import * as M from '../AuthContext';
const mockGetUser = vi.fn(); const mockGetSession = vi.fn(); const mockSignOut = vi.fn(); const mockOnAuthStateChange = vi.fn();
vi.mock('@/components/supabase-client', () => ({
  createClient: () => ({ auth: { getUser: mockGetUser, getSession: mockGetSession, signOut: mockSignOut, onAuthStateChange: mockOnAuthStateChange } }),
}));
type AuthCallback = (event: string, session: unknown) => void;
let authCallback: AuthCallback | null = null;
const sessionFor = (id: string) => ({ user: { id }, access_token: 't', token_type: 'bearer' });
type UA = { data: { user: unknown }; error: unknown };
function deferred<T = UA>() { let resolve!: (v: T) => void; const promise = new Promise<T>((r) => { resolve = r; }); return { promise, resolve }; }
const missing = () => Object.assign(new Error('Auth session missing!'), { name: 'AuthSessionMissingError', status: 400 });
const badJwt = () => Object.assign(new Error('invalid JWT'), { name: 'AuthApiError', status: 403 });
const wrapper = ({ children }: { children: ReactNode }) => <M.AuthProvider>{children}</M.AuthProvider>;
const flush = async () => { await act(async () => { await Promise.resolve(); }); await act(async () => { await Promise.resolve(); }); };
async function mountA() {
  mockGetUser.mockResolvedValue({ data: { user: { id: 'user-a' } }, error: null });
  mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-a') }, error: null });
  const h = renderHook(() => ({ auth: M.useAuth(), id: M.useOptionalAuthIdentity() }), { wrapper });
  await flush();
  return h;
}
describe('AuthContext latest-operation guard: each element pinned (Leg 1a M20 F3)', () => {
  beforeEach(() => {
    vi.clearAllMocks(); authCallback = null;
    mockOnAuthStateChange.mockImplementation((cb: AuthCallback) => { authCallback = cb; return { data: { subscription: { unsubscribe: vi.fn() } } }; });
    mockSignOut.mockResolvedValue({ error: null });
  });
  it('K-MA stale getUser 403 after SIGNED_IN(B) must not drop B', async () => {
    const { result } = await mountA();
    const d = deferred(); mockGetUser.mockReturnValueOnce(d.promise);
    let p!: Promise<void>; act(() => { p = result.current.auth.refreshSession(); });
    act(() => { authCallback?.('SIGNED_IN', sessionFor('user-b')); });
    await act(async () => { d.resolve({ data: { user: null }, error: badJwt() }); await p; });
    expect(result.current.auth.user?.id).toBe('user-b');
    expect(result.current.auth.authError).toBeNull();
  });
  it('K-MB SIGNED_OUT during getSession must not resurrect A', async () => {
    const { result } = await mountA();
    const s = deferred<{ data: { session: unknown }; error: null }>();
    mockGetSession.mockReturnValueOnce(s.promise);
    let p!: Promise<void>;
    await act(async () => { p = result.current.auth.refreshSession(); await Promise.resolve(); await Promise.resolve(); });
    act(() => { authCallback?.('SIGNED_OUT', null); });
    await act(async () => { s.resolve({ data: { session: sessionFor('user-a') }, error: null }); await p; });
    expect(result.current.id).toEqual({ userId: null, signedOut: true });
  });
  it('K-MC signed out, then SIGNED_IN(A) during a stale "no session" sync must stay signed in', async () => {
    mockGetUser.mockResolvedValue({ data: { user: null }, error: missing() });
    const h = renderHook(() => ({ auth: M.useAuth(), id: M.useOptionalAuthIdentity() }), { wrapper });
    await flush();
    expect(h.result.current.id).toEqual({ userId: null, signedOut: true });
    const d = deferred(); mockGetUser.mockReturnValueOnce(d.promise);
    let p!: Promise<void>; act(() => { p = h.result.current.auth.refreshSession(); });
    act(() => { authCallback?.('SIGNED_IN', sessionFor('user-a')); });
    await act(async () => { d.resolve({ data: { user: null }, error: missing() }); await p; });
    expect(h.result.current.id).toEqual({ userId: 'user-a', signedOut: false });
  });
  it.each(['signOut', 'SIGNED_OUT', 'syncMissing'])('K-ME/MF/MH after %s, re-SIGNED_IN(A) during a stale "no session" sync must stay signed in', async (how) => {
    const { result } = await mountA();
    if (how === 'signOut') await act(async () => { await result.current.auth.signOut(); });
    else if (how === 'SIGNED_OUT') act(() => { authCallback?.('SIGNED_OUT', null); });
    else { mockGetUser.mockResolvedValueOnce({ data: { user: null }, error: missing() }); await act(async () => { await result.current.auth.refreshSession(); }); }
    expect(result.current.id).toEqual({ userId: null, signedOut: true });
    const d = deferred(); mockGetUser.mockReturnValueOnce(d.promise);
    let p!: Promise<void>; act(() => { p = result.current.auth.refreshSession(); });
    act(() => { authCallback?.('SIGNED_IN', sessionFor('user-a')); });
    await act(async () => { d.resolve({ data: { user: null }, error: missing() }); await p; });
    expect(result.current.id).toEqual({ userId: 'user-a', signedOut: false });
  });
  it('M21 N1 if the newer (latest) sync fails, the superseded refresh fails too (fail closed)', async () => {
    const { result } = await mountA();
    const first = deferred(); const second = deferred();
    mockGetUser.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    let p1!: Promise<void>; let p2!: Promise<void>;
    act(() => { p1 = result.current.auth.refreshSession(); });
    act(() => { p2 = result.current.auth.refreshSession(); });
    const outcome1 = p1.then(() => 'resolved', () => 'rejected');
    const outcome2 = p2.then(() => 'resolved', () => 'rejected');
    await act(async () => { first.resolve({ data: { user: { id: 'user-a' } }, error: null }); await Promise.resolve(); });
    await act(async () => {
      (second as unknown as { resolve: (v: unknown) => void }).resolve(Promise.reject(new Error('not an AuthError')));
      await outcome2;
    });
    expect(await outcome2).toBe('rejected');
    expect(await outcome1).toBe('rejected');
  });
  it('M21 N3 three refreshes: the first settles only after the newest answers', async () => {
    const { result } = await mountA();
    const d1 = deferred(); const d2 = deferred(); const d3 = deferred();
    mockGetUser.mockReturnValueOnce(d1.promise).mockReturnValueOnce(d2.promise).mockReturnValueOnce(d3.promise);
    const done = { p1: false, p2: false, p3: false };
    let p1!: Promise<void>; let p2!: Promise<void>; let p3!: Promise<void>;
    const ok = { data: { user: { id: 'user-a' } }, error: null };
    const flushMicro = async () => { for (let i = 0; i < 6; i += 1) await Promise.resolve(); };
    act(() => { p1 = result.current.auth.refreshSession(); void p1.then(() => { done.p1 = true; }); });
    act(() => { p2 = result.current.auth.refreshSession(); void p2.then(() => { done.p2 = true; }); });
    // p1's own sync answers (superseded): p1 now waits on p2's sync.
    await act(async () => { d1.resolve(ok); await flushMicro(); });
    // A third refresh supersedes p2 AFTER p1 started waiting on it; p2's sync then answers.
    act(() => { p3 = result.current.auth.refreshSession(); void p3.then(() => { done.p3 = true; }); });
    await act(async () => { d2.resolve(ok); await flushMicro(); });
    // p1 must keep waiting through the chain to the newest sync, not stop after one step.
    expect(done).toEqual({ p1: false, p2: false, p3: false });
    await act(async () => { d3.resolve(ok); await p3; await p2; await p1; });
    expect(done).toEqual({ p1: true, p2: true, p3: true });
    expect(result.current.auth.isLoading).toBe(false);
  });
  it('F2 a rejected signOut() with a sync in flight still clears loading', async () => {
    const { result } = await mountA();
    const d = deferred(); mockGetUser.mockReturnValueOnce(d.promise);
    act(() => { void result.current.auth.refreshSession(); });
    expect(result.current.auth.isLoading).toBe(true);
    mockSignOut.mockRejectedValueOnce(new Error('network'));
    await act(async () => { await result.current.auth.signOut().catch(() => undefined); });
    expect(result.current.auth.isLoading).toBe(false);
    await act(async () => { d.resolve({ data: { user: { id: 'user-a' } }, error: null }); await Promise.resolve(); });
    expect(result.current.auth.isLoading).toBe(false);
  });
  it('M16 P1 signOut in flight -> refresh starts -> stale session resolves -> signOut completes: stale result ignored', async () => {
    const { result } = await mountA();
    // The stale session carries a distinctive token, so its application would be visible.
    const stale = { user: { id: 'user-a' }, access_token: 'stale-token', token_type: 'bearer' };
    const seenTokens: Array<string | null> = [];
    const so = deferred<{ error: null }>(); mockSignOut.mockReturnValueOnce(so.promise);
    const u = deferred(); mockGetUser.mockReturnValueOnce(u.promise);
    const sess = deferred<{ data: { session: unknown }; error: null }>(); mockGetSession.mockReturnValueOnce(sess.promise);
    let pOut!: Promise<void>; let pSync!: Promise<void>;
    act(() => { pOut = result.current.auth.signOut(); });
    act(() => { pSync = result.current.auth.refreshSession(); });
    // The stale sync's answers arrive while the sign-out is still in flight.
    await act(async () => {
      u.resolve({ data: { user: { id: 'user-a' } }, error: null });
      sess.resolve({ data: { session: stale }, error: null });
      for (let i = 0; i < 6; i += 1) await Promise.resolve();
    });
    seenTokens.push(result.current.auth.session?.access_token ?? null);
    await act(async () => { so.resolve({ error: null }); await pOut; await pSync; });
    seenTokens.push(result.current.auth.session?.access_token ?? null);
    expect(seenTokens).toEqual(['t', null]); // still the mounted session, then signed out: stale never applied
    expect(result.current.id).toEqual({ userId: null, signedOut: true });
    expect(result.current.auth.session).toBeNull();
    expect(result.current.auth.isLoading).toBe(false);
  });
  it('M16 P1 a FAILED signOut lets a sync started during it commit and settle loading', async () => {
    const { result } = await mountA();
    const so = deferred<{ error: null }>(); mockSignOut.mockReturnValueOnce(so.promise.then(() => { throw new Error('network'); }));
    const u = deferred(); mockGetUser.mockReturnValueOnce(u.promise);
    let pOut!: Promise<void>; let pSync!: Promise<void>;
    act(() => { pOut = result.current.auth.signOut().catch(() => undefined); });
    act(() => { pSync = result.current.auth.refreshSession(); });
    await act(async () => { u.resolve({ data: { user: { id: 'user-a' } }, error: null }); so.resolve({ error: null }); await pOut; await pSync; });
    expect(result.current.auth.user?.id).toBe('user-a');
    expect(result.current.auth.isLoading).toBe(false);
  });
});
