import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

import { privateFixtureModeForLeg } from '../matrix-paper-e2e-fixture-mode.mjs';
import { assertMatrixPaperE2EPlan, buildMatrixPaperE2EPlan } from '../matrix-paper-e2e-plan.mjs';

const WRAPPER_SOURCE = readFileSync(
  path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'matrix-paper-e2e.mjs'),
  'utf8',
);

function withAppendixL(plan, overrides) {
  return plan.map((leg, index) => (index === 2 ? { ...leg, overrides: { ...leg.overrides, ...overrides } } : leg));
}

describe('Matrix Paper E2E wrapper plan', () => {
  it('runs the full local plan with the Appendix L leg in skip mode and no private asset directory', () => {
    const plan = buildMatrixPaperE2EPlan({ cwd: 'C:/workspace', githubActions: false });
    assertMatrixPaperE2EPlan(plan);
    expect(plan.map((leg) => leg.id)).toEqual(['flags-off', 'authenticated-v16', 'appendix-l-inclusion']);
    expect(plan[2].overrides.MATRIX_PAPER_PRIVATE_FIXTURE).toBe('skip');
    expect(plan[2].overrides.MATRIX_PAPER_PRIVATE_FIXTURE).not.toBe('required');
    expect(plan[2].overrides.MATRIX_OPTIONS_PAPER_PRIVATE_ASSET_DIR).toBe('');
    expect(JSON.stringify(plan)).not.toContain('candidate');
    expect(plan[2].args).toContain('e2e/matrix-options-paper.spec.ts');
    expect(plan[2].args).toContain('--project=chromium-auth');
    expect(plan[2].args).toContain('v0.9.91 Appendix L inclusion');
    expect(plan[2].overrides.E2E_AUTH_ENABLED).toBe('true');
  });

  it('keeps the other legs unchanged', () => {
    const plan = buildMatrixPaperE2EPlan({ cwd: 'C:/workspace', githubActions: false });
    expect(plan[0]).toEqual({
      id: 'flags-off',
      label: 'flags-off regression',
      args: [],
      overrides: {
        MATRIX_OPTIONS_PAPER_WORKSPACE: 'false',
        MATRIX_OPTIONS_PAPER_REVIEW_NAVIGATION: 'false',
        MATRIX_PAPER_PRIVATE_FIXTURE: 'skip',
      },
    });
    expect(plan[1]).toEqual({
      id: 'authenticated-v16',
      label: 'real V16 authenticated acceptance',
      args: ['e2e/matrix-options-paper.spec.ts', '--project=chromium-auth', '--grep', 'authenticated real release'],
      overrides: {
        MATRIX_OPTIONS_PAPER_WORKSPACE: 'true',
        MATRIX_OPTIONS_PAPER_REVIEW_NAVIGATION: 'true',
        MATRIX_PAPER_PRIVATE_FIXTURE: 'skip',
        E2E_AUTH_ENABLED: 'true',
      },
    });
  });

  it('builds the same private-byte-free plan on GitHub Actions', () => {
    const local = buildMatrixPaperE2EPlan({ cwd: 'C:/workspace', githubActions: false });
    const ci = buildMatrixPaperE2EPlan({ cwd: 'C:/workspace', githubActions: true });
    assertMatrixPaperE2EPlan(ci);
    expect(ci).toEqual(local);
    expect(ci[2].overrides.MATRIX_PAPER_PRIVATE_FIXTURE).toBe('skip');
    expect(ci[2].overrides.MATRIX_OPTIONS_PAPER_PRIVATE_ASSET_DIR).toBe('');
  });

  it('keeps the explicit --appendix-l-inclusion-only command in required mode with its asset directory', () => {
    expect(privateFixtureModeForLeg('appendix-l-inclusion-only')).toBe('required');
    const focused = WRAPPER_SOURCE.slice(
      WRAPPER_SOURCE.indexOf("if (process.argv.includes('--appendix-l-inclusion-only'))"),
      WRAPPER_SOURCE.indexOf('const plan = buildMatrixPaperE2EPlan('),
    );
    expect(focused).toContain("if (process.argv.includes('--appendix-l-inclusion-only'))");
    expect(focused).toContain("MATRIX_PAPER_PRIVATE_FIXTURE: privateFixtureModeForLeg('appendix-l-inclusion-only')");
    expect(focused).toContain("MATRIX_OPTIONS_PAPER_PRIVATE_ASSET_DIR: path.resolve(process.cwd(), 'candidate', 'paper')");
    expect(focused).toContain('process.exit(0)');
  });

  it('fails when the Appendix L leg is removed', () => {
    const plan = buildMatrixPaperE2EPlan({ cwd: 'C:/workspace', githubActions: false });
    expect(() => assertMatrixPaperE2EPlan(plan.slice(0, 2))).toThrow('must run flags-off, authenticated V16, and Appendix L inclusion legs');
  });

  it('fails closed on invalid Appendix L combinations', () => {
    const plan = buildMatrixPaperE2EPlan({ cwd: 'C:/workspace', githubActions: false });
    expect(() => assertMatrixPaperE2EPlan(withAppendixL(plan, { MATRIX_PAPER_PRIVATE_FIXTURE: 'auto' })))
      .toThrow('must declare required or skip fixture mode');
    expect(() => assertMatrixPaperE2EPlan(withAppendixL(plan, { MATRIX_PAPER_PRIVATE_FIXTURE: undefined })))
      .toThrow('must declare required or skip fixture mode');
    expect(() => assertMatrixPaperE2EPlan(withAppendixL(plan, { MATRIX_PAPER_PRIVATE_FIXTURE: 'required', MATRIX_OPTIONS_PAPER_PRIVATE_ASSET_DIR: '' })))
      .toThrow('must bind its private fixture directory');
    expect(() => assertMatrixPaperE2EPlan(withAppendixL(plan, { MATRIX_OPTIONS_PAPER_PRIVATE_ASSET_DIR: 'C:/workspace/candidate/paper' })))
      .toThrow('must not bind a private fixture directory');
    expect(() => assertMatrixPaperE2EPlan(withAppendixL(plan, { MATRIX_PAPER_PRIVATE_FIXTURE: 'required', MATRIX_OPTIONS_PAPER_PRIVATE_ASSET_DIR: 'C:/workspace/candidate/paper' })))
      .toThrow('must run the Appendix L leg in skip mode');
  });
});
