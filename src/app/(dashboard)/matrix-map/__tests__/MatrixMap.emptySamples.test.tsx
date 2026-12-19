/**
 * Group 4a (2026-12-19): the admin-only "Show stations without data" switch on the matrix map.
 * jsdom never loads Leaflet, so these tests cover the switch's visibility, its store wiring and its
 * reset on unmount; the refetch itself is covered by the route and server-fetch tests.
 * Plain ASCII only.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import React from 'react';

vi.mock('leaflet', () => ({ default: {} }));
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
