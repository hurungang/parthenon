import { useMemo, useState } from 'react'
import { Alert, Box, Chip, CircularProgress, Collapse, Typography } from '@mui/material'
import { useTranslation } from 'react-i18next'
import type { AgentOutputType, AgentDataType } from '../../types'
import { useDataType } from '../../hooks/useDataTypes'
import { TypedOutputRenderer } from './TypedOutputRenderer'
import { ContentRenderer } from '../ContentRenderer'
import { MarkdownRenderer } from '../common/MarkdownRenderer'
import { MaximizableContent } from '../MaximizableContent'
import { escapeHtml } from '../../utils/markdown'
import {
  resolveDisplayedResultType,
  resultTypeBadge,
  resultScriptabilityKey,
  type DeclaredResultType,
} from '../../utils/resultContract'

// ── Props ─────────────────────────────────────────────────────────────────────

interface OutputTypeResultTabProps {
  /** The agent type's stored output type (legacy rows only — see 5.14). */
  outputType: AgentOutputType
  outputData: Record<string, unknown> | null
  outputSchema?: Record<string, unknown> | null
  /** Server-declared envelope fact (task 3.12) — always wins when present. */
  declaredResultType?: string | null
  /** Conversational turns are always markdown. */
  isConversational?: boolean
  /** When set, the typed output uses a data type schema for structured rendering */
  dataTypeId?: string | null
  /** Pre-resolved schema — if not provided, component will fetch by dataTypeId */
  dataTypeSchema?: AgentDataType | null
  /** Validation status for typed outputs (from AgentOutput.validation_status) */
  validationStatus?: 'valid' | 'validation_error' | 'not_applicable' | null
  /** Raw output text fallback for validation errors */
  rawOutput?: string | null
  /** Data type display name (for badge) */
  dataTypeName?: string | null
  /**
   * Hide the scriptability hint. Command runs (e.g. optimize-and-verify) are
   * NOT workflow boundaries — showing "Semantic step — not scriptable" on
   * their status report contradicts the agent's fully-scripted contract.
   */
  hideScriptability?: boolean
}

// ── Badge config ──────────────────────────────────────────────────────────────
// Badge styles live in utils/resultContract.ts (single origin, task 5.12).

// ── JSON tree renderer (recursive, deterministic IDs) ─────────────────────────

let jsonNodeCounter = 0

function renderJsonValue(value: unknown, depth: number, path: string): string {
  const indent = depth * 20

  if (value === null) {
    return `<span class="ojt-null">null</span>`
  }
  if (typeof value === 'boolean') {
    return `<span class="ojt-bool">${value}</span>`
  }
  if (typeof value === 'number') {
    return `<span class="ojt-num">${value}</span>`
  }
  if (typeof value === 'string') {
    return `<span class="ojt-str">"${escapeHtml(value)}"</span>`
  }
  if (Array.isArray(value)) {
    if (value.length === 0) return `<span class="ojt-bracket">[]</span>`
    const nodeId = `ojt_${path.replace(/[^a-zA-Z0-9]/g, '_')}_${jsonNodeCounter++}`
    let html = `<span class="ojt-toggle" onclick="document.getElementById('${nodeId}').classList.toggle('ojt-hidden');this.classList.toggle('ojt-collapsed')" style="cursor:pointer;user-select:none;display:inline-block;width:18px;color:#94A3B8;text-align:center;font-size:12px;flex-shrink:0">▼</span>`
    html += `<span class="ojt-bracket">[</span>`
    html += `<span class="ojt-block" id="${nodeId}">`
    value.forEach((item, i) => {
      html += `<div class="ojt-line" style="padding-left:${indent + 20}px">`
      html += renderJsonValue(item, depth + 1, `${path}[${i}]`)
      if (i < value.length - 1) html += `<span class="ojt-comma">,</span>`
      html += `</div>`
    })
    html += `</span>`
    html += `<span class="ojt-bracket">]</span>`
    return html
  }
  if (typeof value === 'object') {
    const obj = value as Record<string, unknown>
    const keys = Object.keys(obj)
    if (keys.length === 0) return `<span class="ojt-bracket">{}</span>`
    const nodeId = `ojt_${path.replace(/[^a-zA-Z0-9]/g, '_')}_${jsonNodeCounter++}`
    let html = `<span class="ojt-toggle" onclick="document.getElementById('${nodeId}').classList.toggle('ojt-hidden');this.classList.toggle('ojt-collapsed')" style="cursor:pointer;user-select:none;display:inline-block;width:18px;color:#94A3B8;text-align:center;font-size:12px;flex-shrink:0">▼</span>`
    html += `<span class="ojt-bracket">{</span>`
    html += `<span class="ojt-block" id="${nodeId}">`
    keys.forEach((key, i) => {
      html += `<div class="ojt-line" style="padding-left:${indent + 20}px">`
      html += `<span class="ojt-key">"${escapeHtml(key)}"</span><span>: </span>`
      html += renderJsonValue(obj[key], depth + 1, `${path}.${key}`)
      if (i < keys.length - 1) html += `<span class="ojt-comma">,</span>`
      html += `</div>`
    })
    html += `</span>`
    html += `<span class="ojt-bracket">}</span>`
    return html
  }
  return escapeHtml(String(value))
}

