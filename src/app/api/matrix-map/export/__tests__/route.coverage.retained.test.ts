// Retained-cohort generalization in the coverage CSV export: the printed-token kind (status label, no threshold,
// no stored numbers), the kind filter and row-axis column keys. Two-sided. Synthetic fixtures only. Plain ASCII.

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';
import {
  TABLE_R, counts4, lessThanPosition, naPosition, uninterpretedPosition, wirePayloadV2, wirePosition,
} from '@/lib/matrix-map/__tests__/coverage-fixtures';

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

const ID_A = '11111111-1111-4111-8111-111111111111';
const STATUS_COL = 4;
const ANALYTE_ID_COL = 6;
const PRINTED_TEXT_COL = 9;
const THRESHOLD_COL = 10;
const UNIT_COL = 11;
const STORED_VALUE_COL = 12;

function makeRequest(body: unknown) {
  return new NextRequest('http://localhost/api/matrix-map/export', {
    method: 'POST',
    headers: { 'content-type': 'application/json', origin: 'http://localhost:3000' },
    body: JSON.stringify(body),
  });
}

function setup(coverage: (args: Record<string, unknown>) => unknown) {
  const rpcArgs: Array<Record<string, unknown>> = [];
  const rpc = vi.fn(async (name: string, args: Record<string, unknown>) => {
    if (name !== 'fetch_coverage_with_release_state_v2') return { data: null, error: { code: 'PGRST202', message: 'missing' } };
    rpcArgs.push(args);
    return coverage(args);
  });
  const chain = () => {
    const api: Record<string, unknown> = {};
    for (const m of ['select', 'eq', 'in', 'limit']) api[m] = vi.fn(() => api);
    api.maybeSingle = vi.fn(async () => ({ data: { role: 'matrix_admin' }, error: null }));
    return api;
  };
  mocks.createServerClient.mockReturnValue({
    auth: { getUser: vi.fn(async () => ({ data: { user: { id: '99999999-9999-4999-8999-999999999999' } }, error: null })) },
    from: vi.fn(() => chain()),
    schema: vi.fn(() => ({ rpc })),
  });
  mocks.createClient.mockReturnValue({
    schema: vi.fn(() => ({ from: vi.fn(() => ({ insert: vi.fn(async () => ({ error: null })) })) })),
  });
  return { rpc, rpcArgs };
}

function lines(text: string): string[][] {
  // minimal RFC4180 parser (quoted cells, doubled quotes), as in route.coverage.test.ts
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = '';
  let quoted = false;
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    if (quoted) {
      if (ch === '"' && text[i + 1] === '"') { cell += '"'; i += 1; } else if (ch === '"') quoted = false; else cell += ch;
    } else if (ch === '"') quoted = true;
    else if (ch === ',') { row.push(cell); cell = ''; }
    else if (ch === '\n') { row.push(cell); rows.push(row); row = []; cell = ''; }
    else cell += ch;
  }
  row.push(cell);
  rows.push(row);
  return rows.filter((r) => !(r.length === 1 && r[0] === ''));
}

describe('POST /api/matrix-map/export (coverage, retained generalization)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.checkCsrf.mockReturnValue({ ok: true });
    process.env.NEXT_PUBLIC_SUPABASE_URL = 'https://example.supabase.co';
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = 'anon-key';
    process.env.SUPABASE_SERVICE_ROLE_KEY = 'service-key';
  });

  it('exports a printed token with its own status, verbatim text, no threshold and no stored numbers', async () => {
    setup(() => ({ data: wirePayloadV2(), error: null }));
    const res = await POST(makeRequest({ export_type: 'coverage', selected_sample_ids: [ID_A] }));
    expect(res.status).toBe(200);
    const rows = lines(await res.text()).slice(1);
    expect(rows).toHaveLength(4);
    const pu = rows.find((r) => r[ANALYTE_ID_COL] === 'row:8');
    expect(pu?.[STATUS_COL]).toBe('Printed token, meaning not established');
    expect(pu?.[PRINTED_TEXT_COL]).toBe("'--");   // formula guard on a leading '-'
    expect(pu?.[THRESHOLD_COL]).toBe('');
    expect(pu?.[UNIT_COL]).toBe('');
    expect(pu?.[STORED_VALUE_COL]).toBe('');
    expect(rows.filter((r) => r[STATUS_COL] === 'Not analyzed (source NA)')).toHaveLength(1);   // only the NA row
  });

  it('accepts the new kind and a row-axis column key as filters and passes them to the RPC', async () => {
    const s = setup(() => ({
      data: wirePayloadV2({
        positions: [uninterpretedPosition()], filtered_total: 1,
        counts_by_kind: { filtered: counts4(0, 0, 0, 1), unfiltered: counts4(1, 1, 1, 1) },
      }),
      error: null,
    }));
    const res = await POST(makeRequest({
      export_type: 'coverage', selected_sample_ids: [ID_A],
      coverage_filters: { kinds: ['PRINTED_UNINTERPRETED'], columns: [`${TABLE_R}|row:8`] },
    }));
    expect(res.status).toBe(200);
    expect(s.rpcArgs[0]).toMatchObject({ p_kinds: ['PRINTED_UNINTERPRETED'], p_columns: [`${TABLE_R}|row:8`] });
  });

  it('still refuses an unknown kind (400, no RPC)', async () => {
    for (const kinds of [['PRINTED_TOKEN'], ['printed_uninterpreted']]) {
      const s = setup(() => ({ data: wirePayloadV2(), error: null }));
      const res = await POST(makeRequest({ export_type: 'coverage', selected_sample_ids: [ID_A], coverage_filters: { kinds } }));
      expect(res.status, JSON.stringify(kinds)).toBe(400);
      expect(s.rpc).not.toHaveBeenCalled();
    }
  });

  it('refuses (500, no file) a three-key (V1-shaped) page', async () => {
    setup(() => ({
      data: {
        ...wirePayloadV2(),
        positions: [wirePosition(), naPosition(), lessThanPosition(), uninterpretedPosition()],
        counts_by_kind: { filtered: { measured: 1, not_analyzed: 1, printed_less_than: 1 }, unfiltered: { measured: 1, not_analyzed: 1, printed_less_than: 1 } },
        counts_by_dra: [{ source_dra_id: 'dra-syn-1', measured: 1, not_analyzed: 1, printed_less_than: 1 }],
        column_facets: [],
      },
      error: null,
    }));
    const res = await POST(makeRequest({ export_type: 'coverage', selected_sample_ids: [ID_A] }));
    expect(res.status).toBe(500);
  });
});
