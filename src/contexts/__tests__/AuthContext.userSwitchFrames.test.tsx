/**
 * Frame-level user-switch isolation (Leg 1a M16 F2, adopted from its probes): every committed
 * render is logged with (session user, selection, measurement rows, release owner) so no frame may
 * show user B together with user A's map or release state, plain and under StrictMode. Also pins
 * that non-definitive auth failures keep the current user's state (luna M11 P2-1).
 * Synthetic ids only. Plain ASCII only.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, act } from '@testing-library/react';
import { StrictMode, type ReactNode } from 'react';
import { AuthProvider, useAuth } from '@/contexts/AuthContext';
import { useMatrixMapSelectionStore } from '@/stores/matrix-map/selectionStore';
import { useMatrixMapMeasurementStore } from '@/stores/matrix-map/measurementStore';
import { useMatrixMapReleaseControlStore } from '@/stores/matrix-map/releaseControlStore';

const mockGetUser = vi.fn();
const mockGetSession = vi.fn();
const mockSignOut = vi.fn();
const mockOnAuthStateChange = vi.fn();
vi.mock('@/components/supabase-client', () => ({
  createClient: () => ({ auth: { getUser: mockGetUser, getSession: mockGetSession, signOut: mockSignOut, onAuthStateChange: mockOnAuthStateChange } }),
}));

type CB = (event: string, session: unknown) => void;
let cb: CB | null = null;
const sessionFor = (id: string) => ({ user: { id }, access_token: 't', token_type: 'bearer' });
type Frame = { user: string | null; sel: number; rows: number; rel: string | null; relKeys: number };
let log: Frame[] = [];
let api: ReturnType<typeof useAuth> | null = null;
function Spy() {
  const a = useAuth(); api = a;
  const sel = useMatrixMapSelectionStore((s) => s.selectedSampleIds.length);
  const rows = useMatrixMapMeasurementStore((s) => s.rows.length);
  const rel = useMatrixMapReleaseControlStore((s) => s.loadedForUserId);
  const relKeys = useMatrixMapReleaseControlStore((s) => Object.keys(s.byDraId).length);
  log.push({ user: a.user?.id ?? null, sel, rows, rel, relKeys });
  return null;
}
function seedA() {
  useMatrixMapSelectionStore.setState({ selectedSampleId: 's1', selectedSampleIds: ['s1', 's2'] });
  useMatrixMapMeasurementStore.getState().setRows('s1|s2', [{ sample_id: 's1' } as never]);
  useMatrixMapReleaseControlStore.setState({ loadedForUserId: 'user-a', status: 'ready', draStatus: 'ok',
    byDraId: { d1: { dra_id: 'd1', statistics_mode: 'S3', release_caveat: 'secret', on_hold: true } } });
}
const err = (name: string, status: number) => ({ data: { user: null }, error: Object.assign(new Error(name), { name, status }) });
async function mountA(strict: boolean) {
  mockGetUser.mockResolvedValue({ data: { user: { id: 'user-a' } }, error: null });
  mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-a') }, error: null });
  const tree = (c: ReactNode) => (strict ? <StrictMode>{c}</StrictMode> : c);
  render(tree(<AuthProvider><Spy /></AuthProvider>));
  await act(async () => { await Promise.resolve(); await Promise.resolve(); await Promise.resolve(); });
  expect(api?.user?.id).toBe('user-a');
  act(() => { seedA(); });
}
function leakFrames(to: string) {
  return log.filter((f) => f.user === to && (f.sel > 0 || f.rows > 0 || f.rel === 'user-a' || f.relKeys > 0));
}
async function fail500() {
  mockGetUser.mockResolvedValue(err('AuthApiError', 500));
  await act(async () => { await api!.refreshSession(); });
}
async function syncAs(id: string) {
  mockGetUser.mockResolvedValue({ data: { user: { id } }, error: null });
  mockGetSession.mockResolvedValue({ data: { session: sessionFor(id) }, error: null });
  await act(async () => { await api!.refreshSession(); });
}

beforeEach(() => {
  vi.clearAllMocks(); cb = null; log = []; api = null;
  mockOnAuthStateChange.mockImplementation((c: CB) => { cb = c; return { data: { subscription: { unsubscribe: vi.fn() } } }; });
  mockSignOut.mockResolvedValue({ error: null });
  useMatrixMapSelectionStore.getState().clearSampleSelection();
  useMatrixMapMeasurementStore.getState().clear();
  useMatrixMapReleaseControlStore.getState().reset();
});

for (const strict of [false, true]) {
  describe(`strict=${strict}`, () => {
    it('P1 A -> 500 (kept) -> SIGNED_IN(B) event: no B frame with A state', async () => {
      await mountA(strict); await fail500();
      const last = log[log.length - 1];
      expect(last.user).toBeNull(); expect(last.sel).toBe(2); expect(last.rows).toBe(1); expect(last.rel).toBe('user-a');
      log = [];
      act(() => { cb!('SIGNED_IN', sessionFor('user-b')); });
      expect(log.some((f) => f.user === 'user-b')).toBe(true);
      expect(leakFrames('user-b')).toEqual([]);
    });
    it('P2 A -> 500 -> syncSession resolves B: no B frame with A state', async () => {
      await mountA(strict); await fail500(); log = [];
      await syncAs('user-b');
      expect(log.some((f) => f.user === 'user-b')).toBe(true);
      expect(leakFrames('user-b')).toEqual([]);
    });
    it('P3 A -> INITIAL_SESSION(null) -> retryable(no prior) -> syncSession B', async () => {
      await mountA(strict);
      act(() => { cb!('INITIAL_SESSION', null); });
      mockGetUser.mockResolvedValue(err('AuthRetryableFetchError', 0));
      await act(async () => { await api!.refreshSession(); });
      const last = log[log.length - 1];
      expect(last.sel).toBe(2);
      log = [];
      await syncAs('user-b');
      expect(leakFrames('user-b')).toEqual([]);
      expect(log[log.length - 1]).toMatchObject({ user: 'user-b', sel: 0, rows: 0, rel: null });
    });
    it('P4 A -> 500 -> SIGNED_OUT -> SIGNED_IN(B)', async () => {
      await mountA(strict); await fail500();
      act(() => { cb!('SIGNED_OUT', null); });
      expect(log[log.length - 1]).toMatchObject({ user: null, sel: 0, rows: 0, rel: null });
      log = [];
      act(() => { cb!('SIGNED_IN', sessionFor('user-b')); });
      expect(leakFrames('user-b')).toEqual([]);
    });
    it('P5 A -> 500 -> signOut() whose remote call fails and emits no event', async () => {
      await mountA(strict); await fail500();
      mockSignOut.mockResolvedValue({ error: new Error('net') });
      await act(async () => { await api!.signOut(); });
      expect(log[log.length - 1]).toMatchObject({ user: null, sel: 0, rows: 0, rel: null });
    });
    it('P6 A -> 500 -> SIGNED_IN(A) again keeps A state (no spurious reset)', async () => {
      await mountA(strict); await fail500();
      act(() => { cb!('SIGNED_IN', sessionFor('user-a')); });
      expect(log[log.length - 1]).toMatchObject({ user: 'user-a', sel: 2, rows: 1, rel: 'user-a' });
    });
  });
}
