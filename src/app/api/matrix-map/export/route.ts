import { createServerClient, type CookieOptions } from '@supabase/ssr';
import { createClient, type SupabaseClient, type User } from '@supabase/supabase-js';
import { cookies } from 'next/headers';
import { NextResponse, type NextRequest } from 'next/server';

import { checkCsrf } from '@/lib/engine-v2/csrf';
import { COORD_TIER_LABEL } from '@/lib/matrix-map/coordinate-provenance';
import {
  S3_EXCLUSION_REASON,
  buildReleaseControlMap,
  fetchReleaseControlledDras,
  fetchUnlocatedSamples,
  MAX_EXPORT_SELECTED_SAMPLE_IDS,
  isRpcMissingError,
  parseReleaseControlledDras,
  snapshotShowsS8,
} from '@/lib/matrix-map/s8-release';
import {
  COVERAGE_EXPORT_PAGE_SIZE,
  COVERAGE_STATUS_LABEL,
  POSITION_KINDS,
  fetchCoverage,
  releaseSignature,
  type CoveragePayload,
  type PositionKind,
  type SourcePositionRow,
} from '@/lib/matrix-map/coverage';
import type { ReleaseControlledDra } from '@/app/(dashboard)/matrix-map/types';

export const runtime = 'nodejs';

const ADMIN_ROLES = ['admin', 'matrix_admin'];
const EXPORT_TYPES = ['selection', 'measurements', 'coverage'] as const;
const MAX_COVERAGE_COLUMNS = 500;
const COVERAGE_COLUMN_RE = /^[^|]{1,400}\|[^|]{1,400}$/;
const MEDIUMS = ['all', 'sediment', 'soil', 'water', 'tissue', 'toxicity', 'community'] as const;
const QA_FLAGS = ['all', 'detected', 'censored'] as const;
const CLASSIFICATIONS = ['all', 'reference', 'impacted', 'unknown'] as const;
const MAX_SELECTED_SAMPLE_IDS = MAX_EXPORT_SELECTED_SAMPLE_IDS;
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

type ExportType = (typeof EXPORT_TYPES)[number];
type MediumFilter = (typeof MEDIUMS)[number];
type QaFilter = (typeof QA_FLAGS)[number];
type ClassificationFilter = (typeof CLASSIFICATIONS)[number];

interface ExportPayload {
  export_type: ExportType;
  selected_sample_ids: string[];
  filters?: {
    medium?: MediumFilter;
    mediums?: Exclude<MediumFilter, 'all'>[];
    substance_ids?: string[];
    qa?: QaFilter;
    classification?: ClassificationFilter;
    date_from?: string;
    date_to?: string;
  };
  selection_token?: string | null;
  // N1 coverage export only: the Coverage view's own filters (never the measurement filters).
  coverage_filters?: { kinds: PositionKind[]; columns: string[] };
}

interface MeasurementRow {
  sample_id: string;
  sample_station_id: string;
  event_date: string | null;
  date_precision: 'exact' | 'undated' | string;
  medium: string;
  substance_id: string | null;
  substance_key: string | null;
  substance_display_name: string;
  value: string | number | null;
  unit: string | null;
  detection_limit: string | number | null;
  qualifier: string | null;
  censored: boolean | null;
  coordinate_quality_tier: string;
  classification: string;
  source_dra_id: string | null;
  source_dra_title: string | null;
}

interface SampleRow {
  id: string;
  station_id: string;
  display_name: string;
  classification: string;
  coordinate_quality_tier: string;
  source_dra_id: string | null;
  bc_region: string | null;
  waterbody: string | null;
  geometry?: { coordinates?: [number, number] };
}

async function createAuthenticatedClient(): Promise<SupabaseClient> {
  const cookieStore = await cookies();
  return createServerClient(
    process.env.NEXT_PUBLIC_SUPABASE_URL!,
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY!,
    {
      cookies: {
        get(name: string) {
          return cookieStore.get(name)?.value;
        },
        set(name: string, value: string, options: CookieOptions) {
          cookieStore.set({ name, value, ...options });
        },
        remove(name: string, options: CookieOptions) {
          cookieStore.set({ name, value: '', ...options });
        },
      },
    },
  );
}

