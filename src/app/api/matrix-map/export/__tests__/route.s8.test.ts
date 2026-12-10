// S8 admin staging: export CSV additions (unlocated samples, coordinate_state, statistics
// eligibility columns) and silent degradation when the new RPCs are missing.
// Synthetic fixtures only. Plain ASCII only.

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';

const mocks = vi.hoisted(() => ({
  createServerClient: vi.fn(),
  createClient: vi.fn(),
  cookies: vi.fn(),
  checkCsrf: vi.fn(),
}));
vi.mock('@supabase/ssr', () => ({ createServerClient: mocks.createServerClient }));
vi.mock('@supabase/supabase-js', () => ({ createClient: mocks.createClient }));
vi.mock('next/headers', () => ({ cookies: mocks.cookies }));
vi.mock('@/lib/engine-v2/csrf', () => ({ checkCsrf: mocks.checkCsrf }));

import { POST } from '../route';

const LOCATED_ID = '11111111-1111-4111-8111-111111111111';
const UNLOCATED_ID = '55555555-5555-4555-8555-555555555555';
const OTHER_UNLOCATED_ID = '66666666-6666-4666-8666-666666666666';
const COPPER_ID = '33333333-3333-4333-8333-333333333333';
const ERRORED = { data: null, error: { code: '500', message: 'boom' } };
const MISSING = { data: null, error: { code: 'PGRST202', message: 'Could not find the function' } };

function makeRequest(body: unknown) {
  return new NextRequest('http://localhost/api/matrix-map/export', {
    method: 'POST',
    headers: { 'content-type': 'application/json', origin: 'http://localhost:3000' },
    body: JSON.stringify(body),
  });
}

function chain(finalValue: unknown) {
  const api = {
    select: vi.fn(() => api),
    eq: vi.fn(() => api),
    in: vi.fn(() => api),
    limit: vi.fn(() => api),
    maybeSingle: vi.fn(async () => finalValue),
  };
  return api;
}

function setup(rpcByName: Record<string, unknown>) {
  const rpc = vi.fn(async (name: string) => rpcByName[name] ?? MISSING);
  const authClient = {
    auth: {
      getUser: vi.fn(async () => ({
        data: { user: { id: '22222222-2222-4222-8222-222222222222' } },
        error: null,
      })),
    },
    from: vi.fn(() => chain({ data: { role: 'matrix_admin' }, error: null })),
    schema: vi.fn(() => ({ rpc })),
  };
  const serviceClient = {
    schema: vi.fn(() => ({ from: vi.fn(() => ({ insert: vi.fn(async () => ({ error: null })) })) })),
  };
  mocks.createServerClient.mockReturnValue(authClient);
  mocks.createClient.mockReturnValue(serviceClient);
  return rpc;
}

const LOCATED_PAYLOAD = {
  data: {
    visible_samples: [
      {
        id: LOCATED_ID,
        station_id: 'STA-1',
        display_name: 'Located 1',
        classification: 'reference',
        coordinate_quality_tier: 'high',
        source_dra_id: 'dra-plain',
        geometry: { type: 'Point', coordinates: [-123.1, 49.2] },
      },
    ],
  },
  error: null,
};

const UNLOCATED_PAYLOAD = {
  data: {
    unlocated_samples: [
      { id: UNLOCATED_ID, station_id: 'NL-1', display_name: 'No Loc 1', classification: 'impacted', source_dra_id: 'dra-s3' },
      { id: OTHER_UNLOCATED_ID, station_id: 'NL-2', display_name: 'No Loc 2', classification: 'unknown', source_dra_id: 'dra-s3' },
    ],
    total_unlocated: 2,
    returned_count: 2,
    truncated: false,
  },
  error: null,
};

function measurementRow(over: Record<string, unknown>) {
  return {
    sample_id: LOCATED_ID,
    sample_station_id: 'STA-1',
    event_date: '2026-01-02',
    medium: 'sediment',
    substance_id: COPPER_ID,
    substance_key: 'copper',
    substance_display_name: 'Copper',
    value: 1,
    unit: 'mg/kg',
    censored: false,
    coordinate_quality_tier: 'high',
    classification: 'reference',
    source_dra_id: 'dra-plain',
    source_dra_title: 'Plain DRA',
    ...over,
  };
}

