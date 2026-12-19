import { test, expect, type Page } from '@playwright/test';

// H3 usability regression (2026-12-19). On production the open classification legend, separately
// absolute-positioned at the same z-index, covered the admin "Show stations without data" switch at
// 1600x1000: the switch was visible but every click landed on the legend. The fix puts both controls
// in ONE bottom-left flow stack. This spec checks, in a real browser with the real Leaflet map, that
// with the legend OPEN the checkbox and its label are the topmost element at their centres and toggle
// with ordinary (non-forced) clicks, at narrow, intermediate and wide viewports.
//
// READ-ONLY: the switch changes only which stations this admin's browser requests; nothing is written.
// Skip-safe gate mirrors runAdminE2E in playwright.config.ts, as in admin-tier-rbac.spec.ts.
test.skip(
  !process.env.E2E_ADMIN_EMAIL ||
    !process.env.E2E_ADMIN_PASSWORD ||
    process.env.E2E_AUTH_ENABLED !== 'true',
  'admin-tier E2E requires E2E_ADMIN_EMAIL/E2E_ADMIN_PASSWORD + E2E_AUTH_ENABLED=true (skip-safe)',
);

// path: the standalone map and the /matrix-options Database embed (a shorter map). 1366x657 is a common
// short desktop viewport (Leg 1a R1 P2-1: the open legend must not push the switch under the top-left header).
const VIEWPORTS = [
  { name: 'wide', width: 1600, height: 1000, path: '/matrix-map' },
  { name: 'intermediate', width: 1024, height: 768, path: '/matrix-map' },
  { name: 'narrow', width: 390, height: 844, path: '/matrix-map' },
  { name: 'short-desktop', width: 1366, height: 657, path: '/matrix-map' },
  { name: 'embed-wide', width: 1600, height: 1000, path: '/matrix-options' },
  { name: 'embed-short-desktop', width: 1366, height: 657, path: '/matrix-options' },
  // Very short (phone landscape; codex luna R2 P2): the column content can exceed the map height, so the
  // column scrolls and the switch must still be reachable and clickable once scrolled into view. Not run on
  // the /matrix-options embed: at 844x390 that page's side panels leave the map itself about 48px wide
  // (measured), a page-layout limit outside these controls.
  { name: 'phone-landscape', width: 844, height: 390, path: '/matrix-map', mustWheel: true },
] as const;

async function openMap(page: Page, path: string) {
  await page.goto(path);
  if (path === '/matrix-options' && !page.url().includes('/login')) {
    const tablist = page.getByRole('tablist', { name: 'Matrix Options' });
    await expect(tablist).toBeVisible({ timeout: 60_000 });
    const embed = page.getByTestId('matrix-options-interactive-map-embed');
    for (let i = 0; i < 5 && !(await embed.isVisible().catch(() => false)); i++) {
      await tablist.getByRole('tab', { name: 'Database', exact: true }).click();
      await page.waitForTimeout(1500);
    }
    await expect(embed).toBeVisible({ timeout: 60_000 });
  }
}

async function topmostIsInside(page: Page, selector: string, testId: string) {
  return page.evaluate(
    ([sel, id]) => {
      const el = document.querySelector(sel) as HTMLElement | null;
      if (!el) return { ok: false, reason: 'element missing' };
      const r = el.getBoundingClientRect();
      const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2) as HTMLElement | null;
      const inside = !!top && !!top.closest(`[data-testid="${id}"]`);
      return { ok: inside, reason: inside ? '' : `topmost is ${top?.tagName ?? 'null'} ${top?.className?.toString().slice(0, 80) ?? ''}` };
    },
    [selector, testId] as const,
  );
}

