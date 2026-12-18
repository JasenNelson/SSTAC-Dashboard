// N1 coverage CSV export: columns, paging, refusal when the totals change between pages, formula
// guard, audit, cap. Synthetic fixtures only. Plain ASCII only.

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';
import {
  OCC_PREFIX, TABLE_A, counts, lessThanPosition, naPosition, wirePayload, wirePosition,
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
const ID_B = '22222222-2222-4222-8222-222222222222';

const HEADER = [
  'sample_id', 'sample_station_id', 'event_date', 'date_precision', 'status', 'source_table_id',
  'source_analyte_id', 'printed_analyte', 'substance_key', 'printed_text',
  'printed_less_than_threshold_dl_meaning_not_established', 'printed_unit', 'stored_measurement_value',
  'stored_measurement_unit', 'stored_measurement_qualifier', 'stored_measurement_censored', 'source_dra_id',
  'source_dra_title', 'release_caveat', 'coordinate_state', 'source_occurrence_id', 'source_table_label',
  'source_page', 'source_row_index', 'source_physical_column_index', 'original_line_sha256',
];

function makeRequest(body: unknown) {
  return new NextRequest('http://localhost/api/matrix-map/export', {
    method: 'POST',
    headers: { 'content-type': 'application/json', origin: 'http://localhost:3000' },
    body: JSON.stringify(body),
  });
}

function setup(coverage: (args: Record<string, unknown>, call: number) => unknown, role: string | null = 'matrix_admin') {
  let call = 0;
  const rpcArgs: Array<Record<string, unknown>> = [];
  const rpc = vi.fn(async (name: string, args: Record<string, unknown>) => {
    if (name !== 'fetch_coverage_with_release_state_v2') return { data: null, error: { code: 'PGRST202', message: 'missing' } };
    rpcArgs.push(args);
    return coverage(args, call++);
  });
  const chain = () => {
    const api: Record<string, unknown> = {};
    for (const m of ['select', 'eq', 'in', 'limit']) api[m] = vi.fn(() => api);
    api.maybeSingle = vi.fn(async () => ({ data: role ? { role } : null, error: null }));
    return api;
  };
  const authClient = {
    auth: { getUser: vi.fn(async () => ({ data: { user: { id: '99999999-9999-4999-8999-999999999999' } }, error: null })) },
    from: vi.fn(() => chain()),
    schema: vi.fn(() => ({ rpc })),
  };
  const inserts: Array<{ table: string; row: Record<string, unknown> }> = [];
  const serviceClient = {
    schema: vi.fn(() => ({
      from: vi.fn((table: string) => ({
        insert: vi.fn(async (row: Record<string, unknown>) => { inserts.push({ table, row }); return { error: null }; }),
      })),
    })),
  };
  mocks.createServerClient.mockReturnValue(authClient);
  mocks.createClient.mockReturnValue(serviceClient);
  return { rpc, rpcArgs, inserts };
}

function parseCsv(text: string): string[][] {
  // minimal RFC4180 parser (quoted cells, doubled quotes)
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
  return rows;
}

function manyPositions(n: number, start = 0) {
  return Array.from({ length: n }, (_, i) =>
    wirePosition({ source_occurrence_id: `${OCC_PREFIX}P-${start + i}`, sample_id: ID_A }));
}

function page(total: number, positions: unknown[], over: Record<string, unknown> = {}) {
  return {
    data: wirePayload({
      positions,
      filtered_total: total,
      counts_by_kind: { filtered: counts(total, 0, 0), unfiltered: counts(total, 0, 0) },
      ...over,
    }),
    error: null,
  };
}

describe('POST /api/matrix-map/export (coverage)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.checkCsrf.mockReturnValue({ ok: true });
    process.env.NEXT_PUBLIC_SUPABASE_URL = 'https://example.supabase.co';
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = 'anon-key';
    process.env.SUPABASE_SERVICE_ROLE_KEY = 'service-key';
  });

  it('exports the contract columns and the three statuses; NA and printed less-than never get stored numbers', async () => {
    const { inserts } = setup(() => page(3, [wirePosition(), naPosition(), lessThanPosition()], {
      counts_by_kind: { filtered: counts(1, 1, 1), unfiltered: counts(1, 1, 1) },
    }));
    const res = await POST(makeRequest({ export_type: 'coverage', selected_sample_ids: [ID_A] }));
    expect(res.status).toBe(200);
    expect(res.headers.get('content-disposition')).toMatch(/matrix-map-coverage-\d{4}-\d{2}-\d{2}\.csv/);
    const rows = parseCsv(await res.text());
    expect(rows[0]).toEqual(HEADER);
    const [measured, na, lt] = rows.slice(1).map((r) => Object.fromEntries(HEADER.map((h, i) => [h, r[i]])));
    expect(measured.status).toBe('Measured');
    expect(measured.stored_measurement_value).toBe('0.14');
    expect(measured.release_caveat).toBe('Synthetic caveat');
    expect(measured.source_table_id).toBe(TABLE_A);
    expect(measured.source_page).toBe('7');
    expect(na.status).toBe('Not analyzed (source NA)');
    expect(na.printed_text).toBe('NA');
    expect(na.stored_measurement_value).toBe('');
    expect(na.printed_less_than_threshold_dl_meaning_not_established).toBe('');
    expect(lt.status).toBe('Printed less-than (detection-limit meaning not established)');
    expect(lt.printed_less_than_threshold_dl_meaning_not_established).toBe('0.050');
    expect(lt.stored_measurement_value).toBe('');
    expect(rows[0].some((h) => ['value', 'unit', 'detection_limit', 'qualifier', 'censored'].includes(h))).toBe(false);
    expect(inserts.map((i) => i.table)).toEqual(['export_audit', 'service_role_audit']);
  });

  it('formula guard: a printed value starting with "-" is prefixed, in every column', async () => {
    setup(() => page(2, [
      naPosition({ printed_text: '-' }),
      wirePosition({ source_occurrence_id: `${OCC_PREFIX}F`, printed_analyte: '=SUM(A1)', source_dra_title: '@dra', printed_text: '+1', stored_measurement_unit: '\tmg' }),
    ], { counts_by_kind: { filtered: counts(1, 1, 0), unfiltered: counts(1, 1, 0) } }));
    const res = await POST(makeRequest({ export_type: 'coverage', selected_sample_ids: [ID_A] }));
    const rows = parseCsv(await res.text());
    const at = (r: string[], h: string) => r[HEADER.indexOf(h)];
    expect(at(rows[1], 'printed_text')).toBe("'-");
    expect(at(rows[2], 'printed_analyte')).toBe("'=SUM(A1)");
    expect(at(rows[2], 'source_dra_title')).toBe("'@dra");
    expect(at(rows[2], 'printed_text')).toBe("'+1");
    expect(at(rows[2], 'stored_measurement_unit')).toBe("'\tmg");
  });

  it('pages with p_limit 1000 until filtered_total rows, forwards the view filters and audits kinds/columns/row count', async () => {
    const { rpcArgs, inserts } = setup((args) => {
      const offset = args.p_offset as number;
      return page(2500, manyPositions(Math.min(1000, 2500 - offset), offset));
    });
    const res = await POST(makeRequest({
      export_type: 'coverage',
      selected_sample_ids: [ID_A, ID_B],
      coverage_filters: { kinds: ['MEASURED'], columns: [`${TABLE_A}|s8:col:3`] },
    }));
    expect(res.status).toBe(200);
    const rows = parseCsv(await res.text());
    expect(rows.length - 1).toBe(2500);
    expect(rpcArgs.map((a) => [a.p_limit, a.p_offset])).toEqual([[1000, 0], [1000, 1000], [1000, 2000]]);
    for (const args of rpcArgs) {
      expect(args).toMatchObject({ p_kinds: ['MEASURED'], p_columns: [`${TABLE_A}|s8:col:3`], p_sample_ids: [ID_A, ID_B] });
    }
    const exportAudit = inserts.find((i) => i.table === 'export_audit')!.row;
    expect(exportAudit.row_count).toBe(2500);
    expect(exportAudit.filter_summary).toMatchObject({
      export_type: 'coverage',
      selected_sample_count: 2,
      filters: { kinds: ['MEASURED'], columns: [`${TABLE_A}|s8:col:3`] },
      row_count: 2500,
    });
  });

  it.each([
    ['filtered_total', (a: number) => page(a === 0 ? 2500 : 2400, manyPositions(1000, a))],
    ['counts_by_kind', (a: number) => page(2500, manyPositions(1000, a), {
      counts_by_kind: { filtered: counts(2500, 0, 0), unfiltered: counts(a === 0 ? 2500 : 2501, 0, 0) },
    })],
    ['release caveat', (a: number) => page(2500, manyPositions(1000, a), {
      release_controlled_dras: [{ dra_id: 'dra-syn-1', statistics_mode: 'S3', release_caveat: a === 0 ? 'one' : 'two', on_hold: true }],
    })],
  ])('refuses (no partial file, no audit) when %s changes between pages', async (_name, make) => {
    const { inserts } = setup((args) => make(args.p_offset as number));
    const res = await POST(makeRequest({ export_type: 'coverage', selected_sample_ids: [ID_A] }));
    expect(res.status).toBe(409);
    expect((await res.json()).error).toBe('coverage_changed_during_export');
    expect(inserts).toHaveLength(0);
  });

  it('refuses when the pages do not add up to filtered_total', async () => {
    const { inserts } = setup((args) => page(1500, (args.p_offset as number) === 0 ? manyPositions(1000) : []));
    const res = await POST(makeRequest({ export_type: 'coverage', selected_sample_ids: [ID_A] }));
    expect(res.status).toBe(409);
    expect(inserts).toHaveLength(0);
  });

  it('1000-id cap as for every selection export', async () => {
    setup(() => page(0, []));
    const ids = Array.from({ length: 1001 }, (_, i) => `${String(i).padStart(8, '0')}-1111-4111-8111-111111111111`);
    const res = await POST(makeRequest({ export_type: 'coverage', selected_sample_ids: ids }));
    expect(res.status).toBe(400);
    expect((await res.json()).detail).toContain('exceeds 1000');
  });

  it('admin only', async () => {
    setup(() => page(0, []), null);
    const res = await POST(makeRequest({ export_type: 'coverage', selected_sample_ids: [ID_A] }));
    expect(res.status).toBe(403);
  });

  it('rejects unknown kinds and malformed columns', async () => {
    setup(() => page(0, []));
    const bad = await POST(makeRequest({ export_type: 'coverage', selected_sample_ids: [ID_A], coverage_filters: { kinds: ['BELOW_DL'] } }));
    expect(bad.status).toBe(400);
    const bad2 = await POST(makeRequest({ export_type: 'coverage', selected_sample_ids: [ID_A], coverage_filters: { columns: ['nopipe'] } }));
    expect(bad2.status).toBe(400);
  });

  it('malformed coverage_filters (string, array, null, number) -> 400: no RPC, no export, no audit', async () => {
    for (const bad of ['all', [], null, 7]) {
      const s = setup(() => page(0, []));
      const res = await POST(makeRequest({ export_type: 'coverage', selected_sample_ids: [ID_A], coverage_filters: bad }));
      expect(res.status, JSON.stringify(bad)).toBe(400);
      expect(s.rpc).not.toHaveBeenCalled();
      expect(s.inserts).toHaveLength(0);
    }
    // control: absent coverage_filters is still "no filters"
    setup(() => page(1, [wirePosition()]));
    expect((await POST(makeRequest({ export_type: 'coverage', selected_sample_ids: [ID_A] }))).status).toBe(200);
  });

  it('refuses (409, no file, no audit) when a source_occurrence_id repeats across pages', async () => {
    const s = setup((_args, call) => (
      call === 0 ? page(1001, manyPositions(1000)) : page(1001, manyPositions(1, 0))
    ));
    const res = await POST(makeRequest({ export_type: 'coverage', selected_sample_ids: [ID_A] }));
    expect(res.status).toBe(409);
    expect((await res.json()).error).toBe('coverage_duplicate_rows');
    expect(res.headers.get('content-disposition')).toBeNull();
    expect(s.inserts).toHaveLength(0);
  });

  it('control: distinct ids across pages export normally', async () => {
    setup((_args, call) => (call === 0 ? page(1001, manyPositions(1000)) : page(1001, manyPositions(1, 1000))));
    const res = await POST(makeRequest({ export_type: 'coverage', selected_sample_ids: [ID_A] }));
    expect(res.status).toBe(200);
  });

  it('function missing -> 404; other RPC error -> 500; unreadable payload -> 500; none writes an audit row', async () => {
    let s = setup(() => ({ data: null, error: { code: 'PGRST202', message: 'x' } }));
    expect((await POST(makeRequest({ export_type: 'coverage', selected_sample_ids: [ID_A] }))).status).toBe(404);
    expect(s.inserts).toHaveLength(0);
    s = setup(() => ({ data: null, error: { code: '22023', message: 'x' } }));
    expect((await POST(makeRequest({ export_type: 'coverage', selected_sample_ids: [ID_A] }))).status).toBe(500);
    s = setup(() => ({ data: { positions: [{ position_kind: 'MEASURED', value: 1 }] }, error: null }));
    expect((await POST(makeRequest({ export_type: 'coverage', selected_sample_ids: [ID_A] }))).status).toBe(500);
    expect(s.inserts).toHaveLength(0);
  });
});