function syntaxHighlightJson(json: string): string {
  return json.replace(
    /("(\\u[a-zA-Z0-9]{4}|\\[^u]|[^"\\])*"(\s*:)?|\b(true|false|null)\b|-?\d+(?:\.\d*)?(?:[eE][+-]?\d+)?)/g,
    (match) => {
      let cls = 'ojt-hl-num'
      if (/^"/.test(match)) {
        if (/:$/.test(match)) {
          cls = 'ojt-hl-key'
        } else {
          cls = 'ojt-hl-str'
        }
      } else if (/true|false/.test(match)) {
        cls = 'ojt-hl-bool'
      } else if (/null/.test(match)) {
        cls = 'ojt-hl-num'
      }
      return `<span class="${cls}">${match}</span>`
    },
  )
}

// ── Content block extraction ──────────────────────────────────────────────────

/**
 * Extracts a plain text string from a result value that may be:
 *   - A plain string (returned as-is)
 *   - A Claude/LangChain content blocks array: [{type:'text', text:'...'}, ...]
 *     (text blocks are concatenated with double newlines)
 * Returns null if no usable text could be extracted.
 */
function extractResultText(value: unknown): string | null {
  if (typeof value === 'string' && value.length > 0) return value
  if (Array.isArray(value)) {
    const parts: string[] = []
    for (const block of value) {
      if (
        block !== null &&
        typeof block === 'object' &&
        (block as Record<string, unknown>)['type'] === 'text' &&
        typeof (block as Record<string, unknown>)['text'] === 'string'
      ) {
        parts.push((block as Record<string, unknown>)['text'] as string)
      }
    }
    return parts.length > 0 ? parts.join('\n\n') : null
  }
  return null
}

/**
 * The runtime stores a plain-text result that failed typed validation as a
 * Python-dict string (`{'value': '…'}`). Unwrap it so the Result tab shows the
 * actual message (e.g. an optimization summary) instead of the repr.
 */
