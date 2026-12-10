'use client';

/**
 * Shown instead of a Matrix Options Database page that was rendered for a different user (see
 * useUserSwitchGuard). Nothing of the previous user's page is rendered. The page normally reloads
 * by itself; the button covers the case where the automatic reload was suppressed by the loop
 * breaker.
 */
export function UserSwitchedNotice({ testId }: { testId: string }) {
  return (
    <div
      data-testid={testId}
      className="flex h-full w-full flex-1 flex-col items-center justify-center gap-3 p-8 text-sm text-slate-600 dark:text-slate-300"
    >
      <p>The signed-in user changed. This page must be reloaded before it can be shown.</p>
      <button
        type="button"
        onClick={() => window.location.reload()}
        className="rounded-md border border-slate-300 px-3 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-100 dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-800"
      >
        Reload page
      </button>
    </div>
  );
}
