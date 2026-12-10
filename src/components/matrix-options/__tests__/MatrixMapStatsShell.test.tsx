import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, act } from '@testing-library/react';
import { MatrixMapStatsShell } from '../MatrixMapStatsShell';
import { useMatrixMapMeasurementStore } from '@/stores/matrix-map/measurementStore';
import { useMatrixMapFilterStore, DEFAULT_MATRIX_MAP_FILTER_STATE } from '@/stores/matrix-map/filterStore';
import { useMatrixMapSelectionStore } from '@/stores/matrix-map/selectionStore';
import { useMatrixMapReleaseControlStore } from '@/stores/matrix-map/releaseControlStore';
import type { MatrixMapSelectionStatsProps } from '../MatrixMapSelectionStats';

// Mock the Zustand stores
vi.mock('@/stores/matrix-map/measurementStore', () => ({
  useMatrixMapMeasurementStore: vi.fn(),
}));

vi.mock('@/stores/matrix-map/filterStore', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/stores/matrix-map/filterStore')>();
  return {
    ...actual,
    useMatrixMapFilterStore: vi.fn(),
  };
});

vi.mock('@/stores/matrix-map/selectionStore', () => ({
  useMatrixMapSelectionStore: vi.fn(),
}));

// Mock the child component
vi.mock('../MatrixMapSelectionStats', () => ({
  MatrixMapSelectionStats: ({ ready, isLoading, errorMessage }: MatrixMapSelectionStatsProps) => (
    <div data-testid="mock-stats-child">
      <span data-testid="ready">{String(ready)}</span>
      <span data-testid="loading">{String(isLoading)}</span>
      <span data-testid="error">{String(errorMessage)}</span>
    </div>
  ),
}));

