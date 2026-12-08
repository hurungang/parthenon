/**
 * Decision tool answer-contract helpers (pure, shared by the editor and tests).
 *
 * A decision tool is NOT typed by a data type: its answers are keyed by its
 * questions. The *contract* is the explicit, persisted projection of those
 * questions — key, type, required flag and the options/rubric that constrain
 * the answer. The editor previews it live and compares it with the saved copy.
 */
import type { DecisionToolQuestion } from '../api/decisionToolsApi'

export type ContractFieldType = 'choice' | 'score' | 'noul'

export interface ContractField {
  key: string
  type: ContractFieldType
  required: boolean
  /** choice: allowed option keys. */
  options?: string[]
  /** score: ordered rubric legend. */
  rubric?: string[]
}

/** Shape of a contract field as persisted by the backend. */
interface SavedContractField {
  key?: string
  type?: string
  required?: boolean
  options?: { key?: string; description?: string }[]
  rubric?: unknown[]
}

export interface SavedContract {
  version?: number
  fields?: SavedContractField[]
}

/** Build the live contract preview from the questions currently on the form. */
export function buildContractFields(
  questions: DecisionToolQuestion[],
): ContractField[] {
  const fields: ContractField[] = []
  for (const question of questions) {
    const key = question.question_key.trim()
    if (!key) continue
    const field: ContractField = {
      key,
      type: question.question_type,
      required: question.is_required,
    }
    if (question.question_type === 'choice') {
      const options = question.criteria_options
      if (options && !Array.isArray(options)) {
        field.options = Object.keys(options)
          .map((option) => option.trim())
          .filter((option) => option.length > 0)
      } else {
        field.options = []
      }
    } else if (question.question_type === 'score') {
      field.rubric = Array.isArray(question.criteria_options)
        ? question.criteria_options.map((entry) => String(entry))
        : []
    }
    fields.push(field)
  }
  return fields
}

/** Project the persisted contract document into the same preview shape. */
export function savedContractFields(
  contract: SavedContract | null | undefined,
): ContractField[] {
  const fields = contract?.fields
  if (!Array.isArray(fields)) return []
  const projected: ContractField[] = []
  for (const field of fields) {
    const key = (field.key ?? '').trim()
    if (!key) continue
    const rawType = (field.type ?? 'choice').toLowerCase()
    const type: ContractFieldType =
      rawType === 'score' || rawType === 'noul' ? rawType : 'choice'
    const entry: ContractField = {
      key,
      type,
      required: field.required !== false,
    }
    if (type === 'choice') {
      entry.options = (field.options ?? [])
        .map((option) => (option.key ?? '').trim())
        .filter((option) => option.length > 0)
    } else if (type === 'score') {
      entry.rubric = (field.rubric ?? []).map((line) => String(line))
    }
    projected.push(entry)
  }
  return projected
}

/** Stable signature for equality checks (order-sensitive). */
export function contractSignature(fields: ContractField[]): string {
  return JSON.stringify(
    fields.map((field) => ({
      key: field.key,
      type: field.type,
      required: field.required,
      options: field.options ?? [],
      rubric: field.rubric ?? [],
    })),
  )
}

/** True when the live preview differs from the persisted contract. */
export function contractDiffers(
  live: ContractField[],
  saved: ContractField[],
): boolean {
  return contractSignature(live) !== contractSignature(saved)
}
