// Cross-user isolation on the shared map loader (standalone /matrix-map and the Database tab),
// luna M10 P1. Synthetic data only. Plain ASCII only.

import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import type { MatrixMapData } from '../types';

vi.mock('leaflet/dist/leaflet.css', () => ({}));
vi.mock('leaflet.markercluster/dist/MarkerCluster.css', () => ({}));
vi.mock('leaflet.markercluster/dist/MarkerCluster.Default.css', () => ({}));
vi.mock('next/dynamic', () => ({
  default: () =>
    function MatrixMapStub({ initialMapData }: { initialMapData: MatrixMapData }) {
      return <div data-testid="matrix-map-stub">{initialMapData.visible_samples.length} samples</div>;
    },
}));
let mockAuthUserId: string | null = null;
vi.mock('@/contexts/AuthContext', () => ({
  useOptionalAuthIdentity: () => ({ userId: mockAuthUserId, signedOut: false }),
}));

import MatrixMapLoader from '../MatrixMapLoader';

const DATA: MatrixMapData = {
  visible_samples: [],
  hidden_sample_count: 0,
  hidden_dra_count: 0,
  hidden_dra_ids: [],
  data_snapshot_version: 'test',
};

describe('MatrixMapLoader -- cross-user isolation', () => {
  it('renders the map for the page user and nothing of it after an in-place user change', () => {
    const original = window.location;
    const reload = vi.fn();
    Object.defineProperty(window, 'location', { configurable: true, value: { ...original, reload } });
    try {
      window.sessionStorage.clear(); // loop breaker state from an earlier switch test
      mockAuthUserId = 'user-a';
      const { rerender } = render(<MatrixMapLoader initialMapData={DATA} servedUserId="user-a" />);
      expect(screen.getByTestId('matrix-map-stub')).toBeInTheDocument();
      mockAuthUserId = 'user-b';
      rerender(<MatrixMapLoader initialMapData={DATA} servedUserId="user-a" />);
      expect(screen.queryByTestId('matrix-map-stub')).not.toBeInTheDocument();
      expect(screen.getByTestId('matrix-map-user-switched')).toBeInTheDocument();
      expect(reload).toHaveBeenCalledTimes(1);
    } finally {
      mockAuthUserId = null;
      Object.defineProperty(window, 'location', { configurable: true, value: original });
    }
  });

  it('a refresh delivering a payload served for B while identity is still A renders none of it (final sol P1-b)', () => {
    const original = window.location;
    const reload = vi.fn();
    Object.defineProperty(window, 'location', { configurable: true, value: { ...original, reload } });
    try {
      window.sessionStorage.clear();
      mockAuthUserId = 'user-a';
      const { rerender } = render(<MatrixMapLoader initialMapData={DATA} servedUserId="user-a" />);
      expect(screen.getByTestId('matrix-map-stub')).toBeInTheDocument();
      const forB = { ...DATA, data_snapshot_version: 'served-for-b' };
      rerender(<MatrixMapLoader initialMapData={forB} servedUserId="user-b" />);
      expect(screen.queryByTestId('matrix-map-stub')).not.toBeInTheDocument();
      expect(screen.getByTestId('matrix-map-user-switched')).toBeInTheDocument();
      expect(reload).toHaveBeenCalledTimes(1);
    } finally {
      mockAuthUserId = null;
      Object.defineProperty(window, 'location', { configurable: true, value: original });
    }
  });

  it('a map served for A mounted while B is signed in renders nothing of it (Leg 1a M11 F1)', () => {
    const original = window.location;
    const reload = vi.fn();
    Object.defineProperty(window, 'location', { configurable: true, value: { ...original, reload } });
    try {
      window.sessionStorage.clear(); // loop breaker state from an earlier switch test
      mockAuthUserId = 'user-b';
      render(<MatrixMapLoader initialMapData={DATA} servedUserId="user-a" />);
      expect(screen.queryByTestId('matrix-map-stub')).not.toBeInTheDocument();
      expect(screen.getByTestId('matrix-map-user-switched')).toBeInTheDocument();
      expect(reload).toHaveBeenCalledTimes(1);
    } finally {
      mockAuthUserId = null;
      Object.defineProperty(window, 'location', { configurable: true, value: original });
    }
  });
});
