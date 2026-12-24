// MatrixDashboard -> Measurement Workbench location lookup wiring (display only): the lookup the page
// hands to the right panel is built from the server payload and each viewport payload for ONE data
// snapshot, confirms unlocated samples only for the same user and snapshot, and is withheld when no
// user is known. Synthetic fixtures only. Plain ASCII only.

import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { MatrixMapData, MatrixSample } from '@/app/(dashboard)/matrix-map/types';
import { useMatrixMapReleaseControlStore } from '@/stores/matrix-map/releaseControlStore';
import { resolveSampleLocation, type SampleLocationLookup } from '../matrix-options/sampleLocation';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ refresh: vi.fn(), push: vi.fn(), replace: vi.fn(), back: vi.fn(), forward: vi.fn(), prefetch: vi.fn() }),
}));
vi.mock('@/components/MathRenderer', () => ({ default: () => <div /> }));
vi.mock('../ConceptualMatrix', () => ({ default: () => <div /> }));
vi.mock('../TWGReviewPortal', () => ({ default: () => <div /> }));
vi.mock('../matrix-options/SsdWorkbench', () => ({ default: () => <div /> }));
vi.mock('leaflet/dist/leaflet.css', () => ({}));
vi.mock('leaflet.markercluster/dist/MarkerCluster.css', () => ({}));
vi.mock('leaflet.markercluster/dist/MarkerCluster.Default.css', () => ({}));
vi.mock('@/lib/admin-utils', () => ({
  checkCurrentUserAdminStatus: vi.fn(() => new Promise<boolean>(() => {})),
}));
// The release-control RPCs never settle here: each test sets the store state it needs.
vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({ schema: () => ({ rpc: () => new Promise(() => {}) }) }),
}));
let mockAuthUserId: string | null = 'user-a';
vi.mock('@/contexts/AuthContext', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/contexts/AuthContext')>()),
  useOptionalAuthUserId: () => mockAuthUserId,
  useOptionalAuthIdentity: () => ({ userId: mockAuthUserId, signedOut: false }),
}));

// Capture what the page passes to the map and to the workbench.
let onMapDataChange: ((data: MatrixMapData) => void) | undefined;
let lastLookup: SampleLocationLookup | null | undefined;
vi.mock('@/app/(dashboard)/matrix-map/MatrixMapLoader', () => ({
  default: (props: { onMapDataChange?: (data: MatrixMapData) => void }) => {
    onMapDataChange = props.onMapDataChange;
    return <div data-testid="matrix-map-loader-mock" />;
  },
}));
vi.mock('../matrix-options/MatrixMapRightPanel', () => ({
  MatrixMapRightPanel: (props: { locationLookup?: SampleLocationLookup | null }) => {
    lastLookup = props.locationLookup;
    return <div data-testid="right-panel-mock" />;
  },
}));
vi.mock('../matrix-options/MatrixMapLeftPanel', () => ({ MatrixMapLeftPanel: () => <div /> }));

import MatrixDashboard from '../MatrixDashboard';

const PROPS = {
  guideContent: '',
  // Same descriptor as MatrixDashboard.test.tsx (the type pins the released paper version).
  paperRelease: {
    documentVersion: '1.0.11-remediated-7-8-successor-20260918-D',
    sha256: 'feb62bd63c46f9b799a705da9ccb6db41974512ca4c73d9582111eeb3ae47337',
    bytes: 541959,
    releaseIdentity:
      'matrix-options-paper:1.0.11-remediated-7-8-successor-20260918-D:feb62bd63c46f9b799a705da9ccb6db41974512ca4c73d9582111eeb3ae47337',
    persistenceState: 'DISABLED_PENDING_LIVE_CONTRACT' as const,
    content: 'V16 authenticated paper bytes',
  },
  servedUserId: 'user-a',
} as const;

function sample(id: string, lon: number, lat: number, tier: MatrixSample['coordinate_quality_tier'] = 'medium'): MatrixSample {
  return {
    id, bnrrm_station_id: null, station_id: `STA-${id}`, display_name: `Synthetic ${id}`,
    geometry: { type: 'Point', coordinates: [lon, lat] }, coordinate_quality_tier: tier,
    coordinate_source: 'synthetic', classification: 'unknown', classification_source: 'data_unknown',
    classification_rationale: null, classification_confidence: null, source_dra_id: 'dra-1', public: false,
    bc_region: null, waterbody: null, waterbody_type: null,
  };
}

function mapData(samples: MatrixSample[], snapshot: string): MatrixMapData {
  return { visible_samples: samples, hidden_sample_count: 0, hidden_dra_count: 0, hidden_dra_ids: [], data_snapshot_version: snapshot };
}

function openDatabase(initial: MatrixMapData) {
  const utils = render(<MatrixDashboard {...PROPS} initialMapData={initial} />);
  fireEvent.click(screen.getByRole('tab', { name: /^Database$/ }));
  return utils;
}