function createServiceRoleClient(): SupabaseClient | NextResponse {
  const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const serviceRoleKey = process.env.SUPABASE_SERVICE_ROLE_KEY;
  if (!url || !serviceRoleKey) {
    return NextResponse.json(
      { error: 'service_role_not_configured' },
      { status: 500 },
    );
  }
  return createClient(url, serviceRoleKey, {
    auth: {
      autoRefreshToken: false,
      persistSession: false,
    },
  });
}

async function requireMatrixMapAdmin(
  client: SupabaseClient,
): Promise<{ user: User } | NextResponse> {
  const {
    data: { user },
    error,
  } = await client.auth.getUser();

  if (error || !user) {
    return NextResponse.json({ error: 'unauthorized' }, { status: 401 });
  }

  const { data: role, error: roleError } = await client
    .from('user_roles')
    .select('role')
    .eq('user_id', user.id)
    .in('role', ADMIN_ROLES)
    .limit(1)
    .maybeSingle();

  if (roleError) {
    return NextResponse.json(
      { error: 'admin_role_query_failed', detail: roleError.message },
      { status: 500 },
    );
  }

  if (!role) {
    return NextResponse.json({ error: 'forbidden' }, { status: 403 });
  }

  return { user };
}

export async function POST(request: NextRequest): Promise<NextResponse> {
  const authClient = await createAuthenticatedClient();
  const auth = await requireMatrixMapAdmin(authClient);
  if (auth instanceof NextResponse) return auth;

  const csrf = checkCsrf(request);
  if (!csrf.ok) {
    const status =
      csrf.reason === 'missing_content_type' ||
      csrf.reason === 'wrong_content_type'
        ? 415
        : 403;
    return NextResponse.json(
      { error: csrf.reason, detail: csrf.detail },
      { status },
    );
  }

  let payload: ExportPayload;
  try {
    payload = parsePayload(await request.json());
  } catch (err) {
    return NextResponse.json(
      { error: 'invalid_payload', detail: (err as Error).message },
      { status: 400 },
    );
  }

  const exportResult =
    payload.export_type === 'selection'
      ? await buildSelectionExport(authClient, payload)
      : payload.export_type === 'coverage'
        ? await buildCoverageExport(authClient, payload)
        : await buildMeasurementsExport(authClient, payload);

  if (exportResult instanceof NextResponse) return exportResult;

  const serviceClient = createServiceRoleClient();
  if (serviceClient instanceof NextResponse) return serviceClient;

  const auditResult = await writeExportAudit({
    serviceClient,
    userId: auth.user.id,
    payload,
    rowCount: exportResult.rowCount,
    byteLength: exportResult.byteLength,
  });
  if (auditResult instanceof NextResponse) return auditResult;

  return new NextResponse(exportResult.csv, {
    status: 200,
    headers: {
      'Content-Type': 'text/csv;charset=utf-8',
      'Content-Disposition': `attachment; filename="${exportResult.filename}"`,
      'Content-Length': String(exportResult.byteLength),
      'Cache-Control': 'private, no-store',
    },
  });
}