describe('MatrixMapStatsShell', () => {
  beforeEach(() => {
    // Release state resolved (migration absent): stats render as before.
    useMatrixMapReleaseControlStore.setState({ status: 'missing' });
  });

  it('renders correctly with default store values', () => {
    vi.mocked(useMatrixMapMeasurementStore).mockImplementation((selector: (state: ReturnType<typeof useMatrixMapMeasurementStore.getState>) => unknown) => {
      const state = {
        rows: [],
        isLoading: false,
        errorMessage: null,
        selectedIdKey: 'sample-1',
      };
      return selector(state as unknown as ReturnType<typeof useMatrixMapMeasurementStore.getState>);
    });

    vi.mocked(useMatrixMapSelectionStore).mockImplementation((selector: (state: ReturnType<typeof useMatrixMapSelectionStore.getState>) => unknown) => {
      const state = {
        selectedSampleIds: ['sample-1'],
      };
      return selector(state as ReturnType<typeof useMatrixMapSelectionStore.getState>);
    });

    vi.mocked(useMatrixMapFilterStore).mockImplementation((selector: (state: ReturnType<typeof useMatrixMapFilterStore.getState>) => unknown) => {
      const state = {
        filterState: DEFAULT_MATRIX_MAP_FILTER_STATE,
      };
      return selector(state as ReturnType<typeof useMatrixMapFilterStore.getState>);
    });

    render(<MatrixMapStatsShell />);
    
    expect(screen.getByTestId('matrix-map-left-panel-stats-shell')).toBeInTheDocument();
    expect(screen.getByTestId('mock-stats-child')).toBeInTheDocument();
    
    // It should be ready because selectedIdKey === selectedSampleIds.join('|')
    expect(screen.getByTestId('ready')).toHaveTextContent('true');
    expect(screen.getByTestId('loading')).toHaveTextContent('false');
  });

  it('passes ready=false when selectedIdKey does not match current selection', () => {
    vi.mocked(useMatrixMapMeasurementStore).mockImplementation((selector: (state: ReturnType<typeof useMatrixMapMeasurementStore.getState>) => unknown) => {
      const state = {
        rows: [],
        isLoading: false,
        errorMessage: null,
        selectedIdKey: 'sample-1', // different from selection
      };
      return selector(state as unknown as ReturnType<typeof useMatrixMapMeasurementStore.getState>);
    });

    vi.mocked(useMatrixMapSelectionStore).mockImplementation((selector: (state: ReturnType<typeof useMatrixMapSelectionStore.getState>) => unknown) => {
      const state = {
        selectedSampleIds: ['sample-2'],
      };
      return selector(state as ReturnType<typeof useMatrixMapSelectionStore.getState>);
    });

    vi.mocked(useMatrixMapFilterStore).mockImplementation((selector: (state: ReturnType<typeof useMatrixMapFilterStore.getState>) => unknown) => {
      const state = {
        filterState: DEFAULT_MATRIX_MAP_FILTER_STATE,
      };
      return selector(state as ReturnType<typeof useMatrixMapFilterStore.getState>);
    });

    render(<MatrixMapStatsShell />);
    
    expect(screen.getByTestId('ready')).toHaveTextContent('false');
  });

  it('passes ready=false and isLoading=true when loading', () => {
    vi.mocked(useMatrixMapMeasurementStore).mockImplementation((selector: (state: ReturnType<typeof useMatrixMapMeasurementStore.getState>) => unknown) => {
      const state = {
        rows: [],
        isLoading: true,
        errorMessage: null,
        selectedIdKey: 'sample-1',
      };
      return selector(state as unknown as ReturnType<typeof useMatrixMapMeasurementStore.getState>);
    });

    vi.mocked(useMatrixMapSelectionStore).mockImplementation((selector: (state: ReturnType<typeof useMatrixMapSelectionStore.getState>) => unknown) => {
      const state = {
        selectedSampleIds: ['sample-1'],
      };
      return selector(state as ReturnType<typeof useMatrixMapSelectionStore.getState>);
    });

    vi.mocked(useMatrixMapFilterStore).mockImplementation((selector: (state: ReturnType<typeof useMatrixMapFilterStore.getState>) => unknown) => {
      const state = {
        filterState: DEFAULT_MATRIX_MAP_FILTER_STATE,
      };
      return selector(state as ReturnType<typeof useMatrixMapFilterStore.getState>);
    });

    render(<MatrixMapStatsShell />);
    
    expect(screen.getByTestId('ready')).toHaveTextContent('false');
    expect(screen.getByTestId('loading')).toHaveTextContent('true');
  });

  it('passes error state through to child', () => {
    vi.mocked(useMatrixMapMeasurementStore).mockImplementation((selector: (state: ReturnType<typeof useMatrixMapMeasurementStore.getState>) => unknown) => {
      const state = {
        rows: [],
        isLoading: false,
        errorMessage: 'Test error message',
        selectedIdKey: 'sample-1',
      };
      return selector(state as unknown as ReturnType<typeof useMatrixMapMeasurementStore.getState>);
    });

    vi.mocked(useMatrixMapSelectionStore).mockImplementation((selector: (state: ReturnType<typeof useMatrixMapSelectionStore.getState>) => unknown) => {
      const state = {
        selectedSampleIds: ['sample-1'],
      };
      return selector(state as ReturnType<typeof useMatrixMapSelectionStore.getState>);
    });

    vi.mocked(useMatrixMapFilterStore).mockImplementation((selector: (state: ReturnType<typeof useMatrixMapFilterStore.getState>) => unknown) => {
      const state = {
        filterState: DEFAULT_MATRIX_MAP_FILTER_STATE,
      };
      return selector(state as ReturnType<typeof useMatrixMapFilterStore.getState>);
    });

    render(<MatrixMapStatsShell />);
    
    expect(screen.getByTestId('error')).toHaveTextContent('Test error message');
  });
  it('G2: renders no statistics while release state is idle or loading', () => {
    vi.mocked(useMatrixMapMeasurementStore).mockImplementation((selector: (state: ReturnType<typeof useMatrixMapMeasurementStore.getState>) => unknown) =>
      selector({ rows: [], isLoading: false, errorMessage: null, selectedIdKey: 'sample-1' } as unknown as ReturnType<typeof useMatrixMapMeasurementStore.getState>));
    vi.mocked(useMatrixMapSelectionStore).mockImplementation((selector: (state: ReturnType<typeof useMatrixMapSelectionStore.getState>) => unknown) =>
      selector({ selectedSampleIds: ['sample-1'] } as ReturnType<typeof useMatrixMapSelectionStore.getState>));
    vi.mocked(useMatrixMapFilterStore).mockImplementation((selector: (state: ReturnType<typeof useMatrixMapFilterStore.getState>) => unknown) =>
      selector({ filterState: DEFAULT_MATRIX_MAP_FILTER_STATE } as ReturnType<typeof useMatrixMapFilterStore.getState>));

    useMatrixMapReleaseControlStore.setState({ status: 'idle' });
    render(<MatrixMapStatsShell />);
    expect(screen.getByTestId('matrix-map-stats-release-pending').textContent).toBe(
      'Checking release-control state before computing statistics.',
    );
    expect(screen.queryByTestId('mock-stats-child')).not.toBeInTheDocument();

    act(() => useMatrixMapReleaseControlStore.setState({ status: 'loading' }));
    expect(screen.getByTestId('matrix-map-stats-release-pending')).toBeInTheDocument();
    expect(screen.queryByTestId('mock-stats-child')).not.toBeInTheDocument();

    // missing: identical to the pre-S8 baseline (stats render, no pending notice).
    act(() => useMatrixMapReleaseControlStore.setState({ status: 'missing' }));
    expect(screen.queryByTestId('matrix-map-stats-release-pending')).not.toBeInTheDocument();
    expect(screen.getByTestId('mock-stats-child')).toBeInTheDocument();

    act(() => useMatrixMapReleaseControlStore.setState({ status: 'ready' }));
    expect(screen.queryByTestId('matrix-map-stats-release-pending')).not.toBeInTheDocument();
    expect(screen.getByTestId('mock-stats-child')).toBeInTheDocument();
  });
});
