// Group 4a (2026-12-19): static contract for the draft migration that hides stations with no
// measurement and no source position from fetch_samples_with_hidden_summary.
// Reads the migration files (read-only). Checks:
//   * the new function body is the previous body VERBATIM plus only the intended additions;
//   * the empty-station predicate guards both visible queries and both member hidden queries;
//   * only admins can include empty stations; members never can;
//   * the old one-argument overload is dropped and grants/owner are restored;
//   * the parameter names match what the client sends.
// Plain ASCII only.

import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const DIR = path.resolve(process.cwd(), 'supabase', 'migrations');
const NEW = path.join(DIR, '20261219120000_matrix_map_hide_empty_samples.sql');
const OLD = path.join(DIR, '20261208120000_matrix_map_s8_release_control.sql');
const present = fs.existsSync(NEW) && fs.existsSync(OLD);

function functionBody(sql: string, header: RegExp): string {
  const m = header.exec(sql);
  if (!m) throw new Error('function header not found');
  const start = sql.indexOf('$function$', m.index) + '$function$'.length;
  const end = sql.indexOf('$function$', start);
  return sql.slice(start, end);
}

const HAS_DATA_LINES = [
  'EXISTS (SELECT 1 FROM matrix_map.sample_events he',
  'JOIN matrix_map.measurements hm ON hm.sample_event_id = he.id',
  'WHERE he.sample_id = s.id)',
  'OR EXISTS (SELECT 1 FROM matrix_map.sample_events he',
  'JOIN matrix_map.source_positions hp ON hp.sample_event_id = he.id',
  'WHERE he.sample_id = s.id)',
];