function parsePayload(value: unknown): ExportPayload {
  if (!value || typeof value !== 'object') {
    throw new Error('body must be an object');
  }
  const body = value as Record<string, unknown>;
  if (!isOneOf(body.export_type, EXPORT_TYPES)) {
    throw new Error('export_type must be selection, measurements or coverage');
  }
  if (!Array.isArray(body.selected_sample_ids)) {
    throw new Error('selected_sample_ids must be an array');
  }
  const selectedIds = Array.from(new Set(body.selected_sample_ids));
  if (selectedIds.length === 0) {
    throw new Error('at least one selected sample is required');
  }
  if (selectedIds.length > MAX_SELECTED_SAMPLE_IDS) {
    throw new Error(`selected_sample_ids exceeds ${MAX_SELECTED_SAMPLE_IDS}`);
  }
  if (!selectedIds.every((id) => typeof id === 'string' && UUID_RE.test(id))) {
    throw new Error('selected_sample_ids must contain UUID strings');
  }

  const rawFilters =
    body.filters && typeof body.filters === 'object'
      ? (body.filters as Record<string, unknown>)
      : {};
  const filters = {
    medium: isOneOf(rawFilters.medium, MEDIUMS) ? rawFilters.medium : 'all',
    mediums: parseMediumArray(rawFilters.mediums, rawFilters.medium),
    substance_ids: parseUuidArray(rawFilters.substance_ids, 'substance_ids'),
    qa: isOneOf(rawFilters.qa, QA_FLAGS) ? rawFilters.qa : 'all',
    classification: isOneOf(rawFilters.classification, CLASSIFICATIONS)
      ? rawFilters.classification
      : 'all',
    date_from: dateOrEmpty(rawFilters.date_from),
    date_to: dateOrEmpty(rawFilters.date_to),
  };

  return {
    export_type: body.export_type,
    selected_sample_ids: selectedIds,
    filters,
    coverage_filters: body.export_type === 'coverage' ? parseCoverageFilters(body.coverage_filters) : undefined,
    selection_token:
      typeof body.selection_token === 'string' && body.selection_token.trim()
        ? body.selection_token.trim()
        : null,
  };
}

function parseCoverageFilters(value: unknown): { kinds: PositionKind[]; columns: string[] } {
  // Absent -> no coverage filters; present but not a plain object -> reject (never export everything).
  if (value === undefined) value = {};
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    throw new Error('coverage_filters must be an object');
  }
  const raw = value as Record<string, unknown>;
  const kinds = raw.kinds === undefined ? [] : raw.kinds;
  const columns = raw.columns === undefined ? [] : raw.columns;
  if (!Array.isArray(kinds) || !kinds.every((k) => isOneOf(k, POSITION_KINDS))) {
    throw new Error('coverage_filters.kinds must contain coverage status values');
  }
  if (
    !Array.isArray(columns) || columns.length > MAX_COVERAGE_COLUMNS
    || !columns.every((c) => typeof c === 'string' && COVERAGE_COLUMN_RE.test(c))
  ) {
    throw new Error('coverage_filters.columns must contain <table id>|<analyte id> strings');
  }
  return {
    kinds: [...new Set(kinds as PositionKind[])].sort(),
    columns: [...new Set(columns as string[])].sort(),
  };
}

function isOneOf<T extends readonly string[]>(
  value: unknown,
  allowed: T,
): value is T[number] {
  return typeof value === 'string' && (allowed as readonly string[]).includes(value);
}

function dateOrEmpty(value: unknown) {
  if (typeof value !== 'string' || value === '') return '';
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    throw new Error('date filters must use YYYY-MM-DD');
  }
  return value;
}

function parseMediumArray(value: unknown, legacyMedium: unknown): Exclude<MediumFilter, 'all'>[] {
  if (Array.isArray(value)) {
    const next = Array.from(new Set(value));
    if (!next.every((item) => isOneOf(item, MEDIUMS) && item !== 'all')) {
      throw new Error('mediums must contain allowed medium values');
    }
    return next as Exclude<MediumFilter, 'all'>[];
  }

  if (isOneOf(legacyMedium, MEDIUMS) && legacyMedium !== 'all') {
    return [legacyMedium];
  }

  return [];
}

function parseUuidArray(value: unknown, fieldName: string) {
  if (value === undefined) return [];
  if (!Array.isArray(value)) {
    throw new Error(`${fieldName} must be an array`);
  }
  const next = Array.from(new Set(value));
  if (!next.every((id) => typeof id === 'string' && UUID_RE.test(id))) {
    throw new Error(`${fieldName} must contain UUID strings`);
  }
  return next;
}

