// Group 4a (2026-12-19): the selection export always sends p_include_empty (an explicit selection
// must never lose stations without data), and falls back to the old RPC (which returns every
// station) when the migration is not applied yet. Synthetic fixtures only. Plain ASCII only.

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

describe('POST /api/matrix-map/export -- group 4a include-empty selection', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    process.env.NEXT_PUBLIC_SUPABASE_URL = 'https://example.supabase.co';
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = 'anon-key';
    process.env.SUPABASE_SERVICE_ROLE_KEY = 'service-key';
    mocks.cookies.mockResolvedValue({ get: vi.fn(), set: vi.fn() });
    mocks.checkCsrf.mockReturnValue({ ok: true });
  });

  function samplesCalls(rpc: ReturnType<typeof vi.fn>) {
    return rpc.mock.calls.filter((c) => c[0] === 'fetch_samples_with_hidden_summary').map((c) => c[1]);
  }

  it('selection export always asks for stations without data (explicit selection)', async () => {
    const rpc = setup({ fetch_samples_with_hidden_summary: LOCATED_PAYLOAD });
    const response = await POST(makeRequest({ export_type: 'selection', selected_sample_ids: [LOCATED_ID] }));
    expect(response.status).toBe(200);
    expect(samplesCalls(rpc)).toEqual([{ p_bbox: null, p_include_empty: true }]);
    expect((await response.text()).includes(LOCATED_ID)).toBe(true);
  });

  it('falls back to the old RPC once when p_include_empty is unknown (PGRST202)', async () => {
    const rpc = setup({});
    rpc.mockImplementation(async (name: string, args?: Record<string, unknown>) => {
      if (name !== 'fetch_samples_with_hidden_summary') return MISSING;
      return args && 'p_include_empty' in args ? MISSING : LOCATED_PAYLOAD;
    });
    const response = await POST(makeRequest({
      export_type: 'selection',
      selected_sample_ids: [LOCATED_ID],
    }));
    expect(response.status).toBe(200);
    expect(samplesCalls(rpc)).toEqual([{ p_bbox: null, p_include_empty: true }, { p_bbox: null }]);
    expect((await response.text()).includes(LOCATED_ID)).toBe(true);
  });

  it('does not retry a non-overload error', async () => {
    const rpc = setup({
      fetch_samples_with_hidden_summary: { data: null, error: { code: '42501', message: 'denied' } },
    });
    const response = await POST(makeRequest({
      export_type: 'selection',
      selected_sample_ids: [LOCATED_ID],
    }));
    expect(response.status).toBe(500);
    expect(samplesCalls(rpc)).toHaveLength(1);
  });
});