function normalizeRawOutput(raw: string | null): string | null {
  if (!raw) return null
  const match = raw.trim().match(/^\{\s*['"]value['"]\s*:\s*([\s\S]*)\}$/)
  if (!match) return raw
  let inner = match[1].trim()
  if (
    inner.length >= 2 &&
    ((inner.startsWith("'") && inner.endsWith("'")) ||
      (inner.startsWith('"') && inner.endsWith('"')))
  ) {
    inner = inner.slice(1, -1)
    inner = inner
      .replace(/\\n/g, '\n')
      .replace(/\\t/g, '\t')
      .replace(/\\r/g, '\r')
      .replace(/\\'/g, "'")
      .replace(/\\"/g, '"')
      .replace(/\\\\/g, '\\')
    return inner
  }
  return raw
}

/** Markdown-ish text (headings, bullets, bold, inline code) → formatted. */
function looksLikeMarkdown(text: string): boolean {
  return /(^|\n)\s{0,3}(#{1,6}\s|[-*+]\s|\d+\.\s)|\*\*[^*]+\*\*|`[^`]+`/.test(text)
}

// ── Component ─────────────────────────────────────────────────────────────────

export function OutputTypeResultTab({
  outputType,
  outputData,
  outputSchema,
  declaredResultType,
  isConversational,
  dataTypeId,
  dataTypeSchema: externalSchema,
  validationStatus,
  rawOutput,
  dataTypeName,
  hideScriptability = false,
}: OutputTypeResultTabProps) {
  const { t } = useTranslation()
  const [schemaOpen, setSchemaOpen] = useState(false)

  // Fetch schema if dataTypeId provided but no external schema
  const { data: fetchedSchema, isLoading: schemaLoading } = useDataType(
    dataTypeId && !externalSchema ? dataTypeId : '',
  )
  const effectiveSchema = externalSchema ?? fetchedSchema ?? null

  // ── Displayed result type (task 5.12/5.14) ─────────────────────────────────
  // Server-declared envelope fact first; the payload `__output_type` marker
  // and the legacy `auto → text|markdown` adaptation are fallbacks only. The
  // payload's appearance is NEVER re-inferred.
  const effectiveType: DeclaredResultType = useMemo(
    () =>
      resolveDisplayedResultType({
        declared:
          declaredResultType ??
          (outputData?.['declared_result_type'] as string | null | undefined) ??
          null,
        marker: (outputData?.['__output_type'] as string | null | undefined) ?? null,
        agentStoredType: outputType,
        isConversational,
      }),
    [declaredResultType, outputData, outputType, isConversational],
  )
  const legacyAuto = !declaredResultType && outputType === 'auto'
  const badge = resultTypeBadge(effectiveType, t, { legacyAuto, dataTypeName })
  const scriptabilityKey = resultScriptabilityKey(effectiveType)

  // ── Plain-text extraction (text results — Claude content blocks or plain;
  //     legacy cached `markdown` payloads keep their historical keys) ──
  const textExtracted = useMemo(() => {
    if (effectiveType !== 'text' || !outputData) return null
    return (
      extractResultText(outputData['result']) ??
      extractResultText(outputData['content']) ??
      extractResultText(outputData['markdown']) ??
      null
    )
  }, [effectiveType, outputData])

  // ── Typed field values ──
  // For typed outputs with schema, extract field_values from outputData
  // or use outputData itself as the values map
  const fieldValues = useMemo<Record<string, unknown>>(() => {
    if (!outputData) return {}
    // Check if outputData has a nested field_values key (from AgentOutputResponse)
    if (typeof outputData['field_values'] === 'object' && outputData['field_values'] !== null) {
      return outputData['field_values'] as Record<string, unknown>
    }
    return outputData
  }, [outputData])

  // ── JSON tree for typed results without a schema ──
  const jsonTreeHtml = useMemo(() => {
    if (effectiveType !== 'typed') return ''
    // Typed WITH a schema renders structurally; otherwise fall back to the tree.
    if (effectiveSchema) return ''
    jsonNodeCounter = 0
    return renderJsonValue(fieldValues, 0, 'root')
  }, [effectiveType, fieldValues, effectiveSchema])

  // ── Schema tree ──
  const schemaTreeHtml = useMemo(() => {
    if (!outputSchema) return ''
    jsonNodeCounter = 0
    return renderJsonValue(outputSchema, 0, 'schema')
  }, [outputSchema])

  // ── Validation-error fallback (also when field_values is null) ──
  const showValidationError =
    validationStatus === 'validation_error' ||
    outputData?.['validation_status'] === 'validation_error'
  const effectiveRawOutput = normalizeRawOutput(
    rawOutput ?? (outputData?.['raw_output'] as string | undefined) ?? null,
  )

  // ── No data ──
  // Only empty when there is neither structured data nor a raw fallback. An
  // optimization run stores its final message as raw output (validation
  // fails against the business schema), so it must still render.
  if (!outputData && !effectiveRawOutput) {
    return (
      <Box sx={{ textAlign: 'center', py: 6, color: 'text.secondary' }}>
        <Typography variant="body2">
          {t('executions.resultTab.noData', { defaultValue: 'No result data available.' })}
        </Typography>
      </Box>
    )
  }

  // ── Loading schema ──
  if (schemaLoading) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}>
        <CircularProgress size={24} />
      </Box>
    )
  }

  const fieldErrors = outputData?.['validation_errors'] as Array<{ field: string; message: string }> | undefined

  return (
    <Box sx={{ py: 2 }}>
      {/* Meta row */}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 2, flexWrap: 'wrap' }}>
        <Typography
          variant="caption"
          sx={{ fontSize: 12, fontWeight: 600, color: 'text.secondary', textTransform: 'uppercase', letterSpacing: 0.4 }}
        >
          {t('agents.agentType.outputType', { defaultValue: 'Output Type' })}:
        </Typography>
        <Chip
          label={badge.label}
          size="small"
          sx={{
            fontWeight: 700,
            fontSize: 11,
            bgcolor: badge.bg,
            color: badge.color,
          }}
        />
        {/* Scriptability hint (task 5.12): typed/json boundaries are
            scriptable; text/markdown crossings need a semantic step. A
            command run is not a workflow boundary, so it opts out. */}
        {!hideScriptability && (
          <Chip
            label={t(scriptabilityKey, {
              defaultValue: scriptabilityKey.endsWith('scriptableBoundary')
                ? 'Scriptable boundary'
                : 'Semantic step — not scriptable',
            })}
            size="small"
            variant="outlined"
            data-testid="scriptability-hint"
            sx={{ fontSize: 11, fontWeight: 500 }}
          />
        )}
        {effectiveType === 'typed' && outputSchema && !effectiveSchema && (
          <Chip
            label={t('executions.resultTab.validated', { defaultValue: 'Validated ✓' })}
            size="small"
            sx={{ fontSize: 11, bgcolor: '#F1F5F9', color: '#475569', fontWeight: 500 }}
          />
        )}
        {validationStatus === 'valid' && effectiveType === 'typed' && (
          <Chip
            label={t('executions.resultTab.validationValid', { defaultValue: 'Validated ✓' })}
            size="small"
            data-testid="validation-valid-chip"
            sx={{ fontSize: 11, bgcolor: '#F0FDF4', color: '#15803D', fontWeight: 600 }}
          />
        )}
        {showValidationError && (
          <Chip
            label={t('executionLog.result.validationError', { defaultValue: 'Validation Error' })}
            size="small"
            sx={{ fontSize: 11, bgcolor: '#FEF2F2', color: '#DC2626', fontWeight: 600 }}
          />
        )}
      </Box>

      {/* ── Validation error banner ── */}
      {showValidationError && (
        <Box sx={{ mb: 2 }}>
          <Alert severity="error" variant="outlined">
            <Typography variant="body2" fontWeight={600}>
              {t('executionLog.result.validationErrorTitle', { defaultValue: 'Output Validation Failed' })}
            </Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
              {t('executionLog.result.validationErrorHint', {
                defaultValue: 'The agent output did not match the expected schema. Raw output is shown below as fallback.',
              })}
            </Typography>
            {fieldErrors && fieldErrors.length > 0 && (
              <Box component="ul" sx={{ mt: 1, mb: 0, pl: 2.5 }}>
                {fieldErrors.map((fe, i) => (
                  <Typography key={i} component="li" variant="caption" color="error">
                    <strong>{fe.field}</strong>: {fe.message}
                  </Typography>
                ))}
              </Box>
            )}
          </Alert>
        </Box>
      )}

      {/* ── Typed Output (schema-based structured view) ── */}
      {effectiveType === 'typed' && effectiveSchema && outputData && (
        <Box>
          <Typography
            variant="caption"
            sx={{ fontSize: 13, fontWeight: 600, color: 'text.secondary', textTransform: 'uppercase', letterSpacing: 0.4, mb: 1, display: 'block' }}
          >
            {t('executions.resultTab.structuredOutput', { defaultValue: 'Structured Output' })}
          </Typography>

          <MaximizableContent title={t('executions.resultTab.structuredOutput', { defaultValue: 'Structured Output' })}>
            <Box
              sx={{
                border: 1,
                borderColor: 'divider',
                borderRadius: 1,
                overflow: 'hidden',
                bgcolor: 'background.paper',
              }}
            >
              <TypedOutputRenderer fields={effectiveSchema.fields} values={fieldValues} />
            </Box>
          </MaximizableContent>
        </Box>
      )}

      {/* ── Typed JSON Output (fallback when no schema) ── */}
      {effectiveType === 'typed' && !effectiveSchema && outputData && (
        <Box>
          <Typography
            variant="caption"
            sx={{ fontSize: 13, fontWeight: 600, color: 'text.secondary', textTransform: 'uppercase', letterSpacing: 0.4, mb: 1, display: 'block' }}
          >
            {t('executions.resultTab.structuredOutput', { defaultValue: 'Structured Output' })}
          </Typography>

          <MaximizableContent title={t('executions.resultTab.structuredOutput', { defaultValue: 'Structured Output' })}>
            <Box
              sx={{
                fontFamily: 'monospace',
                fontSize: 13,
                lineHeight: 1.7,
                bgcolor: '#FAFBFC',
                border: 1,
                borderColor: 'divider',
                borderRadius: 1,
                p: 2,
                overflowX: 'auto',
                '& .ojt-line': { whiteSpace: 'nowrap', transition: 'background 0.2s', '&:hover': { bgcolor: 'rgba(0,0,0,0.02)' } },
                '& .ojt-key': { color: '#1D4ED8' },
                '& .ojt-str': { color: '#15803D' },
                '& .ojt-num': { color: '#C2410C' },
                '& .ojt-bool': { color: '#6D28D9' },
                '& .ojt-null': { color: '#9CA3AF', fontStyle: 'italic' },
                '& .ojt-bracket': { color: '#94A3B8' },
                '& .ojt-comma': { color: '#94A3B8' },
                '& .ojt-block': { display: 'inline' },
                '& .ojt-hidden': { display: 'none' },
                '& .ojt-toggle.ojt-collapsed': { transform: 'rotate(-90deg)' },
                '& .ojt-hl-key': { color: '#1D4ED8' },
                '& .ojt-hl-str': { color: '#15803D' },
                '& .ojt-hl-num': { color: '#C2410C' },
                '& .ojt-hl-bool': { color: '#6D28D9' },
              }}
              dangerouslySetInnerHTML={{ __html: jsonTreeHtml }}
            />
          </MaximizableContent>

          {/* Schema toggle */}
          {outputSchema && (
            <Box sx={{ mt: 2.5, pt: 1.5, borderTop: 1, borderColor: 'divider' }}>
              <Box
                component="button"
                onClick={() => setSchemaOpen(!schemaOpen)}
                sx={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 0.75,
                  px: 1.5,
                  py: 0.6,
                  border: 1,
                  borderColor: schemaOpen ? '#2563EB' : 'divider',
                  borderRadius: 20,
                  fontSize: 12,
                  fontWeight: 600,
                  cursor: 'pointer',
                  bgcolor: schemaOpen ? '#DBEAFE' : 'background.paper',
                  color: schemaOpen ? '#2563EB' : 'text.secondary',
                  transition: 'all 0.2s ease',
                  '&:hover': { borderColor: '#2563EB', color: '#2563EB' },
                  fontFamily: 'inherit',
                }}
              >
                <Typography variant="caption" sx={{ fontSize: 10, transition: 'transform 0.2s', transform: schemaOpen ? 'rotate(180deg)' : undefined }}>
                  ▾
                </Typography>
                {schemaOpen
                  ? t('executions.resultTab.hideSchema', { defaultValue: 'Hide Output Schema' })
                  : t('executions.resultTab.showSchema', { defaultValue: 'Show Output Schema' })}
              </Box>
              <Collapse in={schemaOpen}>
                <Box
                  sx={{
                    mt: 1.5,
                    fontFamily: 'monospace',
                    fontSize: 13,
                    lineHeight: 1.7,
                    bgcolor: '#FAFBFC',
                    border: 1,
                    borderColor: 'divider',
                    borderRadius: 1,
                    p: 2,
                    maxHeight: 400,
                    overflowY: 'auto',
                    '& .ojt-line': { whiteSpace: 'nowrap', transition: 'background 0.2s', '&:hover': { bgcolor: 'rgba(0,0,0,0.02)' } },
                    '& .ojt-key': { color: '#1D4ED8' },
                    '& .ojt-str': { color: '#15803D' },
                    '& .ojt-num': { color: '#C2410C' },
                    '& .ojt-bool': { color: '#6D28D9' },
                    '& .ojt-null': { color: '#9CA3AF', fontStyle: 'italic' },
                    '& .ojt-bracket': { color: '#94A3B8' },
                    '& .ojt-comma': { color: '#94A3B8' },
                    '& .ojt-block': { display: 'inline' },
                    '& .ojt-hidden': { display: 'none' },
                    '& .ojt-toggle.ojt-collapsed': { transform: 'rotate(-90deg)' },
                  }}
                  dangerouslySetInnerHTML={{ __html: schemaTreeHtml }}
                />
              </Collapse>
            </Box>
          )}
        </Box>
      )}

      {/* ── Text Output (rendered as markdown — covers legacy markdown/auto) ── */}
      {effectiveType === 'text' && (
        <Box>
          <Typography
            variant="caption"
            sx={{ fontSize: 13, fontWeight: 600, color: 'text.secondary', textTransform: 'uppercase', letterSpacing: 0.4, mb: 1, display: 'block' }}
          >
            {t('executions.resultTab.agentOutput', { defaultValue: 'Agent Output' })}
          </Typography>
          <MaximizableContent title={t('executions.resultTab.agentOutput', { defaultValue: 'Agent Output' })}>
            {textExtracted ? (
              // Use ContentRenderer for auto content-type-aware rendering
              <ContentRenderer mode="auto" content={textExtracted} />
            ) : (
              <Box
                component="pre"
                sx={{
                  bgcolor: '#FAFBFC',
                  border: 1,
                  borderColor: 'divider',
                  borderRadius: 1,
                  p: 2.5,
                  fontFamily: 'monospace',
                  fontSize: 13,
                  lineHeight: 1.6,
                  color: 'text.primary',
                  overflowX: 'auto',
                  whiteSpace: 'pre',
                  m: 0,
                  '& .ojt-hl-key': { color: '#1D4ED8' },
                  '& .ojt-hl-str': { color: '#15803D' },
                  '& .ojt-num': { color: '#C2410C' },
                  '& .ojt-bool': { color: '#6D28D9' },
                }}
                dangerouslySetInnerHTML={{ __html: syntaxHighlightJson(JSON.stringify(outputData, null, 2)) }}
              />
            )}
          </MaximizableContent>
        </Box>
      )}

      {/* ── Raw output fallback for validation errors ── */}
      {effectiveRawOutput && (showValidationError || !outputData) && (
        <Box sx={{ mt: 2.5, pt: 1.5, borderTop: 1, borderColor: 'divider' }}>
          <Typography
            variant="caption"
            sx={{ fontSize: 13, fontWeight: 600, color: 'text.secondary', textTransform: 'uppercase', letterSpacing: 0.4, mb: 1, display: 'block' }}
          >
            {looksLikeMarkdown(effectiveRawOutput)
              ? t('executionLog.result.finalResult', { defaultValue: 'Final Result' })
              : t('executionLog.result.rawFallback', { defaultValue: 'Raw Output (Fallback)' })}
          </Typography>
          {looksLikeMarkdown(effectiveRawOutput) ? (
            // Optimization runs (and other command runs) return a markdown
            // summary; show it formatted instead of as a repr blob.
            <Box
              data-testid="raw-output-markdown"
              sx={{
                border: 1,
                borderColor: 'divider',
                borderRadius: 1,
                p: 2.5,
                bgcolor: 'background.paper',
                '& h1, & h2, & h3': { fontSize: 16, fontWeight: 700, mt: 1.5, mb: 1 },
                '& p': { fontSize: 14, lineHeight: 1.65, mb: 1 },
                '& ul, & ol': { pl: 3, mb: 1 },
                '& li': { fontSize: 14, lineHeight: 1.6, mb: 0.5 },
                '& strong': { fontWeight: 700 },
                '& code': { bgcolor: '#F1F5F9', px: 0.75, borderRadius: 0.5, fontSize: 13, fontFamily: 'monospace' },
                '& pre': { bgcolor: '#1E293B', color: '#E2E8F0', p: 2, borderRadius: 1, overflowX: 'auto', fontSize: 13 },
              }}
            >
              <MarkdownRenderer content={effectiveRawOutput} />
            </Box>
          ) : (
            <Box
              component="pre"
              sx={{
                bgcolor: '#FAFBFC',
                border: 1,
                borderColor: 'divider',
                borderRadius: 1,
                p: 2.5,
                fontFamily: 'monospace',
                fontSize: 12,
                lineHeight: 1.5,
                color: 'text.primary',
                overflowX: 'auto',
                whiteSpace: 'pre-wrap',
                m: 0,
                wordBreak: 'break-word',
              }}
            >
              {effectiveRawOutput}
            </Box>
          )}
        </Box>
      )}
    </Box>
  )
}