async function buildSelectionExport(
  authClient: SupabaseClient,
  payload: ExportPayload,
): Promise<{ csv: string; filename: string; rowCount: number; byteLength: number } | NextResponse> {
  const callSamples = (args: Record<string, unknown>) =>
    authClient.schema('matrix_map').rpc('fetch_samples_with_hidden_summary', args);
  // Group 4a (2026-12-19): a selection export lists exactly the stations the caller selected, so
  // it always asks for stations without data too (codex luna R1 P2: a station selected while the
  // admin switch was on must not vanish from the CSV after the switch is turned off). The RPC
  // honours p_include_empty only for admin/matrix_admin; for members it changes nothing.
  let { data, error } = await callSamples({ p_bbox: null, p_include_empty: true });
  // The pre-migration RPC has no p_include_empty and already returns every station.
  if (
    error &&
    ['PGRST202', '42883'].includes(String((error as { code?: unknown }).code ?? ''))
  ) {
    ({ data, error } = await callSamples({ p_bbox: null }));
  }

  if (error) {
    return NextResponse.json(
      { error: 'sample_refetch_failed', detail: error.message },
      { status: 500 },
    );
  }

  const selectedIds = new Set(payload.selected_sample_ids);
  const locatedRows = normalizeSamples(data).filter((sample) => selectedIds.has(sample.id));
  // S8: samples with no verified location are not in the samples RPC. Include the requested ones
  // (degrades silently to none when fetch_unlocated_samples does not exist yet).
  const locatedIds = new Set(locatedRows.map((sample) => sample.id));
  // 'error' (not merely missing): keep located rows and add nothing.
  const unlocatedResult = await fetchUnlocatedSamples(authClient as unknown as Parameters<typeof fetchUnlocatedSamples>[0]);
  const unlocatedRows: SampleRow[] = (unlocatedResult.status === 'ok' ? unlocatedResult.data.unlocated_samples : [])
    .filter((sample) => selectedIds.has(sample.id) && !locatedIds.has(sample.id))
    .map((sample) => ({
      id: sample.id,
      station_id: sample.station_id,
      display_name: sample.display_name,
      classification: sample.classification,
      coordinate_quality_tier: '',
      source_dra_id: sample.source_dra_id,
      bc_region: sample.bc_region,
      waterbody: sample.waterbody,
      geometry: undefined,
    }));
  const rows = [...locatedRows, ...unlocatedRows];
  const unlocatedIdSet = new Set(unlocatedRows.map((sample) => sample.id));
  const csv = rowsToCsv([
    [
      'sample_id',
      'station_id',
      'display_name',
      'classification',
      'coordinate_quality_tier',
      'coordinate_provenance',
      'source_dra_id',
      'bc_region',
      'waterbody',
      'longitude',
      'latitude',
      'coordinate_state',
    ],
    ...rows.map((sample) => [
      sample.id,
      sample.station_id,
      sample.display_name,
      sample.classification,
      sample.coordinate_quality_tier,
      COORD_TIER_LABEL[sample.coordinate_quality_tier as keyof typeof COORD_TIER_LABEL] || '',
      sample.source_dra_id ?? '',
      sample.bc_region ?? '',
      sample.waterbody ?? '',
      String(sample.geometry?.coordinates?.[0] ?? ''),
      String(sample.geometry?.coordinates?.[1] ?? ''),
      unlocatedIdSet.has(sample.id) ? 'unlocated' : 'located',
    ]),
  ]);
  return {
    csv,
    filename: datedFilename('matrix-map-selection'),
    rowCount: rows.length,
    byteLength: Buffer.byteLength(csv, 'utf8'),
  };
}

/**
 * Zero-area samples probe: returns true only when the samples RPC answers and its
 * data_snapshot_version carries no S8 marker (the migration is genuinely absent). Any error or
 * unreadable answer returns false, so the caller fails closed ('unknown').
 */
async function snapshotProvesPreS8(authClient: SupabaseClient): Promise<boolean> {
  try {
    const { data, error } = await authClient
      .schema('matrix_map')
      .rpc('fetch_samples_with_hidden_summary', {
        p_bbox: { min_lng: 0, min_lat: 0, max_lng: 0, max_lat: 0 },
      });
    if (error || data === null || typeof data !== 'object' || Array.isArray(data)) return false;
    const version = (data as { data_snapshot_version?: unknown }).data_snapshot_version;
    return typeof version === 'string' && !snapshotShowsS8(version);
  } catch {
    return false;
  }
}

