/**
 * Pure helpers for rendering results from the unified Agent Result Envelope
 * (`unified-agent-io-contract`).
 *
 * Single origin of the DISPLAYED result type: the server-declared value wins;
 * `__output_type` markers are only fallbacks. The vocabulary is simplified to
 * `typed` / `text`: legacy stored `auto` / `markdown` / `json` all read as
 * `text` (the payload's appearance is NEVER re-inferred; text results render
 * as markdown).
 */

import type { TFunction } from 'i18next'
import type { AgentOutputType, DeclaredResultType } from '../types'

/** Normalised declared result types a surface may render. */
export type { DeclaredResultType }

const DECLARED_TYPES: DeclaredResultType[] = ['typed', 'text']

/**
 * Legacy stored values readable from cached rows (never the selectable
 * vocabulary): all of them display as `text`.
 */
const LEGACY_TYPES: readonly string[] = ['auto', 'markdown', 'json']

function asDeclared(value: unknown): DeclaredResultType | null {
  if (typeof value !== 'string') return null
  if ((DECLARED_TYPES as string[]).includes(value)) return value as DeclaredResultType
  // Legacy cached values (auto/markdown/json) read as text.
  if (LEGACY_TYPES.includes(value)) return 'text'
  return null
}

export interface ResolveDisplayedResultTypeArgs {
  /** Server-declared type on the session/result envelope (first-class fact). */
  declared?: string | null
  /** Legacy `__output_type` marker inside the stored payload. */
  marker?: string | null
  /** The agent type's stored output type (legacy rows only). */
  agentStoredType?: string | null
  /** Conversational turns are fixed text (rendered as markdown) — accepted
   * for call-site compatibility; no longer changes the resolved type. */
  isConversational?: boolean
}

/**
 * Resolves the result type a surface must render:
 * 1. server-declared envelope fact (`declared_result_type` / `result_type`);
 * 2. the payload `__output_type` marker (if it names a known type);
 * 3. the agent type's stored value adapted (legacy values → text);
 * 4. deterministic default `text`.
 */
export function resolveDisplayedResultType(args: ResolveDisplayedResultTypeArgs): DeclaredResultType {
  const declared = asDeclared(args.declared)
  if (declared) return declared
  const marker = asDeclared(args.marker)
  if (marker) return marker
  const stored = asDeclared(args.agentStoredType)
  if (stored) return stored
  return 'text'
}

/** Whether a declared type can appear as the fallback value for legacy `auto`. */
export function isLegacyAuto(outputType: AgentOutputType | string | null | undefined): boolean {
  return outputType === 'auto'
}

/** Scriptability verdict for a declared result type: typed is scriptable; text needs a semantic step. */
export function isScriptableResultType(resultType: DeclaredResultType): boolean {
  return resultType === 'typed'
}

export interface ResultTypeBadgeStyle {
  label: string
  bg: string
  color: string
  /** True when the value shown is a legacy adaptation of `auto`. */
  legacy: boolean
}

/** Badge (label + colours) for a displayed result type. */
export function resultTypeBadge(
  resultType: DeclaredResultType,
  t: TFunction,
  opts?: { legacyAuto?: boolean; dataTypeName?: string | null },
): ResultTypeBadgeStyle {
  const legacy = !!opts?.legacyAuto
  if (resultType === 'typed') {
    return {
      label: opts?.dataTypeName ?? t('agents.types.contract.resultTyped', { defaultValue: 'Typed' }),
      bg: '#DBEAFE',
      color: '#1D4ED8',
      legacy,
    }
  }
  return {
    label: t('executions.resultTab.typeText', {
      defaultValue: legacy ? 'Text (legacy)' : 'Text',
    }),
    bg: '#DCFCE7',
    color: '#15803D',
    legacy,
  }
}

/** Scriptability hint key for the boundary a result crosses. */
export function resultScriptabilityKey(resultType: DeclaredResultType): string {
  return isScriptableResultType(resultType)
    ? 'executions.resultTab.scriptableBoundary'
    : 'executions.resultTab.semanticStep'
}
