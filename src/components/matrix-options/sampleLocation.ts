// Sample location lookup for the Measurement Workbench (display only).
//
// The workbench rows carry no geometry. The page passes a minimal in-memory lookup built from the
// sample payloads already delivered to this user (the server payload and each viewport refetch)
// plus the confirmed unlocated list, all bound to ONE data snapshot. A row is joined only by its
// exact sample_id; a sample seen with two different locations, or both located and unlocated, is a
// conflict, and those are recorded BEFORE any de-duplication. A sample that is not in the current
// snapshot's lookup is "unavailable": no nearby pin, station label or earlier viewport is ever used
// to fill the gap. Coordinates are shown latitude first, from GeoJSON [longitude, latitude].
//
// Plain ASCII only (code point <= 127).

import type { CoordinateQualityTier, MatrixMapData } from '@/app/(dashboard)/matrix-map/types';
import { SNAPSHOT_UNAVAILABLE } from '@/lib/matrix-map/s8-release';

export interface LocatedPoint {
  lat: number;
  lon: number;
  tier: CoordinateQualityTier;
}

type SeenEntry = LocatedPoint | 'conflict' | 'invalid';

/**
 * Samples seen for one data snapshot (never merged across snapshots), plus the valid points of the
 * LATEST payload only: the map pans only to samples in the data it currently holds.
 */
export interface LocationAccumulator {
  snapshot: string | null;
  seen: ReadonlyMap<string, SeenEntry>;
  current: ReadonlyMap<string, LocatedPoint>;
}

export const EMPTY_LOCATION_ACCUMULATOR: LocationAccumulator = { snapshot: null, seen: new Map(), current: new Map() };

const TIERS: readonly CoordinateQualityTier[] = ['high', 'medium', 'low'];

/** A valid GeoJSON point as [longitude, latitude] within range, or null. */
export function pointOf(geometry: unknown, tier: unknown): LocatedPoint | null {
  if (!geometry || typeof geometry !== 'object') return null;
  const g = geometry as { type?: unknown; coordinates?: unknown };
  if (g.type !== 'Point' || !Array.isArray(g.coordinates) || g.coordinates.length < 2) return null;
  const [lon, lat] = g.coordinates as unknown[];
  if (typeof lon !== 'number' || typeof lat !== 'number') return null;
  if (!Number.isFinite(lon) || !Number.isFinite(lat)) return null;
  if (lat < -90 || lat > 90 || lon < -180 || lon > 180) return null;
  if (typeof tier !== 'string' || !TIERS.includes(tier as CoordinateQualityTier)) return null;
  return { lat, lon, tier: tier as CoordinateQualityTier };
}

function samePoint(a: LocatedPoint, b: LocatedPoint): boolean {
  return a.lat === b.lat && a.lon === b.lon && a.tier === b.tier;
}

/**
 * Add one samples payload. A payload for a different snapshot replaces everything seen before; a
 * payload without a usable snapshot adds nothing (freshness cannot be established).
 */
export function accumulateLocations(prev: LocationAccumulator, data: Pick<MatrixMapData, 'visible_samples' | 'data_snapshot_version'>): LocationAccumulator {
  const snapshot = data.data_snapshot_version;
  if (!snapshot || snapshot === SNAPSHOT_UNAVAILABLE) return prev;
  const seen = new Map<string, SeenEntry>(prev.snapshot === snapshot ? prev.seen : []);
  const current = new Map<string, LocatedPoint>();
  for (const sample of data.visible_samples ?? []) {
    if (!sample || typeof sample.id !== 'string') continue;
    const point = pointOf(sample.geometry, sample.coordinate_quality_tier);
    if (point) current.set(sample.id, point);
    const before = seen.get(sample.id);
    const next: SeenEntry = point ?? 'invalid';
    if (before === undefined) seen.set(sample.id, next);
    else if (before === 'conflict') continue;
    else if (before === 'invalid' || next === 'invalid') seen.set(sample.id, before === next ? before : 'conflict');
    else if (!samePoint(before, next as LocatedPoint)) seen.set(sample.id, 'conflict');
  }
  return { snapshot, seen, current };
}

/**
 * The map was (re)mounted and now holds `data` (it reseeds from the server payload without a
 * viewport callback): "currently on the map" becomes that payload's points when it is the same
 * snapshot, and nothing otherwise. What was seen for the snapshot is kept.
 */
export function withCurrentMapData(prev: LocationAccumulator, data: Pick<MatrixMapData, 'visible_samples' | 'data_snapshot_version'>): LocationAccumulator {
  const current = new Map<string, LocatedPoint>();
  if (data.data_snapshot_version && data.data_snapshot_version === prev.snapshot) {
    for (const sample of data.visible_samples ?? []) {
      if (!sample || typeof sample.id !== 'string') continue;
      const point = pointOf(sample.geometry, sample.coordinate_quality_tier);
      if (point) current.set(sample.id, point);
    }
  }
  return { ...prev, current };
}