function parseCsv(csv: string) {
  const lines = csv.trim().split(/\r?\n/);
  return { header: lines[0].split(','), lines };
}

describe('POST /api/matrix-map/export (S8)', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    process.env.NEXT_PUBLIC_SUPABASE_URL = 'https://example.supabase.co';
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = 'anon-key';
    process.env.SUPABASE_SERVICE_ROLE_KEY = 'service-key';
    mocks.cookies.mockResolvedValue({ get: vi.fn(), set: vi.fn() });
    mocks.checkCsrf.mockReturnValue({ ok: true });
  });

  it('selection export appends coordinate_state and includes only requested unlocated samples', async () => {
    setup({
      fetch_samples_with_hidden_summary: LOCATED_PAYLOAD,
      fetch_unlocated_samples: UNLOCATED_PAYLOAD,
    });
    const response = await POST(makeRequest({
      export_type: 'selection',
      selected_sample_ids: [LOCATED_ID, UNLOCATED_ID],
    }));
    expect(response.status).toBe(200);
    const { header, lines } = parseCsv(await response.text());
    expect(header[header.length - 1]).toBe('coordinate_state');
    expect(lines).toHaveLength(3);
    const located = lines.find((l) => l.startsWith(LOCATED_ID))!.split(',');
    expect(located[located.length - 1]).toBe('located');
    const unlocated = lines.find((l) => l.startsWith(UNLOCATED_ID))!.split(',');
    expect(unlocated[unlocated.length - 1]).toBe('unlocated');
    // tier, longitude and latitude cells are blank
    expect(unlocated.slice(4, 5)[0]).toBe('');
    expect(unlocated[header.indexOf('longitude')]).toBe('');
    expect(unlocated[header.indexOf('latitude')]).toBe('');
    expect(lines.some((l) => l.startsWith(OTHER_UNLOCATED_ID))).toBe(false);
  });

  it('selection export degrades silently when fetch_unlocated_samples is missing', async () => {
    setup({ fetch_samples_with_hidden_summary: LOCATED_PAYLOAD });
    const response = await POST(makeRequest({
      export_type: 'selection',
      selected_sample_ids: [LOCATED_ID, UNLOCATED_ID],
    }));
    expect(response.status).toBe(200);
    const { header, lines } = parseCsv(await response.text());
    expect(header[header.length - 1]).toBe('coordinate_state');
    expect(lines).toHaveLength(2);
    expect(lines[1].endsWith(',located')).toBe(true);
  });

  it('measurements export appends statistics eligibility columns from release control', async () => {
    // Rows and release map come from ONE combined read; the separate RPCs are never consulted.
    setup({
      fetch_measurements_with_release_state: {
        data: {
          rows: [
            measurementRow({}),
            measurementRow({ source_dra_id: 'dra-s3', source_dra_title: 'Controlled DRA', value: 9 }),
            measurementRow({ source_dra_id: 'dra-s1', source_dra_title: 'S1 DRA', value: 3 }),
          ],
          release_controlled_dras: [
            { dra_id: 'dra-s3', statistics_mode: 'S3', release_caveat: 'Synthetic caveat', on_hold: true },
            { dra_id: 'dra-s1', statistics_mode: 'S1', release_caveat: null, on_hold: false },
          ],
        },
        error: null,
      },
      // A stale separate release read that disagrees must not be used.
      fetch_release_controlled_dras: { data: [], error: null },
    });
    const response = await POST(makeRequest({
      export_type: 'measurements',
      selected_sample_ids: [LOCATED_ID],
    }));
    const { header, lines } = parseCsv(await response.text());
    expect(header.slice(-4)).toEqual([
      'statistics_eligibility',
      'statistics_exclusion_reason',
      'release_caveat',
      'coordinate_state',
    ]);
    const reason = 'Excluded from statistics: release statistics mode S3 (not authorized for statistics).';
    expect(lines[1].endsWith(',eligible,,,located')).toBe(true);
    expect(lines[2]).toContain(`,excluded,${reason},Synthetic caveat,located`);
    expect(lines[3].endsWith(',eligible,,,located')).toBe(true);
  });

  it('measurements export: combined RPC missing while release control exists -> unknown (half-applied)', async () => {
    setup({
      fetch_measurements_for_samples: {
        data: [measurementRow({ source_dra_id: 'dra-s3', source_dra_title: 'Controlled DRA', value: 9 })],
        error: null,
      },
      fetch_release_controlled_dras: {
        data: [{ dra_id: 'dra-s3', statistics_mode: 'S3', release_caveat: 'Synthetic caveat', on_hold: true }],
        error: null,
      },
    });
    const response = await POST(makeRequest({ export_type: 'measurements', selected_sample_ids: [LOCATED_ID] }));
    const { lines } = parseCsv(await response.text());
    expect(lines[1].endsWith(',unknown,,,located')).toBe(true);
  });

  it('measurements export: malformed combined release list -> unknown, never eligible', async () => {
    vi.spyOn(console, 'debug').mockImplementation(() => {});
    setup({
      fetch_measurements_with_release_state: {
        data: { rows: [measurementRow({ source_dra_id: 'dra-s3', value: 9 })], release_controlled_dras: [{ dra_id: 'x', statistics_mode: 'S9' }] },
        error: null,
      },
    });
    const response = await POST(makeRequest({ export_type: 'measurements', selected_sample_ids: [LOCATED_ID] }));
    const { lines } = parseCsv(await response.text());
    expect(lines[1].endsWith(',unknown,,,located')).toBe(true);
  });

  it('measurements export: a combined RPC error other than missing -> 500, no legacy fallback', async () => {
    const rpc = setup({
      fetch_measurements_with_release_state: { data: null, error: { code: '57014', message: 'canceling statement' } },
      fetch_measurements_for_samples: { data: [measurementRow({})], error: null },
    });
    const response = await POST(makeRequest({ export_type: 'measurements', selected_sample_ids: [LOCATED_ID] }));
    expect(response.status).toBe(500);
    expect(rpc.mock.calls.map((c) => c[0])).not.toContain('fetch_measurements_for_samples');
  });

  it('measurements export: unreadable combined payload -> 500, never an empty 200 CSV', async () => {
    setup({ fetch_measurements_with_release_state: { data: [measurementRow({})], error: null } });
    const response = await POST(makeRequest({ export_type: 'measurements', selected_sample_ids: [LOCATED_ID] }));
    expect(response.status).toBe(500);
  });

  it('measurements export: all S8 RPCs missing but the samples snapshot shows S8 -> unknown (stale cache)', async () => {
    setup({
      fetch_measurements_for_samples: { data: [measurementRow({ source_dra_id: 'dra-s3' })], error: null },
      fetch_samples_with_hidden_summary: {
        data: { visible_samples: [], data_snapshot_version: '2026-12-09 00:00:00+00|rc:0123456789abcdef0123456789abcdef' },
        error: null,
      },
    });
    const response = await POST(makeRequest({ export_type: 'measurements', selected_sample_ids: [LOCATED_ID] }));
    const { lines } = parseCsv(await response.text());
    expect(lines[1].endsWith(',unknown,,,located')).toBe(true);
  });

  it('measurements export: all S8 RPCs missing and the samples probe fails -> unknown (fail closed)', async () => {
    setup({ fetch_measurements_for_samples: { data: [measurementRow({ source_dra_id: 'dra-s3' })], error: null } });
    const response = await POST(makeRequest({ export_type: 'measurements', selected_sample_ids: [LOCATED_ID] }));
    const { lines } = parseCsv(await response.text());
    expect(lines[1].endsWith(',unknown,,,located')).toBe(true);
  });

  it('measurements export degrades to eligible/blank when fetch_release_controlled_dras is missing', async () => {
    const rpc = setup({
      fetch_measurements_for_samples: {
        data: [measurementRow({ source_dra_id: 'dra-s3' })],
        error: null,
      },
      // Pre-S8 samples RPC: snapshot without the S8 marker proves the migration is absent.
      fetch_samples_with_hidden_summary: {
        data: { visible_samples: [], data_snapshot_version: '2026-12-09 00:00:00+00' },
        error: null,
      },
    });
    const response = await POST(makeRequest({
      export_type: 'measurements',
      selected_sample_ids: [LOCATED_ID],
    }));
    expect(response.status).toBe(200);
    const { header, lines } = parseCsv(await response.text());
    expect(header.slice(-4)).toEqual([
      'statistics_eligibility',
      'statistics_exclusion_reason',
      'release_caveat',
      'coordinate_state',
    ]);
    expect(lines[1].endsWith(',eligible,,,located')).toBe(true);
    // The pre-S8 proof is a zero-area probe: it never asks the samples RPC for a real viewport.
    const probeCalls = rpc.mock.calls.filter((c) => c[0] === 'fetch_samples_with_hidden_summary');
    expect(probeCalls).toHaveLength(1);
    expect((probeCalls[0] as unknown[])[1]).toEqual({
      p_bbox: { min_lng: 0, min_lat: 0, max_lng: 0, max_lat: 0 },
    });
  });

  it('measurements export: release RPC missing but unlocated RPC present -> unknown (fail closed)', async () => {
    setup({
      fetch_measurements_for_samples: {
        data: [measurementRow({ source_dra_id: 'dra-s3' })],
        error: null,
      },
      fetch_unlocated_samples: UNLOCATED_PAYLOAD,
    });
    const response = await POST(makeRequest({
      export_type: 'measurements',
      selected_sample_ids: [LOCATED_ID],
    }));
    expect(response.status).toBe(200);
    const { lines } = parseCsv(await response.text());
    expect(lines[1].endsWith(',unknown,,,located')).toBe(true);
  });

  it('measurements export: release RPC ERROR writes unknown, never eligible (F2)', async () => {
    vi.spyOn(console, 'debug').mockImplementation(() => {});
    setup({
      fetch_measurements_for_samples: {
        data: [measurementRow({ source_dra_id: 'dra-s3' })],
        error: null,
      },
      fetch_release_controlled_dras: ERRORED,
    });
    const response = await POST(makeRequest({
      export_type: 'measurements',
      selected_sample_ids: [LOCATED_ID],
    }));
    expect(response.status).toBe(200);
    const { lines } = parseCsv(await response.text());
    expect(lines[1].endsWith(',unknown,,,located')).toBe(true);
    expect(lines[1]).not.toContain(',eligible,');
  });

  it('measurements export: coordinate_state is unlocated for a null tier (F4)', async () => {
    setup({
      fetch_measurements_for_samples: {
        data: [measurementRow({}), measurementRow({ sample_id: UNLOCATED_ID, coordinate_quality_tier: null })],
        error: null,
      },
    });
    const response = await POST(makeRequest({
      export_type: 'measurements',
      selected_sample_ids: [LOCATED_ID, UNLOCATED_ID],
    }));
    const { lines } = parseCsv(await response.text());
    expect(lines[1].endsWith(',located')).toBe(true);
    expect(lines[2].endsWith(',unlocated')).toBe(true);
  });

  it('selection export: unlocated RPC ERROR keeps located rows and adds nothing (F2)', async () => {
    vi.spyOn(console, 'debug').mockImplementation(() => {});
    setup({
      fetch_samples_with_hidden_summary: LOCATED_PAYLOAD,
      fetch_unlocated_samples: ERRORED,
    });
    const response = await POST(makeRequest({
      export_type: 'selection',
      selected_sample_ids: [LOCATED_ID, UNLOCATED_ID],
    }));
    expect(response.status).toBe(200);
    const { lines } = parseCsv(await response.text());
    expect(lines).toHaveLength(2);
    expect(lines[1].endsWith(',located')).toBe(true);
  });
});