const state = (id: string, tier: MatrixSample['coordinate_quality_tier'] | null = 'medium') =>
  resolveSampleLocation(lastLookup ?? null, id, tier);

describe('MatrixDashboard location lookup for the workbench', () => {
  beforeEach(() => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, writable: true, value: 1280 });
    mockAuthUserId = 'user-a';
    onMapDataChange = undefined;
    lastLookup = undefined;
    useMatrixMapReleaseControlStore.getState().reset();
  });

  it('an ordinary sample from the server payload resolves located, latitude from GeoJSON [lon, lat], on the map', () => {
    openDatabase(mapData([sample('s-1', -120.5, 50.25)], 'snap-1'));
    expect(state('s-1')).toEqual({ state: 'located', point: { lat: 50.25, lon: -120.5, tier: 'medium' }, onMap: true });
  });

  it('a newly selected post-pan sample (viewport payload, same snapshot) resolves; the earlier one is no longer on the map', () => {
    openDatabase(mapData([sample('s-1', -120.5, 50.25)], 'snap-1'));
    act(() => onMapDataChange!(mapData([sample('s-2', -121, 51)], 'snap-1')));
    expect(state('s-2')).toMatchObject({ state: 'located', onMap: true });
    expect(state('s-1')).toMatchObject({ state: 'located', onMap: false });
  });

  it('a viewport payload for a new snapshot drops everything seen before', () => {
    openDatabase(mapData([sample('s-1', -120.5, 50.25)], 'snap-1'));
    act(() => onMapDataChange!(mapData([sample('s-2', -121, 51)], 'snap-2')));
    expect(state('s-1').state).toBe('unavailable');
    expect(state('s-2').state).toBe('located');
  });

  it('the same id at two points across payloads is a conflict (recorded before the de-duplicated union)', () => {
    openDatabase(mapData([sample('s-1', -120.5, 50.25)], 'snap-1'));
    act(() => onMapDataChange!(mapData([sample('s-1', -120.6, 50.25)], 'snap-1')));
    expect(state('s-1').state).toBe('conflict');
  });

  it('a server refresh (new initialMapData) reseeds the lookup', () => {
    const { rerender } = openDatabase(mapData([sample('s-1', -120.5, 50.25)], 'snap-1'));
    rerender(<MatrixDashboard {...PROPS} initialMapData={mapData([sample('s-3', -122, 49)], 'snap-3')} />);
    expect(state('s-1').state).toBe('unavailable');
    expect(state('s-3').state).toBe('located');
  });

  it('unlocated is confirmed only for the same user, a ready load and the same snapshot', () => {
    openDatabase(mapData([sample('s-1', -120.5, 50.25)], 'snap-1'));
    const unlocated = [{ id: 'u-1' } as never];
    const set = (over: Record<string, unknown>) =>
      act(() => useMatrixMapReleaseControlStore.setState({
        loadedForUserId: 'user-a', status: 'ready', unlocatedStatus: 'ok', loadSnapshot: 'snap-1', unlocated, ...over,
      }));
    set({});
    expect(state('u-1', null).state).toBe('unlocated');
    set({ loadSnapshot: 'snap-0' });
    expect(state('u-1', null).state).toBe('unavailable');
    set({ status: 'loading' });
    expect(state('u-1', null).state).toBe('unavailable');
    set({ unlocatedStatus: 'error' });
    expect(state('u-1', null).state).toBe('unavailable');
    set({ loadedForUserId: 'user-b' });
    expect(state('u-1', null).state).toBe('unavailable');
  });

  it('after the Database tab remounts the map, only the server payload counts as currently on the map', () => {
    openDatabase(mapData([sample('s-1', -120.5, 50.25)], 'snap-1'));
    act(() => onMapDataChange!(mapData([sample('s-2', -121, 51)], 'snap-1')));
    expect(state('s-2')).toMatchObject({ state: 'located', onMap: true });
    fireEvent.click(screen.getByRole('tab', { name: /^Calculator$/ }));
    fireEvent.click(screen.getByRole('tab', { name: /^Database$/ }));
    expect(state('s-1')).toMatchObject({ state: 'located', onMap: true });
    expect(state('s-2')).toMatchObject({ state: 'located', onMap: false });
  });

  it('a page served for another user renders no workbench and passes no lookup', () => {
    mockAuthUserId = 'user-b';
    render(<MatrixDashboard {...PROPS} initialMapData={mapData([sample('s-1', -120.5, 50.25)], 'snap-1')} />);
    expect(screen.queryByTestId('right-panel-mock')).toBeNull();
    expect(lastLookup).toBeUndefined();
  });

  it('no known user: no lookup at all (every coordinate fails closed)', () => {
    mockAuthUserId = null;
    openDatabase(mapData([sample('s-1', -120.5, 50.25)], 'snap-1'));
    expect(lastLookup).toBeNull();
  });
});
