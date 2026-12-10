// Cross-user isolation guard for the Matrix Options Database pages (luna M10 P1, Leg 1a M11 F1,
// Leg 1a M12 F1). Plain ASCII only.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import {
  USER_SWITCH_RELOAD_KEY,
  USER_SWITCH_RELOAD_WINDOW_MS,
  useUserSwitchGuard,
  type AuthIdentity,
} from '../useUserSwitchGuard';

const UNKNOWN: AuthIdentity = { userId: null, signedOut: false }; // loading or a failed check
const SIGNED_OUT: AuthIdentity = { userId: null, signedOut: true };
const A: AuthIdentity = { userId: 'user-a', signedOut: false };
const B: AuthIdentity = { userId: 'user-b', signedOut: false };

function setup(served: string | null, initial: AuthIdentity) {
  const reload = vi.fn();
  const hook = renderHook(({ id }) => useUserSwitchGuard(served, id, reload), {
    initialProps: { id: initial },
  });
  return { reload, hook };
}

describe('useUserSwitchGuard', () => {
  beforeEach(() => {
    window.sessionStorage.clear();
  });
  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  it('served A: unknown (loading) then A is not a switch', () => {
    const { reload, hook } = setup('user-a', UNKNOWN);
    expect(hook.result.current).toBe(false);
    hook.rerender({ id: A });
    expect(hook.result.current).toBe(false);
    expect(reload).not.toHaveBeenCalled();
  });

  it('served A: a failed auth check (null user, not definitive) is never a switch (Leg 1a M12 F1)', () => {
    const { reload, hook } = setup('user-a', A);
    hook.rerender({ id: UNKNOWN });
    expect(hook.result.current).toBe(false);
    hook.rerender({ id: A });
    expect(hook.result.current).toBe(false);
    expect(reload).not.toHaveBeenCalled();
  });

  it('served A, in-place change to B: switched on the first render and reloads once', () => {
    const { reload, hook } = setup('user-a', A);
    expect(hook.result.current).toBe(false);
    hook.rerender({ id: B });
    expect(hook.result.current).toBe(true);
    hook.rerender({ id: B });
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('served A but mounted while B is signed in (cached page restored by Back): switched at mount (Leg 1a M11 F1)', () => {
    const { reload, hook } = setup('user-a', B);
    expect(hook.result.current).toBe(true);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('served A, mounted after a definitive sign-out: switched at mount', () => {
    const { reload, hook } = setup('user-a', SIGNED_OUT);
    expect(hook.result.current).toBe(true);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('served A, A then signed out: switched; A -> signed out -> B never returns to unswitched', () => {
    const { hook } = setup('user-a', A);
    hook.rerender({ id: SIGNED_OUT });
    expect(hook.result.current).toBe(true);
    hook.rerender({ id: B });
    expect(hook.result.current).toBe(true);
  });

  it('latched: once switched, a later unknown or even the served user never un-hides the page (Leg 1a M13 F1)', () => {
    const { hook } = setup('user-a', A);
    hook.rerender({ id: B });
    expect(hook.result.current).toBe(true);
    hook.rerender({ id: UNKNOWN });
    expect(hook.result.current).toBe(true);
    hook.rerender({ id: A });
    expect(hook.result.current).toBe(true);
  });

  it('served anonymously: the first user adopts the page; a later change is a switch', () => {
    const { reload, hook } = setup(null, SIGNED_OUT);
    expect(hook.result.current).toBe(false);
    hook.rerender({ id: A });
    expect(hook.result.current).toBe(false);
    expect(reload).not.toHaveBeenCalled();
    hook.rerender({ id: B });
    expect(hook.result.current).toBe(true);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('an inline reload callback does not reload again on every re-render (Leg 1a M11 F4)', () => {
    const calls: number[] = [];
    const hook = renderHook(({ id }) => useUserSwitchGuard('user-a', id, () => calls.push(1)), {
      initialProps: { id: A },
    });
    hook.rerender({ id: B });
    hook.rerender({ id: B });
    hook.rerender({ id: B });
    expect(calls).toHaveLength(1);
  });

  describe('served payload rebinding (final sol P1-b): router.refresh changes servedUserId without a remount', () => {
    function setupServed(initialServed: string | null, initialId: AuthIdentity) {
      const reload = vi.fn();
      const hook = renderHook(({ served, id }) => useUserSwitchGuard(served, id, reload), {
        initialProps: { served: initialServed, id: initialId },
      });
      return { reload, hook };
    }

    it('A payload -> refresh delivers a B payload while identity is still A: switched at once, one reload', () => {
      const { reload, hook } = setupServed('user-a', A);
      expect(hook.result.current).toBe(false);
      hook.rerender({ served: 'user-b', id: A });
      expect(hook.result.current).toBe(true);
      hook.rerender({ served: 'user-b', id: A });
      expect(reload).toHaveBeenCalledTimes(1);
    });

    it('same-user refresh (A payload again) is not a switch', () => {
      const { reload, hook } = setupServed('user-a', A);
      hook.rerender({ served: 'user-a', id: A });
      hook.rerender({ served: 'user-a', id: UNKNOWN });
      expect(hook.result.current).toBe(false);
      expect(reload).not.toHaveBeenCalled();
    });

    it('anonymous page adopting A, then a refresh delivering a B payload: switched', () => {
      const { reload, hook } = setupServed(null, SIGNED_OUT);
      hook.rerender({ served: null, id: A });          // adoption of the first signed-in user
      expect(hook.result.current).toBe(false);
      hook.rerender({ served: 'user-a', id: A });      // refresh served for the same user
      expect(hook.result.current).toBe(false);
      hook.rerender({ served: 'user-b', id: A });      // refresh served for someone else
      expect(hook.result.current).toBe(true);
      expect(reload).toHaveBeenCalledTimes(1);
    });

    it('anonymous page with no known user adopts the served user of a refresh, then a different signed-in user is a switch', () => {
      const { reload, hook } = setupServed(null, UNKNOWN);
      hook.rerender({ served: 'user-b', id: UNKNOWN });
      expect(hook.result.current).toBe(false);
      hook.rerender({ served: 'user-b', id: B });
      expect(hook.result.current).toBe(false);
      expect(reload).not.toHaveBeenCalled();
      hook.rerender({ served: 'user-b', id: A });
      expect(hook.result.current).toBe(true);
    });

    it('anonymous page, refresh served for B while the browser is definitively signed out: never rendered', () => {
      const { reload, hook } = setupServed(null, SIGNED_OUT);
      hook.rerender({ served: 'user-b', id: SIGNED_OUT });
      expect(hook.result.current).toBe(true);
      expect(reload).toHaveBeenCalledTimes(1);
    });
  });

  it('loop breaker: a second switch for the same served user right after a reload stays closed without reloading', () => {
    const first = setup('user-a', B);
    expect(first.reload).toHaveBeenCalledTimes(1);
    first.hook.unmount();
    // The reloaded page is (wrongly) served for A again while the client still says B.
    const second = setup('user-a', B);
    expect(second.hook.result.current).toBe(true); // still renders nothing of the page
    expect(second.reload).not.toHaveBeenCalled();
    expect(JSON.parse(window.sessionStorage.getItem(USER_SWITCH_RELOAD_KEY) ?? 'null')).toMatchObject({ owner: 'user-a' });
  });

  it('loop breaker: after the window, or for a different served user, it reloads again', () => {
    const t0 = 1_000_000;
    const now = vi.spyOn(Date, 'now').mockReturnValue(t0);
    setup('user-a', B).hook.unmount();
    now.mockReturnValue(t0 + USER_SWITCH_RELOAD_WINDOW_MS + 1);
    const later = setup('user-a', B);
    expect(later.reload).toHaveBeenCalledTimes(1);
    later.hook.unmount();
    const other = setup('user-c', B);
    expect(other.reload).toHaveBeenCalledTimes(1);
  });
});
