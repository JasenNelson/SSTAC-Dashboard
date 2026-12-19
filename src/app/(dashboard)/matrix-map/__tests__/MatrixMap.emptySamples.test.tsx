/**
 * Group 4a (2026-12-19): the admin-only "Show stations without data" switch on the matrix map.
 * jsdom never loads Leaflet, so these tests cover the switch's visibility, its store wiring and its
 * reset on unmount; the refetch itself is covered by the route and server-fetch tests.
 * Plain ASCII only.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import React from 'react';

// MatrixMap's init effect does `await import('leaflet')` and then builds the map. With a bare `{ default: {} }`
// mock the import resolves, and on a slow runner (CI) it resolved while the map was still mounted, so init
// reached L.map and threw an unhandled rejection. This inert stub lets init run to completion whatever the
// timing: every property, call and `new` returns the stub, it converts to 0 as a number, and it is not a
// thenable. These tests exercise the switch, its capability gate and its store wiring, not the map itself.
vi.mock('leaflet', () => {
  const stub: unknown = new Proxy(function leafletStub() {}, {
    get: (_target, prop) => {
      if (prop === 'then') return undefined;
      if (prop === Symbol.toPrimitive) return () => 0;
      return stub;
    },
    apply: () => stub,
    construct: () => stub as object,
  });
  return { default: stub };
});
vi.mock('leaflet/dist/leaflet.css', () => ({}));
vi.mock('leaflet.markercluster', () => ({ default: {} }));
vi.mock('leaflet.markercluster/dist/MarkerCluster.css', () => ({}));
vi.mock('leaflet.markercluster/dist/MarkerCluster.Default.css', () => ({}));

const adminMock = vi.hoisted(() => ({ isAdmin: false }));
vi.mock('@/lib/admin-utils', () => ({
  checkCurrentUserAdminStatus: vi.fn(async () => adminMock.isAdmin),
}));

import { MatrixMap } from '../MatrixMap';
import { EMPTY_MATRIX_MAP_DATA, type MatrixMapData } from '../types';
import { useMatrixMapEmptySamplesStore } from '@/stores/matrix-map/emptySamplesStore';

// The post-migration RPC reports empty_samples_included; the pre-migration RPC omits it (null).
const NEW_RPC_DATA: MatrixMapData = { ...EMPTY_MATRIX_MAP_DATA, empty_samples_included: false };
const OLD_RPC_DATA: MatrixMapData = { ...EMPTY_MATRIX_MAP_DATA, empty_samples_included: null };

async function renderMap(data = NEW_RPC_DATA) {
  let utils: ReturnType<typeof render> | undefined;
  await act(async () => {
    utils = render(<MatrixMap initialMapData={data} />);
  });
  return utils!;
}

describe('MatrixMap group 4a include-empty switch', () => {
  beforeEach(() => {
    useMatrixMapEmptySamplesStore.setState({ includeEmptySamples: false });
    // jsdom has no ResizeObserver; a re-render reaches the map's container-resize effect.
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );
  });

  it('is not offered to a non-admin', async () => {
    adminMock.isAdmin = false;
    await renderMap();
    expect(screen.queryByTestId('matrix-map-include-empty-toggle')).toBeNull();
  });

  it('is offered to an admin, off by default, and drives the store', async () => {
    adminMock.isAdmin = true;
    await renderMap();
    const label = await screen.findByTestId('matrix-map-include-empty-toggle');
    const box = label.querySelector('input') as HTMLInputElement;
    expect(box.checked).toBe(false);
    await act(async () => {
      fireEvent.click(box);
    });
    expect(useMatrixMapEmptySamplesStore.getState().includeEmptySamples).toBe(true);
    expect(box.checked).toBe(true);
  });

  it('is not offered to an admin while the pre-migration RPC is live', async () => {
    adminMock.isAdmin = true;
    await renderMap(OLD_RPC_DATA);
    // Let the admin check resolve, then confirm the switch stays hidden.
    await act(async () => {});
    expect(screen.queryByTestId('matrix-map-include-empty-toggle')).toBeNull();
  });

  it('switches itself off when the payload comes from the pre-migration RPC', async () => {
    adminMock.isAdmin = true;
    useMatrixMapEmptySamplesStore.setState({ includeEmptySamples: true });
    await renderMap(OLD_RPC_DATA);
    expect(useMatrixMapEmptySamplesStore.getState().includeEmptySamples).toBe(false);
    expect(screen.queryByTestId('matrix-map-include-empty-toggle')).toBeNull();
  });

  it('stays on while the payload comes from the post-migration RPC', async () => {
    adminMock.isAdmin = true;
    useMatrixMapEmptySamplesStore.setState({ includeEmptySamples: true });
    await renderMap(NEW_RPC_DATA);
    expect(useMatrixMapEmptySamplesStore.getState().includeEmptySamples).toBe(true);
  });

  // H3 usability fix (2026-12-19): on production the open legend (separately absolute-positioned at the
  // same z-index) covered the switch, so admins could see it but not click it; on short viewports the header
  // did. The header, the switch and the legend now live in ONE positioned left column and are in normal flow
  // inside it. The browser-level hit test is
  // e2e/matrix-map-bottom-left-controls.spec.ts; this pins the structure.
  it('shares one left column with the header and the legend, switch between them, nothing positioned inside', async () => {
    adminMock.isAdmin = true;
    await renderMap(NEW_RPC_DATA);
    const label = await screen.findByTestId('matrix-map-include-empty-toggle');
    const summary = screen.getByTestId('matrix-map-legend-summary');
    const column = screen.getByTestId('matrix-map-left-column');
    const stack = screen.getByTestId('matrix-map-bottom-left-controls');
    const legend = summary.closest('details') as HTMLElement;
    const header = screen.getByText(/Samples? loaded/).closest('[data-testid="matrix-map-left-column"] > *') as HTMLElement;
    // one wrapper owns placement and stacking; everything inside is in normal flow
    expect(stack.parentElement).toBe(column);
    expect(header.parentElement).toBe(column);
    expect(label.parentElement).toBe(stack);
    expect(legend.parentElement).toBe(stack);
    expect(column.className).toMatch(/\babsolute\b/);
    expect(column.className).toMatch(/z-\[1000\]/);
    expect(column.className).toMatch(/\bflex-col\b/);
    for (const el of [header, stack, label, legend]) {
      expect(el.className).not.toMatch(/\b(absolute|fixed)\b/);
      expect(el.className).not.toMatch(/\bz-/);
    }
    for (const el of [header, stack, label, legend]) expect(el.className).toMatch(/pointer-events-auto/);
    expect(column.className).toMatch(/pointer-events-none/);
    // every control keeps its natural size; when height runs out the column itself scrolls
    expect(column.className).toMatch(/overflow-y-auto/);
    for (const el of [header, stack, label, legend]) expect(el.className).toMatch(/shrink-0/);
    // visual order = DOM order = keyboard order: header, switch, legend
    expect(header.compareDocumentPosition(label) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(label.compareDocumentPosition(legend) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // 44px minimum target for the switch
    expect(label.className).toMatch(/min-h-\[44px\]/);
  });

  it('turns itself off when the map unmounts', async () => {
    adminMock.isAdmin = true;
    const { unmount } = await renderMap();
    act(() => {
      useMatrixMapEmptySamplesStore.getState().setIncludeEmptySamples(true);
    });
    unmount();
    expect(useMatrixMapEmptySamplesStore.getState().includeEmptySamples).toBe(false);
  });
});