async function buildMeasurementsExport(
  authClient: SupabaseClient,
  payload: ExportPayload,
): Promise<{ csv: string; filename: string; rowCount: number; byteLength: number } | NextResponse> {
  // S8: rows and the caller-visible release map are read in ONE database snapshot
  // (fetch_measurements_with_release_state), so a concurrent publication, unpublication, soft delete
  // or restore can never put a held S3 row in the CSV as "eligible" (Leg 1a M7 P3-9).
  let data: unknown;
  let releaseUnknown: boolean;
  let releaseByDra: Record<string, ReleaseControlledDra> = {};
  const combined = await authClient
    .schema('matrix_map')
    .rpc('fetch_measurements_with_release_state', {
      p_sample_ids: payload.selected_sample_ids,
    });
  if (!combined.error) {
    const body = combined.data !== null && typeof combined.data === 'object' && !Array.isArray(combined.data)
      ? (combined.data as { rows?: unknown; release_controlled_dras?: unknown })
      : null;
    if (!body || !Array.isArray(body.rows)) {
      return NextResponse.json(
        { error: 'measurement_refetch_failed', detail: 'unreadable measurements payload' },
        { status: 500 },
      );
    }
    data = body.rows;
    const dras = parseReleaseControlledDras(body.release_controlled_dras);
    releaseUnknown = dras === null;
    releaseByDra = buildReleaseControlMap(dras ?? []);
  } else if (!isRpcMissingError(combined.error)) {
    return NextResponse.json(
      { error: 'measurement_refetch_failed', detail: combined.error.message },
      { status: 500 },
    );
  } else {
    // Combined RPC absent: baseline ("eligible") only when the migration is genuinely absent, i.e.
    // BOTH S8 read RPCs are missing too. Release control present without the combined RPC is a
    // half-applied deployment: rows are exported with eligibility 'unknown' (fail closed).
    const legacy = await authClient
      .schema('matrix_map')
      .rpc('fetch_measurements_for_samples', {
        p_sample_ids: payload.selected_sample_ids,
      });
    if (legacy.error) {
      return NextResponse.json(
        { error: 'measurement_refetch_failed', detail: legacy.error.message },
        { status: 500 },
      );
    }
    data = legacy.data;
    const releaseResult = await fetchReleaseControlledDras(authClient as unknown as Parameters<typeof fetchReleaseControlledDras>[0]);
    if (releaseResult.status === 'missing') {
      const probe = await fetchUnlocatedSamples(authClient as unknown as Parameters<typeof fetchUnlocatedSamples>[0]);
      // All S8 read RPCs missing is baseline only if the samples RPC (same name before and after the
      // migration, so a stale schema cache cannot hide it) shows no S8 marker (luna M7 P2).
      releaseUnknown = probe.status !== 'missing' || !(await snapshotProvesPreS8(authClient));
    } else {
      releaseUnknown = true;
    }
  }
  const filters = payload.filters ?? {};
  const mediumSet = new Set(filters.mediums ?? []);
  const substanceIdSet = new Set(filters.substance_ids ?? []);
  const rows = normalizeMeasurements(data).filter((row) => {
    if (substanceIdSet.size > 0 && (!row.substance_id || !substanceIdSet.has(row.substance_id))) return false;
    if (mediumSet.size > 0 && !mediumSet.has(row.medium as Exclude<MediumFilter, 'all'>)) return false;
    if (filters.medium && filters.medium !== 'all' && row.medium !== filters.medium) return false;
    // censored is boolean | null; use explicit comparisons so a null-censored row is excluded from
    // BOTH "detected" and "censored" (mirrors filter-measurements.ts), never counted as a detect.
    if (filters.qa === 'detected' && row.censored !== false) return false;
    if (filters.qa === 'censored' && row.censored !== true) return false;
    if (
      filters.classification &&
      filters.classification !== 'all' &&
      row.classification !== filters.classification
    ) return false;
    // Undated rows (event_date === null) are excluded whenever a date filter is active (mirrors
    // filter-measurements.ts); the null-guard is explicit, never relying on null coercion.
    const eventDate = row.event_date;
    if (filters.date_from && (eventDate === null || eventDate < filters.date_from)) return false;
    if (filters.date_to && (eventDate === null || eventDate > filters.date_to)) return false;
    return true;
  });

  const csv = rowsToCsv([
    [
      'sample_id',
      'sample_station_id',
      'event_date',
      'date_precision',
      'medium',
      'substance_id',
      'substance_key',
      'substance',
      'value',
      'unit',
      'detection_limit',
      'qualifier',
      'censored',
      'coordinate_quality_tier',
      'coordinate_provenance',
      'classification',
      'source_dra_id',
      'source_dra_title',
      'statistics_eligibility',
      'statistics_exclusion_reason',
      'release_caveat',
      'coordinate_state',
    ],
    ...rows.map((row) => [
      row.sample_id,
      row.sample_station_id,
      row.event_date ?? '',
      row.date_precision,
      row.medium,
      row.substance_id ?? '',
      row.substance_key ?? '',
      row.substance_display_name,
      formatCell(row.value),
      row.unit ?? '',
      formatCell(row.detection_limit),
      row.qualifier ?? '',
      row.censored === null ? '' : String(row.censored),
      row.coordinate_quality_tier,
      COORD_TIER_LABEL[row.coordinate_quality_tier as keyof typeof COORD_TIER_LABEL] || '',
      row.classification,
      row.source_dra_id ?? '',
      row.source_dra_title ?? '',
      releaseUnknown ? 'unknown' : releaseStatisticsExcluded(row.source_dra_id, releaseByDra) ? 'excluded' : 'eligible',
      !releaseUnknown && releaseStatisticsExcluded(row.source_dra_id, releaseByDra) ? S3_EXCLUSION_REASON : '',
      releaseUnknown ? '' : (row.source_dra_id && releaseByDra[row.source_dra_id]?.release_caveat) || '',
      row.coordinate_quality_tier === '' ? 'unlocated' : 'located',
    ]),
  ]);
  return {
    csv,
    filename: datedFilename('matrix-map-measurements'),
    rowCount: rows.length,
    byteLength: Buffer.byteLength(csv, 'utf8'),
  };
}

