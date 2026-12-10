/**
 * H1: the previous user's Matrix Map selection and measurement rows must not survive a change
 * of authenticated user (A -> B or A -> null) even when no SIGNED_OUT event fires. The initial
 * null -> A transition and same-user token refreshes must NOT reset.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import type { ReactNode } from 'react';
import { AuthProvider, useAuth } from '../AuthContext';
import { useMatrixMapSelectionStore } from '@/stores/matrix-map/selectionStore';
import { useMatrixMapMeasurementStore } from '@/stores/matrix-map/measurementStore';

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

function sessionFor(id: string, token = 'tok') {
  return { user: { id }, access_token: token, token_type: 'bearer' };
}

function wrapper({ children }: { children: ReactNode }) {
  return <AuthProvider>{children}</AuthProvider>;
}

function seedMapState() {
  useMatrixMapSelectionStore.setState({ selectedSampleId: 's1', selectedSampleIds: ['s1', 's2'] });
  useMatrixMapMeasurementStore.getState().setRows('s1|s2', [
    { sample_id: 's1' } as never,
  ]);
}

async function mountSignedInAs(id: string) {
  mockGetUser.mockResolvedValue({ data: { user: { id } }, error: null });
  mockGetSession.mockResolvedValue({ data: { session: sessionFor(id) }, error: null });
  const hook = renderHook(() => useAuth(), { wrapper });
  await act(async () => { await Promise.resolve(); });
  await act(async () => { await Promise.resolve(); });
  expect(hook.result.current.user?.id).toBe(id);
  return hook;
}

describe('AuthContext map-state reset on user change (H1)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    authCallback = null;
    mockOnAuthStateChange.mockImplementation((cb: AuthCallback) => {
      authCallback = cb;
      return { data: { subscription: { unsubscribe: vi.fn() } } };
    });
    useMatrixMapSelectionStore.getState().clearSampleSelection();
    useMatrixMapMeasurementStore.getState().clear();
  });

  it('does not reset on the initial null -> A transition', async () => {
    seedMapState();
    await mountSignedInAs('user-a');
    expect(useMatrixMapSelectionStore.getState().selectedSampleIds).toEqual(['s1', 's2']);
    expect(useMatrixMapMeasurementStore.getState().rows).toHaveLength(1);
  });

  it('does not reset on a token refresh for the same user', async () => {
    await mountSignedInAs('user-a');
    seedMapState();
    act(() => { authCallback?.('TOKEN_REFRESHED', sessionFor('user-a', 'tok2')); });
    expect(useMatrixMapSelectionStore.getState().selectedSampleIds).toEqual(['s1', 's2']);
    expect(useMatrixMapMeasurementStore.getState().rows).toHaveLength(1);
  });

  it('resets selection and measurements on A -> B without SIGNED_OUT', async () => {
    await mountSignedInAs('user-a');
    seedMapState();
    act(() => { authCallback?.('SIGNED_IN', sessionFor('user-b')); });
    const sel = useMatrixMapSelectionStore.getState();
    expect(sel.selectedSampleIds).toEqual([]);
    expect(sel.selectedSampleId).toBeNull();
    const meas = useMatrixMapMeasurementStore.getState();
    expect(meas.rows).toEqual([]);
    expect(meas.selectedIdKey).toBe('');
  });

  it('A -> B through the session-sync path: no render ever shows user B with A map state', async () => {
    mockGetUser.mockResolvedValue({ data: { user: { id: 'user-a' } }, error: null });
    mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-a') }, error: null });
    const seen: Array<{ user: string | null; selected: number }> = [];
    const { result } = renderHook(() => {
      const auth = useAuth();
      seen.push({
        user: auth.user?.id ?? null,
        selected: useMatrixMapSelectionStore.getState().selectedSampleIds.length,
      });
      return auth;
    }, { wrapper });
    await act(async () => { await Promise.resolve(); });
    await act(async () => { await Promise.resolve(); });
    seedMapState();
    mockGetUser.mockResolvedValue({ data: { user: { id: 'user-b' } }, error: null });
    mockGetSession.mockResolvedValue({ data: { session: sessionFor('user-b') }, error: null });
    await act(async () => { await result.current.refreshSession(); });
    expect(result.current.user?.id).toBe('user-b');
    const leaked = seen.filter((r) => r.user === 'user-b' && r.selected > 0);
    expect(leaked).toEqual([]);
    expect(useMatrixMapMeasurementStore.getState().rows).toEqual([]);
  });

  it('resets on A -> null through the session-sync path (no auth event)', async () => {
    const { result } = await mountSignedInAs('user-a');
    seedMapState();
    mockGetUser.mockResolvedValue({ data: { user: null }, error: null });
    await act(async () => { await result.current.refreshSession(); });
    expect(result.current.user).toBeNull();
    expect(useMatrixMapSelectionStore.getState().selectedSampleIds).toEqual([]);
    expect(useMatrixMapMeasurementStore.getState().rows).toEqual([]);
  });

  it('INITIAL_SESSION with no session is not a user change: map state kept (luna M11 P2-1)', async () => {
    await mountSignedInAs('user-a');
    seedMapState();
    act(() => { authCallback?.('INITIAL_SESSION', null); });
    expect(useMatrixMapSelectionStore.getState().selectedSampleIds).toEqual(['s1', 's2']);
    expect(useMatrixMapMeasurementStore.getState().rows).toHaveLength(1);
  });

  it('a failed check (500) is not a user change: map state kept (luna M11 P2-1)', async () => {
    const { result } = await mountSignedInAs('user-a');
    seedMapState();
    mockGetUser.mockResolvedValue({
      data: { user: null },
      error: Object.assign(new Error('server'), { name: 'AuthApiError', status: 500 }),
    });
    await act(async () => { await result.current.refreshSession(); });
    expect(result.current.user).toBeNull();
    expect(useMatrixMapSelectionStore.getState().selectedSampleIds).toEqual(['s1', 's2']);
    expect(useMatrixMapMeasurementStore.getState().rows).toHaveLength(1);
  });

  it('a missing session (AuthSessionMissingError) is definitive: map state reset', async () => {
    const { result } = await mountSignedInAs('user-a');
    seedMapState();
    mockGetUser.mockResolvedValue({
      data: { user: null },
      error: Object.assign(new Error('missing'), { name: 'AuthSessionMissingError', status: 400 }),
    });
    await act(async () => { await result.current.refreshSession(); });
    expect(useMatrixMapSelectionStore.getState().selectedSampleIds).toEqual([]);
    expect(useMatrixMapMeasurementStore.getState().rows).toEqual([]);
  });

  it('getUser confirms A but getSession returns null: not a sign-out, A map state kept (luna M12 P2)', async () => {
    const { result } = await mountSignedInAs('user-a');
    seedMapState();
    mockGetUser.mockResolvedValue({ data: { user: { id: 'user-a' } }, error: null });
    mockGetSession.mockResolvedValue({ data: { session: null }, error: null });
    await act(async () => { await result.current.refreshSession(); });
    expect(useMatrixMapSelectionStore.getState().selectedSampleIds).toEqual(['s1', 's2']);
    expect(useMatrixMapMeasurementStore.getState().rows).toHaveLength(1);
  });

  it('getUser confirms B but getSession returns null: A map state still reset (luna M12 P2)', async () => {
    const { result } = await mountSignedInAs('user-a');
    seedMapState();
    mockGetUser.mockResolvedValue({ data: { user: { id: 'user-b' } }, error: null });
    mockGetSession.mockResolvedValue({ data: { session: null }, error: null });
    await act(async () => { await result.current.refreshSession(); });
    expect(useMatrixMapSelectionStore.getState().selectedSampleIds).toEqual([]);
    expect(useMatrixMapMeasurementStore.getState().rows).toEqual([]);
  });

  it('a failed check then B confirmed still resets A map state (A -> unknown -> B)', async () => {
    const { result } = await mountSignedInAs('user-a');
    seedMapState();
    mockGetUser.mockResolvedValue({
      data: { user: null },
      error: Object.assign(new Error('server'), { name: 'AuthApiError', status: 500 }),
    });
    await act(async () => { await result.current.refreshSession(); });
    expect(useMatrixMapSelectionStore.getState().selectedSampleIds).toEqual(['s1', 's2']);
    act(() => { authCallback?.('SIGNED_IN', sessionFor('user-b')); });
    expect(useMatrixMapSelectionStore.getState().selectedSampleIds).toEqual([]);
    expect(useMatrixMapMeasurementStore.getState().rows).toEqual([]);
  });
});