describe.skipIf(!present)('group 4a empty-station migration (static contract)', () => {
  const sql = present ? fs.readFileSync(NEW, 'utf8') : '';
  const oldSql = present ? fs.readFileSync(OLD, 'utf8') : '';
  const body = present
    ? functionBody(sql, /CREATE FUNCTION matrix_map\.fetch_samples_with_hidden_summary\(/)
    : '';
  const oldBody = present
    ? functionBody(oldSql, /CREATE OR REPLACE FUNCTION matrix_map\.fetch_samples_with_hidden_summary\(/)
    : '';

  it('is plain ASCII and a single transaction', () => {
    expect([...sql].every((c) => c.charCodeAt(0) <= 127)).toBe(true);
    expect(sql).toMatch(/^BEGIN;$/m);
    expect(sql.trimEnd().endsWith('COMMIT;')).toBe(true);
  });

  it('removing exactly the intended additions gives back the previous body verbatim', () => {
    const added = new Set<string>();
    const oldLines = oldBody.split('\n');
    // The single intended in-place change: bbox_applied gains a trailing comma for the new key.
    const changedNew = "    'bbox_applied',          v_has_bbox,";
    const changedOld = "    'bbox_applied',          v_has_bbox";
    expect(body.split('\n').filter((l) => l === changedNew)).toHaveLength(1);
    const newLines = body.split('\n').map((l) => (l === changedNew ? changedOld : l));
    // Longest-common-subsequence style walk: every old line must appear, in order.
    let j = 0;
    for (const line of newLines) {
      if (j < oldLines.length && line === oldLines[j]) {
        j += 1;
      } else {
        added.add(line.trim());
      }
    }
    expect(j, 'some previous line is missing or changed').toBe(oldLines.length);
    const allowed = new Set<string>([
      'v_include_empty       boolean := false;',
      '-- Group 4a: stations with neither a measurement nor a source position are omitted unless an',
      '-- admin/matrix_admin explicitly asks for them. Members can never include them.',
      'v_include_empty := v_is_admin AND COALESCE(p_include_empty, false);',
      '',
      'AND (v_include_empty',
      'OR (EXISTS (SELECT 1 FROM matrix_map.sample_events he',
      'AND (EXISTS (SELECT 1 FROM matrix_map.sample_events he',
      ...HAS_DATA_LINES.slice(1),
      'WHERE he.sample_id = s.id)))',
      'WHERE he.sample_id = s.id))',
      "'empty_samples_included', v_include_empty",
    ]);
    for (const line of added) {
      expect(allowed.has(line), `unexpected added line: ${line}`).toBe(true);
    }
    // The only previous line that changed is the bbox_applied line (it gained a trailing comma).
    expect(oldBody).toContain("'bbox_applied',          v_has_bbox\n");
  });

  it('guards both visible queries with the admin-only include switch', () => {
    const guarded = body.split('AND (v_include_empty').length - 1;
    expect(guarded).toBe(2);
    expect(body).toContain('v_include_empty := v_is_admin AND COALESCE(p_include_empty, false);');
  });

  it('member hidden count and hidden DRA list both require a measurement or a source position', () => {
    const memberBlock = body.slice(body.indexOf('ELSE'), body.indexOf('END IF;', body.indexOf('ELSE')));
    const occurrences = memberBlock.split('JOIN matrix_map.source_positions hp').length - 1;
    expect(occurrences).toBe(2);
    expect(memberBlock).not.toContain('v_include_empty');
  });

  it('drops the old overload and restores owner and grants on the new signature', () => {
    expect(sql).toContain('DROP FUNCTION matrix_map.fetch_samples_with_hidden_summary(jsonb);');
    expect(sql).toMatch(
      /CREATE FUNCTION matrix_map\.fetch_samples_with_hidden_summary\(\s*p_bbox\s+jsonb\s+DEFAULT NULL::jsonb,\s*p_include_empty boolean DEFAULT false\s*\)/,
    );
    const sig = 'matrix_map.fetch_samples_with_hidden_summary(jsonb, boolean)';
    expect(sql).toContain(`ALTER FUNCTION ${sig} OWNER TO matrix_map_owner;`);
    expect(sql).toContain(`REVOKE EXECUTE ON FUNCTION ${sig} FROM PUBLIC, anon;`);
    expect(sql).toContain(`GRANT  EXECUTE ON FUNCTION ${sig} TO authenticated;`);
    expect(sql).toContain('STABLE SECURITY DEFINER');
    expect(sql).toContain("SET search_path TO 'matrix_map', 'public', 'extensions', 'pg_temp'");
    expect(sql.indexOf('GRANT CREATE ON SCHEMA matrix_map TO matrix_map_owner;')).toBeLessThan(
      sql.indexOf('DROP FUNCTION'),
    );
    expect(sql.indexOf('REVOKE CREATE ON SCHEMA matrix_map FROM matrix_map_owner;')).toBeGreaterThan(
      sql.indexOf('ALTER FUNCTION'),
    );
  });

  // The S8 and retained loaders pin md5(pg_get_functiondef(...)) per reviewed signature (loader-compatibility PR).
  // pg_get_functiondef is deterministic for these attributes, so rebuilding it from the migration text reproduces the
  // live pin for the current definition and the replica-measured pin for this one: an edit to the body breaks it.
  it('reproduces the loader pins for the current and the new definition', () => {
    const def = (args: string, b: string) =>
      `CREATE OR REPLACE FUNCTION matrix_map.fetch_samples_with_hidden_summary(${args})\n` +
      ' RETURNS jsonb\n LANGUAGE plpgsql\n STABLE SECURITY DEFINER\n' +
      " SET search_path TO 'matrix_map', 'public', 'extensions', 'pg_temp'\n" +
      `AS $function$${b}$function$\n`;
    const md5 = (t: string) => createHash('md5').update(t, 'utf8').digest('hex');
    expect(md5(def('p_bbox jsonb DEFAULT NULL::jsonb', oldBody))).toBe('809ddce47f5934fefef5b469fea727ac');
    expect(
      md5(def('p_bbox jsonb DEFAULT NULL::jsonb, p_include_empty boolean DEFAULT false', body)),
    ).toBe('1265357a7beb9a9f14759eaeeca9a284');
  });

  it('writes no rows', () => {
    expect(sql).not.toMatch(/\b(INSERT INTO|UPDATE matrix_map\.|DELETE FROM|TRUNCATE)\b/i);
  });
});
