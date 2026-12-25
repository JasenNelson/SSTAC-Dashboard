// Result display for one measurement row (Measurement Workbench table and record details).
//
// Display only: filters, statistics and the stored fields are unchanged. The received value is
// shown once for an ordinary measured result. A left-censored result is written "<limit" ONLY when
// every field agrees: censored === true, the trimmed qualifier is exactly "<", and a valid, finite,
// positive detection_limit is supplied. Anything else that is incomplete or inconsistent is named
// explicitly ("Limit unavailable", "Status unknown", "Check result") and is never shown as a plain
// detected value. No operator meaning is added, no value is substituted (never zero, never half the
// limit), and digits are shown as received: a limit received as the string "0.050" reads "<0.050",
// one received as the number 0.05 reads "<0.05" (trailing zeros are never reconstructed).
//
// Plain ASCII only (code point <= 127).

export type ResultKind = 'measured' | 'less_than' | 'limit_unavailable' | 'status_unknown' | 'check';

export interface ResultDisplay {
  kind: ResultKind;
  /** Short text for the Result cell. */
  text: string;
  /** A meaningful non-censor qualifier shown next to a measured value (e.g. "J"), or null. */
  qualifierNote: string | null;
  /** Plain-language explanation for the record details. */
  explanation: string;
}

export interface ResultFields {
  value: number | string | null;
  detection_limit: number | string | null;
  qualifier: string | null;
  censored: boolean | null;
}

export const RESULT_LIMIT_UNAVAILABLE = 'Limit unavailable';
export const RESULT_STATUS_UNKNOWN = 'Status unknown';
export const RESULT_CHECK = 'Check result';

// Unsigned decimal, optional exponent. A leading sign, an operator or any other text is not a number here.
const NUMERIC_TEXT = /^(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;
// Any comparison operator character anywhere in a qualifier or value string.
const OPERATOR_CHARS = /[<>=\u2264\u2265]/;

/** The lexical text of a received number or numeric string, or null when it is not a plain number. */
export function numericText(value: number | string | null): string | null {
  if (typeof value === 'number') return Number.isFinite(value) ? String(value) : null;
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  if (trimmed === '') return null;
  if (trimmed.startsWith('-')) {
    const rest = trimmed.slice(1);
    return NUMERIC_TEXT.test(rest) ? trimmed : null;
  }
  return NUMERIC_TEXT.test(trimmed) ? trimmed : null;
}

/** A detection limit usable for display: finite, positive, nonblank and numeric. Returns its lexical text. */
export function validLimitText(limit: number | string | null): string | null {
  const text = numericText(limit);
  if (text === null || text.startsWith('-')) return null;
  const n = Number(text);
  return Number.isFinite(n) && n > 0 ? text : null;
}

function receivedText(value: number | string | null): string {
  if (value === null) return 'not provided';
  if (typeof value === 'string' && value.trim() === '') return 'blank';
  return String(value);
}

function check(explanation: string): ResultDisplay {
  return { kind: 'check', text: RESULT_CHECK, qualifierNote: null, explanation };
}

export function formatMeasurementResult(row: ResultFields): ResultDisplay {
  const qualifier = row.qualifier === null ? '' : row.qualifier.trim();

  if (row.censored === null) {
    return {
      kind: 'status_unknown',
      text: RESULT_STATUS_UNKNOWN,
      qualifierNote: null,
      explanation: 'The detect / non-detect status was not provided, so this result is not shown as a detection.',
    };
  }

  if (row.censored === true) {
    if (qualifier === '') {
      return check('The censoring flag is Yes, but no "<" qualifier was provided.');
    }
    if (qualifier !== '<') {
      return check(
        OPERATOR_CHARS.test(qualifier)
          ? `The censoring flag is Yes with the qualifier "${qualifier}", which is not a single "<" (unsupported or repeated operator).`
          : `The censoring flag is Yes with the qualifier "${qualifier}", whose meaning is not established here.`,
      );
    }
    const limit = validLimitText(row.detection_limit);
    if (limit === null) {
      return {
        kind: 'limit_unavailable',
        text: RESULT_LIMIT_UNAVAILABLE,
        qualifierNote: null,
        explanation:
          row.detection_limit === null
            ? 'The censoring flag is Yes with "<", but no detection limit was provided.'
            : `The censoring flag is Yes with "<", but the detection limit received (${receivedText(row.detection_limit)}) is not a valid positive number.`,
      };
    }
    if (row.value !== null) {
      const valueText = numericText(row.value);
      if (valueText === null || Number(valueText) !== Number(limit)) {
        return check(
          `The censoring flag is Yes with "<" and a limit of ${limit}, but the stored value (${receivedText(row.value)}) differs from that limit.`,
        );
      }
    }
    return {
      kind: 'less_than',
      text: `<${limit}`,
      qualifierNote: null,
      explanation: `Not detected: below the detection limit of ${limit}.`,
    };
  }

  // censored === false: a measured (detected) result.
  if (OPERATOR_CHARS.test(qualifier)) {
    return check(`The censoring flag is No, but the qualifier "${qualifier}" is a comparison operator.`);
  }
  if (row.value === null) {
    return check('The censoring flag is No, but no value was provided.');
  }
  const valueText = numericText(row.value);
  if (valueText === null) {
    return check(`The censoring flag is No, but the value received (${receivedText(row.value)}) is not a plain number.`);
  }
  return {
    kind: 'measured',
    text: valueText,
    qualifierNote: qualifier === '' ? null : qualifier,
    explanation:
      qualifier === ''
        ? 'Measured (detected) value, as received.'
        : `Value as received, with the qualifier "${qualifier}" (its meaning is not established here).`,
  };
}

/** Plain-language censoring status, for a SUPPORTED result only (see censoringField). */
export function censoringStatusText(censored: boolean | null): string {
  if (censored === null) return 'Not provided';
  return censored ? 'Censored (below the detection limit)' : 'Not censored (detected)';
}

/** The raw censoring flag exactly as recorded, in plain language, with no interpretation. */
export function censoringFlagText(censored: boolean | null): string {
  if (censored === null) return 'Not provided';
  return censored ? 'Yes' : 'No';
}

/**
 * The censoring field of the record details, consistent with the Result. Only a supported result (a
 * measured value, or an exact "<limit") gets the interpreted status; a flagged or uncertain result
 * ("Check result", "Limit unavailable", "Status unknown") shows the raw flag as received, so the
 * details never assert detected, not detected or below a limit from that flag alone.
 */
export function censoringField(display: ResultDisplay, censored: boolean | null): { label: string; value: string } {
  if (display.kind === 'measured' || display.kind === 'less_than') {
    return { label: 'Censoring status', value: censoringStatusText(censored) };
  }
  return { label: 'Censoring flag as received', value: censoringFlagText(censored) };
}
