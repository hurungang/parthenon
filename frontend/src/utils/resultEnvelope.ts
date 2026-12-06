import type { DeclaredResultType } from '../types'

/**
 * Unified result-envelope display helpers (``agent-result/1``).
 *
 * The completion payload IS the envelope — it must never be dumped as raw
 * JSON in the Result tab. These helpers unwrap the business result while
 * keeping the declared-contract facts (type, data type, validation verdict).
 */

export function isEnvelopePayload(value: unknown): value is Record<string, unknown> {
  return (
    !!value &&
    typeof value === 'object' &&
    typeof (value as Record<string, unknown>)['envelope_version'] === 'string'
  )
}

/**
 * Sandboxed scripts return ``{'result': <value>}``; older envelopes stored
 * that wrapper as the result. Unwrap the documented single-key shape.
 */
export function unwrapScriptResult(value: unknown): unknown {
  if (
    value &&
    typeof value === 'object' &&
    !Array.isArray(value) &&
    Object.keys(value as Record<string, unknown>).length === 1 &&
    'result' in (value as Record<string, unknown>)
  ) {
    return (value as Record<string, unknown>)['result']
  }
  return value
}

/** Human-readable text for a text/command result (``{value}`` or plain). */
export function envelopeTextResult(result: unknown): string {
  if (typeof result === 'string') return result
  if (result && typeof result === 'object') {
    const record = result as Record<string, unknown>
    if (typeof record['value'] === 'string') return record['value']
    if (typeof record['result'] === 'string') return record['result']
  }
  return JSON.stringify(result ?? '')
}

export interface EnvelopeDisplay {
  /** Text/command result → render as text; otherwise the typed field map. */
  isText: boolean
  outputData: Record<string, unknown> | null
  declaredResultType: DeclaredResultType
  dataTypeId: string | null
  dataTypeName: string | null
  validationStatus: string | null
  rawOutput: string | null
}

/**
 * Translate an envelope-shaped ``output_data`` into render-ready facts.
 * Returns ``null`` for legacy (non-envelope) payloads, which keep their
 * existing rendering path.
 */
export function resolveEnvelopeDisplay(
  outputData: unknown,
  opts?: {
    isOptimization?: boolean
    declaredResultType?: string | null
    validationStatus?: string | null
  },
): EnvelopeDisplay | null {
  if (!isEnvelopePayload(outputData)) return null

  const contract = (outputData['contract'] as Record<string, unknown> | undefined) ?? null
  const result = unwrapScriptResult(outputData['result'])
  const resultType = outputData['result_type'] as string | undefined
  const isText =
    opts?.isOptimization === true || (resultType ?? opts?.declaredResultType ?? '') !== 'typed'

  return {
    isText,
    outputData: isText
      ? { result: envelopeTextResult(result) }
      : result && typeof result === 'object'
        ? (result as Record<string, unknown>)
        : { result },
    declaredResultType: isText ? 'text' : 'typed',
    dataTypeId: (contract?.['data_type_id'] as string | undefined) ?? null,
    dataTypeName: (contract?.['data_type_name'] as string | undefined) ?? null,
    validationStatus:
      opts?.validationStatus ??
      (outputData['validation_status'] as string | undefined) ??
      null,
    rawOutput: (contract?.['raw_payload'] as string | undefined) ?? null,
  }
}