test.describe('Matrix map bottom-left controls (admin)', () => {
  // Serial: every case loads the map against the live samples RPC; running them all at once (fullyParallel)
  // put ~16 concurrent RPC calls on the shared database and hit its statement timeout (57014).
  test.describe.configure({ mode: 'serial' });
  for (const vp of VIEWPORTS) {
    test(`switch is hit-testable and toggles with the legend open (${vp.name} ${vp.width}x${vp.height} ${vp.path})`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await openMap(page, vp.path);
      if (page.url().includes('/login')) {
        if (testInfo.project.name === 'chromium-admin-auth') {
          throw new Error(`admin fixture broken: ${vp.path} redirected to /login in chromium-admin-auth.`);
        }
        test.skip();
        return;
      }
      await page.locator('.leaflet-container').first().waitFor({ state: 'visible', timeout: 60_000 });

      const toggle = page.getByTestId('matrix-map-include-empty-toggle');
      // The switch renders only for admins once the group 4a RPC is live (it is, in production).
      await expect(toggle).toBeVisible({ timeout: 60_000 });

      // Worst case: legend expanded (it collapses by default below 768px).
      const summary = page.getByTestId('matrix-map-legend-summary');
      const legend = page.locator('details:has([data-testid="matrix-map-legend-summary"])');
      if (!(await legend.evaluate((d) => (d as HTMLDetailsElement).open))) await summary.click();
      await expect(legend).toHaveAttribute('open', '');

      // Hit tests FIRST (the production defect): the checkbox and the label are the topmost element at their
      // centres, and they toggle with ordinary (non-forced) clicks. On very short maps the left column scrolls,
      // so bring the switch into view first (a user scrolls the column the same way).
      const input = toggle.locator('input[type="checkbox"]');
      // When the column is taller than the map it scrolls. Reach the switch the way a user does: mouse wheel over
      // a control. The wheel must scroll the column and must NOT reach the map: a capture listener on the Leaflet
      // container counts every wheel event that falls through (deterministic; no tile-zoom timing; codex sol R4).
      const column = page.getByTestId('matrix-map-left-column');
      const inView = async () => {
        const c = (await column.boundingBox())!;
        const t = (await toggle.boundingBox())!;
        return t.y >= c.y - 0.5 && t.y + t.height <= c.y + c.height + 0.5;
      };
      // phone landscape must exercise the wheel path (the switch starts below the visible part of the column)
      if ('mustWheel' in vp && vp.mustWheel) expect(await inView()).toBe(false);
      if (!(await inView())) {
        await page.evaluate(() => {
          const w = window as unknown as { __mapWheelEvents: number };
          w.__mapWheelEvents = 0;
          document.querySelector('.leaflet-container')!.addEventListener('wheel', () => { w.__mapWheelEvents += 1; }, { capture: true });
        });
        const over = (await column.locator('> *').first().boundingBox())!;
        await page.mouse.move(over.x + over.width / 2, over.y + Math.min(20, over.height / 2));
        for (let i = 0; i < 15 && !(await inView()); i++) {
          await page.mouse.wheel(0, 120);
          await page.waitForTimeout(150);
        }
        expect(await column.evaluate((c) => c.scrollTop)).toBeGreaterThan(0);
        expect(await inView()).toBe(true);
        expect(await page.evaluate(() => (window as unknown as { __mapWheelEvents: number }).__mapWheelEvents)).toBe(0);
        // Positive control (the counter is not blind): one wheel over a point verified to be the map itself must
        // be counted.
        const mapPoint = await page.evaluate(() => {
          const lc = document.querySelector('.leaflet-container') as HTMLElement;
          const r = lc.getBoundingClientRect();
          for (let fy = 0.1; fy < 0.95; fy += 0.1) {
            for (let fx = 0.95; fx > 0.05; fx -= 0.05) {
              const x = r.left + r.width * fx;
              const y = r.top + r.height * fy;
              const el = document.elementFromPoint(x, y);
              if (el && lc.contains(el)) return { x, y };
            }
          }
          return null;
        });
        expect(mapPoint).not.toBeNull();
        await page.mouse.move(mapPoint!.x, mapPoint!.y);
        await page.mouse.wheel(0, 120);
        await expect
          .poll(() => page.evaluate(() => (window as unknown as { __mapWheelEvents: number }).__mapWheelEvents))
          .toBeGreaterThan(0);
      }
      await toggle.scrollIntoViewIfNeeded();
      expect(await topmostIsInside(page, '[data-testid="matrix-map-include-empty-toggle"] input', 'matrix-map-include-empty-toggle')).toEqual({ ok: true, reason: '' });
      expect(await topmostIsInside(page, '[data-testid="matrix-map-include-empty-toggle"]', 'matrix-map-include-empty-toggle')).toEqual({ ok: true, reason: '' });

      // Ordinary clicks (no force): checkbox on, label text off.
      await expect(input).not.toBeChecked();
      await input.click();
      await expect(input).toBeChecked();
      await toggle.getByText('Show stations without data (admin)').click();
      await expect(input).not.toBeChecked();

      // Same stack, switch above the legend, no overlap.
      const stack = page.getByTestId('matrix-map-bottom-left-controls');
      await expect(stack.getByTestId('matrix-map-include-empty-toggle')).toHaveCount(1);
      await toggle.scrollIntoViewIfNeeded();
      const tBox = (await toggle.boundingBox())!;
      const lBox = (await legend.boundingBox())!;
      expect(tBox.y + tBox.height).toBeLessThanOrEqual(lBox.y + 0.5);
      expect(tBox.height).toBeGreaterThanOrEqual(44);
      // the switch lies inside the visible map (not pushed below it or clipped by the embed)
      const map = (await page.locator('.leaflet-container').first().boundingBox())!;
      expect(tBox.y).toBeGreaterThanOrEqual(map.y - 0.5);
      expect(tBox.y + tBox.height).toBeLessThanOrEqual(map.y + map.height + 0.5);

      // Keyboard: the switch comes before the legend in focus order and toggles with Space.
      await toggle.scrollIntoViewIfNeeded();
      await input.focus();
      await page.keyboard.press('Space');
      await expect(input).toBeChecked();
      await page.keyboard.press('Space');
      await expect(input).not.toBeChecked();
      await page.keyboard.press('Tab');
      await expect(summary).toBeFocused();
    });
  }
});