/** Immutable lookup handed to the workbench, bound to one snapshot (and the current user by the page). */
export interface SampleLocationLookup {
  snapshot: string;
  seen: ReadonlyMap<string, SeenEntry>;
  /** Valid points of the payload the map currently holds (same snapshot). */
  current: ReadonlyMap<string, LocatedPoint>;
  /** Confirmed unlocated sample ids for the same snapshot and user, or null when not confirmed. */
  unlocated: ReadonlySet<string> | null;
}

export function buildSampleLocationLookup(
  acc: LocationAccumulator,
  currentSnapshot: string | null,
  unlocated: { ids: readonly string[]; confirmedForSnapshot: string | null } | null,
): SampleLocationLookup | null {
  if (!currentSnapshot || currentSnapshot === SNAPSHOT_UNAVAILABLE) return null;
  if (acc.snapshot !== currentSnapshot) return null;
  const confirmed = unlocated !== null && unlocated.confirmedForSnapshot === currentSnapshot;
  return {
    snapshot: currentSnapshot,
    seen: acc.seen,
    current: acc.current,
    unlocated: confirmed ? new Set(unlocated!.ids) : null,
  };
}

export type SampleLocationState =
  | {
      state: 'located';
      point: LocatedPoint;
      /** True only when the map's current data holds this sample at this point (it can pan there). */
      onMap: boolean;
    }
  | { state: 'unlocated' }
  | { state: 'unavailable'; reason: string }
  | { state: 'conflict'; reason: string };

/**
 * Location of one row's sample. `rowTier` is what the row's own response reports: a coordinate
 * quality tier (Measurements), 'located' when only the located state is reported (Coverage), or null
 * for no verified location. It must agree with the lookup.
 */
export function resolveSampleLocation(
  lookup: SampleLocationLookup | null,
  sampleId: string,
  rowTier: CoordinateQualityTier | 'located' | null,
): SampleLocationState {
  if (lookup === null) {
    return { state: 'unavailable', reason: 'The current map data could not be matched to this result.' };
  }
  const seen = lookup.seen.get(sampleId);
  const inUnlocated = lookup.unlocated !== null && lookup.unlocated.has(sampleId);
  if (seen === 'conflict') {
    return { state: 'conflict', reason: 'This sample was received with more than one location.' };
  }
  if (seen !== undefined && seen !== 'invalid' && inUnlocated) {
    return { state: 'conflict', reason: 'This sample was received both with a location and as unlocated.' };
  }
  if (seen === 'invalid') {
    return { state: 'unavailable', reason: 'The location received for this sample is not a valid point.' };
  }
  if (seen !== undefined) {
    if (rowTier === null) {
      return { state: 'conflict', reason: 'The map has a location for this sample, but the result reports none.' };
    }
    if (rowTier !== 'located' && rowTier !== seen.tier) {
      return { state: 'conflict', reason: 'The map and the result report different location quality for this sample.' };
    }
    const onMap = lookup.current.get(sampleId);
    return { state: 'located', point: seen, onMap: onMap !== undefined && samePoint(onMap, seen) };
  }
  if (inUnlocated) {
    if (rowTier !== null) {
      return { state: 'conflict', reason: 'The sample is listed as unlocated, but the result reports a location quality.' };
    }
    return { state: 'unlocated' };
  }
  return { state: 'unavailable', reason: 'This sample is not in the map data currently loaded (for example, outside the area loaded so far).' };
}

export const LOCATION_QUALITY_LABEL: Record<CoordinateQualityTier, string> = {
  high: 'Surveyed',
  medium: 'Approximate site centroid',
  low: 'Manually placed, approximate',
};

/** Coordinates as "lat, lon" with up to 5 decimals (about 1 m); full values are in the record details. */
export function formatLatLon(point: Pick<LocatedPoint, 'lat' | 'lon'>): string {
  const short = (n: number) => String(Number(n.toFixed(5)));
  return `${short(point.lat)}, ${short(point.lon)}`;
}

export function locationCellText(loc: SampleLocationState): { primary: string; qualifier: string | null } {
  switch (loc.state) {
    case 'located':
      return { primary: formatLatLon(loc.point), qualifier: LOCATION_QUALITY_LABEL[loc.point.tier] };
    case 'unlocated':
      return { primary: 'No location', qualifier: 'No verified location recorded' };
    case 'conflict':
      return { primary: 'Location conflict', qualifier: null };
    default:
      return { primary: 'Location unavailable', qualifier: null };
  }
}