const COVERAGE_CSV_HEADER = [
  'sample_id',
  'sample_station_id',
  'event_date',
  'date_precision',
  'status',
  'source_table_id',
  'source_analyte_id',
  'printed_analyte',
  'substance_key',
  'printed_text',
  'printed_less_than_threshold_dl_meaning_not_established',
  'printed_unit',
  'stored_measurement_value',
  'stored_measurement_unit',
  'stored_measurement_qualifier',
  'stored_measurement_censored',
  'source_dra_id',
  'source_dra_title',
  'release_caveat',
  'coordinate_state',
  'source_occurrence_id',
  'source_table_label',
  'source_page',
  'source_row_index',
  'source_physical_column_index',
  'original_line_sha256',
];

function coverageTotalsSignature(page: CoveragePayload): string {
  return JSON.stringify([page.filtered_total, page.counts_by_kind, releaseSignature(page.release_controlled_dras)]);
}

/**
 * N1 coverage export: pages fetch_coverage_with_release_state_v2 (p_limit 1000) with the Coverage
 * view's own kinds/columns until filtered_total rows are collected. If filtered_total, the counts
 * by kind or the release caveat change between pages, or the pages do not add up to filtered_total,
 * the export is refused: there is never a partial file. Source positions are never measurements:
 * the CSV carries the printed text and, for MEASURED rows only, the stored measurement fields.
 */
