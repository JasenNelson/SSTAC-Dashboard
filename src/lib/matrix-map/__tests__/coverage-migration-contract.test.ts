// N1 coverage: static contract between the client and the migration that defines the RPC the client
// calls (since the retained-cohort generalization: the V2 RPC, migration 20261217120000).
// Reads the migration file (read-only) and checks the RPC parameter names the client sends and the
// 28 source-position keys the normaliser expects. PostgREST answers PGRST202 for BOTH a missing
// function and a renamed parameter, which the client treats as "absent" (feature hidden), so a
// silent drift would hide Coverage; this test makes the drift loud. Plain ASCII only.

import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { COVERAGE_RPC_NAME, POSITION_FIELDS, fetchCoverage } from '../coverage';

const MIGRATION = path.resolve(
  process.cwd(), 'supabase', 'migrations', '20261217120000_matrix_map_retained_cohort_generalization.sql',
);
const present = fs.existsSync(MIGRATION);
if (!present) {
  console.warn(`coverage migration contract test SKIPPED: ${MIGRATION} not found`);
}

describe.skipIf(!present)('coverage RPC wire contract vs the migration (static)', () => {
  const sql = present ? fs.readFileSync(MIGRATION, 'utf8') : '';

  it('the client calls the RPC the migration defines, with exactly its parameter names', async () => {
    const header = new RegExp(
      `CREATE (?:OR REPLACE )?FUNCTION matrix_map\\.${COVERAGE_RPC_NAME}\\(([^)]*)\\)`, 'i',
    ).exec(sql);
    expect(header, 'CREATE FUNCTION header not found').not.toBeNull();
    const params = header![1]
      .split(',')
      .map((p) => p.trim().split(/\s+/)[0])
      .filter(Boolean);
    expect(params).toEqual(['p_sample_ids', 'p_kinds', 'p_columns', 'p_limit', 'p_offset']);

    let sentName = '';
    let sentArgs: Record<string, unknown> = {};
    const client = {
      schema: () => ({
        rpc: async (name: string, args: Record<string, unknown>) => {
          sentName = name;
          sentArgs = args;
          return { data: null, error: { code: '22023', message: 'stop' } };
        },
      }),
    };
    await fetchCoverage(client as never, { sampleIds: ['s'], kinds: [], columns: [], limit: 1, offset: 0 });
    expect(sentName).toBe(COVERAGE_RPC_NAME);
    expect(Object.keys(sentArgs)).toEqual(params);
  });

  it('the 28 position keys the migration emits equal the normaliser field list (same names, same order)', () => {
    const start = sql.indexOf("'positions', (");
    const end = sql.indexOf("'filtered_total'", start);
    expect(start).toBeGreaterThan(-1);
    expect(end).toBeGreaterThan(start);
    const block = sql.slice(start, end);
    // Every top-level key of the per-position jsonb_build_object, whatever its value expression, so an extra
    // key (e.g. 'new_key', NULL) that the strict client normaliser would reject cannot pass unnoticed.
    const objOpen = block.indexOf('jsonb_build_object(');
    const objClose = block.indexOf(') ORDER BY', objOpen);
    expect(objOpen).toBeGreaterThan(-1);
    expect(objClose).toBeGreaterThan(objOpen);
    const inner = block.slice(objOpen + 'jsonb_build_object('.length, objClose);
    const keys = [...inner.matchAll(/'([^']*)'\s*,/g)].map((m) => m[1]);
    expect(keys).toHaveLength(28);
    expect(POSITION_FIELDS).toHaveLength(28);
    expect(keys).toEqual([...POSITION_FIELDS]);
  });
});