async function buildCoverageExport(
  authClient: SupabaseClient,
  payload: ExportPayload,
): Promise<{ csv: string; filename: string; rowCount: number; byteLength: number } | NextResponse> {
  const filters = payload.coverage_filters ?? { kinds: [], columns: [] };
  const client = authClient as unknown as Parameters<typeof fetchCoverage>[0];
  const positions: SourcePositionRow[] = [];
  let first: CoveragePayload | null = null;
  let firstSignature = '';
  let offset = 0;
  for (;;) {
    const result = await fetchCoverage(client, {
      sampleIds: payload.selected_sample_ids,
      kinds: filters.kinds,
      columns: filters.columns,
      limit: COVERAGE_EXPORT_PAGE_SIZE,
      offset,
    });
    if (result.status === 'absent') {
      return NextResponse.json({ error: 'coverage_not_available' }, { status: 404 });
    }
    if (result.status === 'unavailable') {
      return NextResponse.json({ error: 'coverage_refetch_failed' }, { status: 500 });
    }
    const page = result.payload;
    if (first === null) {
      first = page;
      firstSignature = coverageTotalsSignature(page);
    } else if (coverageTotalsSignature(page) !== firstSignature) {
      return NextResponse.json(
        { error: 'coverage_changed_during_export', detail: 'Coverage records changed while exporting; no file was produced. Try again.' },
        { status: 409 },
      );
    }
    positions.push(...page.positions);
    if (new Set(positions.map((p) => p.source_occurrence_id)).size !== positions.length) {
      return NextResponse.json(
        { error: 'coverage_duplicate_rows', detail: 'Coverage pages overlapped (duplicate source records); no file was produced. Try again.' },
        { status: 409 },
      );
    }
    offset += COVERAGE_EXPORT_PAGE_SIZE;
    if (positions.length >= first.filtered_total || offset >= first.filtered_total) break;
    // A page that returned nothing before filtered_total rows were collected cannot make progress.
    if (page.positions.length === 0) break;
  }
  if (first === null || positions.length !== first.filtered_total) {
    return NextResponse.json(
      { error: 'coverage_incomplete', detail: 'Coverage pages did not add up to the reported total; no file was produced.' },
      { status: 409 },
    );
  }
  const releaseByDra = buildReleaseControlMap(first.release_controlled_dras);
  const csv = rowsToCsv([
    COVERAGE_CSV_HEADER,
    ...positions.map((row) => [
      row.sample_id,
      row.sample_station_id,
      row.event_date ?? '',
      row.date_precision,
      COVERAGE_STATUS_LABEL[row.position_kind],
      row.source_table_id,
      row.source_analyte_id,
      row.printed_analyte,
      row.substance_key ?? '',
      row.printed_text,
      row.printed_threshold ?? '',
      row.printed_unit ?? '',
      row.stored_measurement_value ?? '',
      row.stored_measurement_unit ?? '',
      row.stored_measurement_qualifier ?? '',
      row.stored_measurement_censored ?? '',
      row.source_dra_id ?? '',
      row.source_dra_title ?? '',
      (row.source_dra_id && releaseByDra[row.source_dra_id]?.release_caveat) || '',
      row.coordinate_state,
      row.source_occurrence_id,
      row.source_table_label,
      String(row.source_page),
      String(row.source_row_index),
      String(row.source_physical_column_index),
      row.original_line_sha256,
    ]),
  ]);
  return {
    csv,
    filename: datedFilename('matrix-map-coverage'),
    rowCount: positions.length,
    byteLength: Buffer.byteLength(csv, 'utf8'),
  };
}

function releaseStatisticsExcluded(
  draId: string | null,
  releaseByDra: ReturnType<typeof buildReleaseControlMap>,
): boolean {
  return draId !== null && releaseByDra[draId]?.statistics_mode === 'S3';
}

function normalizeSamples(value: unknown): SampleRow[] {
  const visibleSamples =
    value && typeof value === 'object'
      ? (value as { visible_samples?: unknown }).visible_samples
      : null;
  if (!Array.isArray(visibleSamples)) return [];
  return visibleSamples
    .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object')
    .map((item) => ({
      id: stringField(item.id),
      station_id: stringField(item.station_id),
      display_name: stringField(item.display_name),
      classification: stringField(item.classification),
      coordinate_quality_tier: stringField(item.coordinate_quality_tier),
      source_dra_id: nullableString(item.source_dra_id),
      bc_region: nullableString(item.bc_region),
      waterbody: nullableString(item.waterbody),
      geometry:
        item.geometry && typeof item.geometry === 'object'
          ? (item.geometry as SampleRow['geometry'])
          : undefined,
    }))
    .filter((sample) => sample.id);
}

function normalizeMeasurements(value: unknown): MeasurementRow[] {
  if (!Array.isArray(value)) return [];
  return value
    .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object')
    .map((item) => ({
      sample_id: stringField(item.sample_id),
      sample_station_id: stringField(item.sample_station_id) || stringField(item.station_id),
      // nullableString (NOT stringField): undated rows stay null so the date null-guard above works.
      event_date: nullableString(item.event_date),
      date_precision:
        nullableString(item.date_precision) ??
        (nullableString(item.event_date) === null ? 'undated' : 'exact'),
      medium: stringField(item.medium),
      substance_id: nullableString(item.substance_id),
      substance_key: nullableString(item.substance_key),
      substance_display_name:
        stringField(item.substance_display_name) || stringField(item.substance),
      value: scalarField(item.value),
      unit: nullableString(item.unit),
      detection_limit: scalarField(item.detection_limit),
      qualifier: nullableString(item.qualifier),
      censored: typeof item.censored === 'boolean' ? item.censored : null,
      coordinate_quality_tier: stringField(item.coordinate_quality_tier),
      classification: stringField(item.classification),
      source_dra_id: nullableString(item.source_dra_id),
      source_dra_title: nullableString(item.source_dra_title) || nullableString(item.dra_title),
    }))
    .filter((row) => row.sample_id);
}

async function writeExportAudit({
  serviceClient,
  userId,
  payload,
  rowCount,
  byteLength,
}: {
  serviceClient: SupabaseClient;
  userId: string;
  payload: ExportPayload;
  rowCount: number;
  byteLength: number;
}): Promise<true | NextResponse> {
  const filterSummary = payload.export_type === 'coverage'
    ? {
        export_type: payload.export_type,
        selected_sample_count: payload.selected_sample_ids.length,
        filters: {
          kinds: payload.coverage_filters?.kinds ?? [],
          columns: payload.coverage_filters?.columns ?? [],
        },
        row_count: rowCount,
      }
    : {
        export_type: payload.export_type,
        selected_sample_count: payload.selected_sample_ids.length,
        filters: payload.filters ?? {},
      };

  const { error: exportAuditError } = await serviceClient
    .schema('matrix_map')
    .from('export_audit')
    .insert({
      exported_by: userId,
      selection_token: payload.selection_token ?? null,
      row_count: rowCount,
      bytes: byteLength,
      filter_summary: filterSummary,
    });
  if (exportAuditError) {
    return NextResponse.json(
      { error: 'export_audit_failed', detail: exportAuditError.message },
      { status: 500 },
    );
  }

  const { error: serviceAuditError } = await serviceClient
    .schema('matrix_map')
    .from('service_role_audit')
    .insert({
      rpc_name: 'matrix_map_export_csv',
      invoked_by_role: 'service_role',
      args_summary: filterSummary,
      affected_rows: rowCount,
      notes: 'POST /api/matrix-map/export; client_ip intentionally omitted because forwarding headers are not trusted here; csv_exports budget increment requires DB-side atomic RPC follow-up.',
    });
  if (serviceAuditError) {
    return NextResponse.json(
      { error: 'service_role_audit_failed', detail: serviceAuditError.message },
      { status: 500 },
    );
  }

  return true;
}

function rowsToCsv(rows: string[][]) {
  return rows.map((row) => row.map(escapeCsvCell).join(',')).join('\n');
}

function escapeCsvCell(value: string) {
  const safeValue = /^[=+\-@\t\r]/.test(value) ? `'${value}` : value;
  if (!/[",\n\r]/.test(safeValue)) return safeValue;
  return `"${safeValue.replace(/"/g, '""')}"`;
}

function stringField(value: unknown) {
  return typeof value === 'string' ? value : '';
}

function nullableString(value: unknown) {
  return typeof value === 'string' ? value : null;
}

function scalarField(value: unknown) {
  if (typeof value === 'number' || typeof value === 'string') return value;
  return null;
}

function formatCell(value: string | number | null) {
  return value === null ? '' : String(value);
}

function datedFilename(prefix: string) {
  return `${prefix}-${new Date().toISOString().slice(0, 10)}.csv`;
}
