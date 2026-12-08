import { useState } from 'react'
import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Divider,
  FormControl,
  FormControlLabel,
  FormHelperText,
  IconButton,
  InputAdornment,
  InputLabel,
  MenuItem,
  Radio,
  RadioGroup,
  Select,
  TextField,
  ToggleButton,
  Tooltip,
  ToggleButtonGroup,
  Typography,
} from '@mui/material'
import AddIcon from '@mui/icons-material/Add'
import VisibilityOutlinedIcon from '@mui/icons-material/VisibilityOutlined'
import ArrowUpwardIcon from '@mui/icons-material/ArrowUpward'
import ArrowDownwardIcon from '@mui/icons-material/ArrowDownward'
import CloseIcon from '@mui/icons-material/Close'
import ExpandMoreIcon from '@mui/icons-material/ExpandMore'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import apiClient from '../../api/apiClient'
import type {
  AgentDataType,
  AgentIdentity,
  AgentInputType,
  AgentOutputType,
  AgentRole,
  AgentType,
  CredentialRequirementServer,
  DeclaredResultType,
  ModelConfig,
  Skill,
  Sop,
  SopBindingInput,
  SkillBindingInput,
} from '../../types'
import { ContractSchemaPreview } from '../../components/agents/ContractSchemaPreview'
import { identityKindOf, isBuiltInIdentity } from '../../utils/agentIdentityUtils'
import { resolvePerIdentityCredentialServers } from '../../utils/credentialRequirementUtils'

const SLUG_PATTERN = /^[a-z0-9-]+$/

/** Declared result types selectable in the form — vocabulary: typed / text only. */
export const SELECTABLE_RESULT_TYPES: DeclaredResultType[] = ['typed', 'text']

export interface AgentTypeFormValues {
  name: string
  description: string
  identity_id: string
  role_id: string
  model_id: string
  system_instruction: string
  input_type: AgentInputType
  /** Required when `input_type === 'text'` — explains what to provide. */
  input_description: string
  /** Input contract data type id (typed input only; '' = none). */
  input_data_type_id: string
  /** Declared result type — explicit; legacy `auto` never reaches the form. */
  output_type: AgentOutputType
  /** Output contract data type id (typed result only; '' = none). */
  output_data_type_id: string
  /**
   * Legacy free-text schemas (read-only display only). They are NEVER
   * editable and NEVER submitted — the stored values stay untouched until the
   * operator converts them into registry data types.
   */
  legacy_input_schema: string
  legacy_output_schema: string
  /** True when the stored result type is the legacy `auto` value. */
  legacy_auto: boolean
  sop_bindings: SopBindingInput[]
  skill_bindings: SkillBindingInput[]
  guardrail_max_iterations: number
  guardrail_max_delegation_depth: number
  guardrail_max_delegated_steps: number
  guardrail_execution_timeout_seconds: number
  guardrail_token_budget: string
  guardrail_token_enforcement_mode: 'observe' | 'enforce'
  guardrail_token_fallback_mode: 'observe_and_log' | 'stop_on_next_hard_guardrail'
  guardrail_conversational_token_visibility_mode: 'enabled' | 'disabled'
  guardrail_conversational_continuation_policy: 'allow'
}

export const defaultAgentTypeFormValues: AgentTypeFormValues = {
  name: '',
  description: '',
  identity_id: '',
  role_id: '',
  model_id: '',
  system_instruction: '',
  input_type: 'none',
  input_description: '',
  input_data_type_id: '',
  output_type: 'text',
  output_data_type_id: '',
  legacy_input_schema: '',
  legacy_output_schema: '',
  legacy_auto: false,
  sop_bindings: [],
  skill_bindings: [],
  guardrail_max_iterations: 10,
  guardrail_max_delegation_depth: 3,
  guardrail_max_delegated_steps: 20,
  guardrail_execution_timeout_seconds: 300,
  guardrail_token_budget: '1000',
  guardrail_token_enforcement_mode: 'observe',
  guardrail_token_fallback_mode: 'observe_and_log',
  guardrail_conversational_token_visibility_mode: 'enabled',
  guardrail_conversational_continuation_policy: 'allow',
}

/**
 * Contract invariants mirrored client-side (server remains authoritative).
 * Blocks impossible combinations before submit: typed requires an output data
 * type, a data type requires typed, typed input requires an input data type,
 * and text input requires an input description. Returns i18n keys per field.
 */
export function validateAgentTypeContract(
  values: Pick<AgentTypeFormValues, 'input_type' | 'input_data_type_id' | 'output_type' | 'output_data_type_id'> & {
    input_description?: string
  },
): Record<string, string> {
  const errors: Record<string, string> = {}
  if (values.input_type !== 'conversation') {
    if (values.output_type === 'typed' && !values.output_data_type_id) {
      errors.output_data_type_id = 'agents.types.contract.typedRequiresDataType'
    }
    if (values.output_type !== 'typed' && values.output_data_type_id) {
      errors.output_type = 'agents.types.contract.dataTypeRequiresTyped'
    }
    if (values.input_type === 'typed' && !values.input_data_type_id) {
      errors.input_data_type_id = 'agents.types.contract.typedRequiresInputDataType'
    }
    if (values.input_type !== 'typed' && values.input_data_type_id) {
      errors.input_type = 'agents.types.contract.inputDataTypeRequiresTyped'
    }
    if (values.input_type === 'text' && !(values.input_description ?? '').trim()) {
      errors.input_description = 'agents.types.contract.inputDescriptionRequired'
    }
  }
  return errors
}

/**
 * Maps a loaded AgentType onto the form values: legacy stored result types
 * (`auto` / `markdown` / `json`) all open as `text` (with a legacy note for
 * `auto`); legacy free-text schemas surface read-only with a migration note
 * and are never silently converted.
 */
export function agentTypeToFormValues(
  at: import('../../types').AgentType,
  base: Omit<
    AgentTypeFormValues,
    | 'name' | 'description' | 'identity_id' | 'role_id' | 'model_id' | 'system_instruction'
    | 'input_type' | 'input_description' | 'input_data_type_id' | 'output_type' | 'output_data_type_id'
    | 'legacy_input_schema' | 'legacy_output_schema' | 'legacy_auto'
    | 'sop_bindings' | 'skill_bindings'
  >,
): AgentTypeFormValues {
  const legacyResultType = at.output_type === 'auto' || at.output_type === 'markdown' || at.output_type === 'json'
  return {
    name: at.name,
    description: at.description ?? '',
    identity_id: at.identity_id ?? '',
    role_id: at.role_id ?? '',
    model_id: at.model_id ?? '',
    system_instruction: at.system_instruction ?? '',
    input_type: at.input_type,
    input_description: at.input_description ?? '',
    input_data_type_id: at.input_data_type_id ?? '',
    output_type: legacyResultType ? 'text' : at.output_type,
    output_data_type_id: at.output_data_type_id ?? '',
    legacy_input_schema: at.input_schema ? JSON.stringify(at.input_schema, null, 2) : '',
    legacy_output_schema: at.output_schema ? JSON.stringify(at.output_schema, null, 2) : '',
    legacy_auto: at.output_type === 'auto',
    sop_bindings: (at.sop_bindings ?? []).map((b) => ({ sop_id: b.sop_id, order: b.order })),
    skill_bindings: (at.skill_bindings ?? []).map((b) => ({ skill_id: b.skill_id, order: b.order })),
    ...base,
  }
}

interface AgentTypeFormProps {
  values: AgentTypeFormValues
  onChange: (values: AgentTypeFormValues) => void
  /**
   * Persisted agent type (edit mode) — supplies the read-time
   * `per_identity_credential_servers` view so credential conflicts are shown
   * without extra calls when the binding has not been edited.
   */
  agentType?: AgentType | null
  /** Clears the host dialog's save error when the identity selection changes. */
  onClearSaveError?: () => void
}

/**
 * Reusable form for creating / editing an AgentType.
 * Covers all fields in the rearchitected AgentType schema.
 * Identity is selected first; the role dropdown is then filtered by the
 * identity's type via GET /agents/roles?allowed_for_identity_type=<type>.
 */
export function AgentTypeForm({
  values,
  onChange,
  agentType,
  onClearSaveError,
}: AgentTypeFormProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  // In-dialog data-type contract preview, opened from the icon next to the
  // type select (input / output).
  const [previewKind, setPreviewKind] = useState<'input' | 'output' | null>(null)
  const invalidAgentName = !!values.name && !SLUG_PATTERN.test(values.name)

  const set = <K extends keyof AgentTypeFormValues>(key: K, value: AgentTypeFormValues[K]) =>
    onChange({ ...values, [key]: value })

  const { data: identities, isLoading: identitiesLoading } = useQuery<AgentIdentity[]>({
    queryKey: ['agents', 'identities'],
    queryFn: async () => {
      const { data } = await apiClient.get<AgentIdentity[]>('/agents/identities')
      return data
    },
  })

  const { data: roles, isLoading: rolesLoading } = useQuery<AgentRole[]>({
    queryKey: ['agents', 'roles'],
    queryFn: async () => {
      const { data } = await apiClient.get<AgentRole[]>('/agents/roles')
      return data
    },
  })

  // Fetch roles assigned to the selected identity for validation
  const { data: identityRoles, isLoading: identityRolesLoading } = useQuery<AgentRole[]>({
    queryKey: ['agents', 'identities', values.identity_id, 'roles'],
    queryFn: async () => {
      const { data } = await apiClient.get<AgentRole[]>(`/agents/identities/${values.identity_id}/roles`)
      return data
    },
    enabled: !!values.identity_id,
  })

  // Warn if the selected role is not assigned to the selected identity
  const selectedRoleIsAssigned =
    !values.identity_id ||
    !values.role_id ||
    (identityRoles ?? []).some((r) => r.id === values.role_id)

  const { data: modelConfigs, isLoading: modelConfigsLoading } = useQuery<ModelConfig[]>({
    queryKey: ['agents', 'model-configs'],
    queryFn: async () => {
      const { data } = await apiClient.get<ModelConfig[]>('/agents/model-configs')
      return data
    },
  })

  const { data: sops, isLoading: sopsLoading } = useQuery<Sop[]>({
    queryKey: ['sops'],
    queryFn: async () => {
      const { data } = await apiClient.get<Sop[]>('/sops')
      return data
    },
  })

  const { data: skills, isLoading: skillsLoading } = useQuery<Skill[]>({
    queryKey: ['skills'],
    queryFn: async () => {
      const { data } = await apiClient.get<Skill[]>('/skills')
      return data
    },
  })

  const { data: dataTypes, isLoading: dataTypesLoading } = useQuery<AgentDataType[]>({
    queryKey: ['data-types', 'list'],
    queryFn: async () => {
      const { data } = await apiClient.get<{ items: AgentDataType[] }>('/data-types?page_size=100')
      return data?.items ?? []
    },
  })

  // ── Identity kind + credential-compatibility preview ─────────────────────
  // A built-in identity holds no credentials, so any bound server whose
  // effective requirement is `per_identity` will refuse the save. Resolve
  // those servers from the persisted agent-type view when the binding is
  // unchanged, otherwise from the role's sessions and the bound skills' tools.
  const selectedIdentity = (identities ?? []).find((i) => i.id === values.identity_id)
  const builtInSelected = selectedIdentity ? isBuiltInIdentity(selectedIdentity) : false
  const credentialSkillIds = values.skill_bindings.map((binding) => binding.skill_id)
  const persistedMatchesSelection =
    !!agentType &&
    agentType.identity_id === values.identity_id &&
    agentType.role_id === values.role_id &&
    (agentType.skill_bindings ?? []).length === values.skill_bindings.length &&
    (agentType.skill_bindings ?? []).every((binding) =>
      credentialSkillIds.includes(binding.skill_id),
    )
  const credentialPreviewEnabled =
    builtInSelected && (!!values.role_id || credentialSkillIds.length > 0)
  const { data: perIdentityServers } = useQuery<CredentialRequirementServer[]>({
    queryKey: [
      'agents',
      'per-identity-servers',
      values.role_id || '',
      [...credentialSkillIds].sort().join(','),
      persistedMatchesSelection ? agentType?.id ?? 'persisted' : 'draft',
    ],
    queryFn: () =>
      resolvePerIdentityCredentialServers({
        roleId: values.role_id || null,
        skillIds: credentialSkillIds,
        skills: skills ?? [],
        knownServers: persistedMatchesSelection
          ? agentType?.per_identity_credential_servers ?? null
          : null,
      }),
    enabled: credentialPreviewEnabled,
    retry: false,
  })

  // Build a flat list of { modelId, label } from all configs' enabled_models
  const flatModels: { modelId: string; label: string }[] = (modelConfigs ?? []).flatMap((mc) =>
    (mc.enabled_models ?? []).map((m) => ({
      modelId: m,
      label: `${m} (${mc.display_name})`,
    }))
  )

  const selectedRole = (roles ?? []).find((r) => r.id === values.role_id)
  const roleSops = (sops ?? []).filter((s) => (selectedRole?.sop_ids ?? []).includes(s.id))
  const roleSkills = (skills ?? []).filter((s) => (selectedRole?.skill_ids ?? []).includes(s.id))
  const isConversation = values.input_type === 'conversation'

  // ── Contract invariants + preview data (tasks 5.9 / 5.10) ────────────────
  const contractErrors = validateAgentTypeContract(values)
  const selectedInputDataType = (dataTypes ?? []).find(
    (dt) => dt.id === values.input_data_type_id,
  ) ?? null
  const selectedOutputDataType = (dataTypes ?? []).find(
    (dt) => dt.id === values.output_data_type_id,
  ) ?? null
  const resultTypeLabel = (rt: DeclaredResultType): string => {
    switch (rt) {
      case 'typed':
        return t('agents.types.contract.resultTyped', { defaultValue: 'Typed (data type)' })
      default:
        return t('agents.types.contract.resultText', { defaultValue: 'Text' })
    }
  }

  // Registries the form depends on — the contract pickers, binding editors
  // and model selector render empty/misleading values until these land, so
  // the form is disabled (with a visible indicator) until they are loaded.
  const formLoading = [
    identitiesLoading,
    rolesLoading,
    identityRolesLoading,
    sopsLoading,
    skillsLoading,
    modelConfigsLoading,
    dataTypesLoading,
  ].some((loading) => loading === true)

  // Detect orphaned bindings — bound SOPs/Skills no longer in the selected role
  const roleSopIdSet = new Set(selectedRole?.sop_ids ?? [])
  const roleSkillIdSet = new Set(selectedRole?.skill_ids ?? [])
  const orphanSops = values.sop_bindings.filter((b) => !roleSopIdSet.has(b.sop_id))
  const orphanSkills = values.skill_bindings.filter((b) => !roleSkillIdSet.has(b.skill_id))
  const hasOrphans = orphanSops.length > 0 || orphanSkills.length > 0
  const orphanSopNames = orphanSops
    .map((b) => (sops ?? []).find((s) => s.id === b.sop_id)?.name ?? b.sop_id)
    .join(', ')
  const orphanSkillNames = orphanSkills
    .map((b) => (skills ?? []).find((s) => s.id === b.skill_id)?.name ?? b.skill_id)
    .join(', ')

  const handleRemoveOrphans = () => {
    const validSops = values.sop_bindings.filter((b) => roleSopIdSet.has(b.sop_id))
    const validSkills = values.skill_bindings.filter((b) => roleSkillIdSet.has(b.skill_id))
    onChange({ ...values, sop_bindings: validSops, skill_bindings: validSkills })
  }

  // ── Binding management helpers ─────────────────────────────────────────
  const [showAddBinding, setShowAddBinding] = useState(false)
  const [addBindingType, setAddBindingType] = useState<'sop' | 'skill'>('sop')
  const [addBindingId, setAddBindingId] = useState('')

  const boundSopIds = new Set(values.sop_bindings.map((b) => b.sop_id))
  const boundSkillIds = new Set(values.skill_bindings.map((b) => b.skill_id))

  const handleAddBinding = () => {
    if (!addBindingId) return
    if (addBindingType === 'sop') {
      const maxOrder = values.sop_bindings.reduce((max, b) => Math.max(max, b.order), 0)
      onChange({
        ...values,
        sop_bindings: [...values.sop_bindings, { sop_id: addBindingId, order: maxOrder + 1 }],
      })
    } else {
      const maxOrder = values.skill_bindings.reduce((max, b) => Math.max(max, b.order), 0)
      onChange({
        ...values,
        skill_bindings: [...values.skill_bindings, { skill_id: addBindingId, order: maxOrder + 1 }],
      })
    }
    setAddBindingId('')
    setShowAddBinding(false)
  }

  const handleRemoveBinding = (type: 'sop' | 'skill', index: number) => {
    if (type === 'sop') {
      const updated = values.sop_bindings.filter((_, i) => i !== index)
      onChange({ ...values, sop_bindings: updated })
    } else {
      const updated = values.skill_bindings.filter((_, i) => i !== index)
      onChange({ ...values, skill_bindings: updated })
    }
  }

  const handleMoveBinding = (type: 'sop' | 'skill', index: number, direction: 'up' | 'down') => {
    if (type === 'sop') {
      const list = [...values.sop_bindings]
      const targetIndex = direction === 'up' ? index - 1 : index + 1
      if (targetIndex < 0 || targetIndex >= list.length) return
      const tempOrder = list[index].order
      list[index] = { ...list[index], order: list[targetIndex].order }
      list[targetIndex] = { ...list[targetIndex], order: tempOrder }
      onChange({ ...values, sop_bindings: list })
    } else {
      const list = [...values.skill_bindings]
      const targetIndex = direction === 'up' ? index - 1 : index + 1
      if (targetIndex < 0 || targetIndex >= list.length) return
      const tempOrder = list[index].order
      list[index] = { ...list[index], order: list[targetIndex].order }
      list[targetIndex] = { ...list[targetIndex], order: tempOrder }
      onChange({ ...values, skill_bindings: list })
    }
  }

  const tokenBudgetHelperText = isConversation
    ? t('agents.types.guardrails.tokenBudgetConversationHint', {
        value: '1000',
        defaultValue: 'Visible current-session usage threshold. Default: {{value}}k tokens.',
      })
    : t('agents.types.guardrails.tokenBudgetNonConversationHint', {
        value: '1000',
        defaultValue: 'Budget for non-conversational enforcement. Default: {{value}}k tokens.',
      })

  // When identity changes: keep role if still valid, just update identity_id.
  // Any previous save-time credential/deprovisioned refusal no longer applies.
  const handleIdentityChange = (newIdentityId: string) => {
    onClearSaveError?.()
    onChange({ ...values, identity_id: newIdentityId })
  }

  if (formLoading) {
    return (
      <Box
        sx={{ display: 'flex', alignItems: 'center', gap: 2, p: 4, justifyContent: 'center' }}
        data-testid="agent-type-form-loading"
      >
        <CircularProgress size={24} />
        <Typography variant="body2" color="text.secondary">
          {t('agents.types.formLoading', { defaultValue: 'Loading registries…' })}
        </Typography>
      </Box>
    )
  }

  return (
    <Box display="flex" flexDirection="column" gap={2}>
      <TextField
        label={t('app.name')}
        value={values.name}
        onChange={(e) => set('name', e.target.value)}
        fullWidth
        required
        error={invalidAgentName}
        helperText={invalidAgentName ? t('agents.types.slugNameHelper') : t('agents.types.slugNameHint')}
      />
      <TextField
        label={t('app.description')}
        value={values.description}
        onChange={(e) => set('description', e.target.value)}
        fullWidth
        multiline
        rows={2}
      />

      {/* Identity selector */}
      <FormControl fullWidth>
        <InputLabel>{t('agents.types.identity')}</InputLabel>
        <Select
          value={values.identity_id}
          label={t('agents.types.identity')}
          onChange={(e) => handleIdentityChange(e.target.value)}
        >
          <MenuItem value=""><em>{t('agents.types.noIdentity')}</em></MenuItem>
          {(identities ?? [])
            .filter(
              (identity) =>
                identity.status !== 'deprovisioned' || identity.id === values.identity_id,
            )
            .map((identity) => {
              const retired = identity.status === 'deprovisioned'
              const label = retired
                ? t('agents.types.identityOptionRetired', { name: identity.name })
                : t(
                    identityKindOf(identity) === 'built_in'
                      ? 'agents.types.identityOptionBuiltIn'
                      : 'agents.types.identityOptionProvider',
                    { name: identity.name },
                  )
              return (
                <MenuItem key={identity.id} value={identity.id} disabled={retired}>
                  {label}
                </MenuItem>
              )
            })}
        </Select>
        {builtInSelected && (
          <FormHelperText>
            {t('agents.types.identityKindBuiltIn')} · {t('agents.identities.builtInIntroChip')}
          </FormHelperText>
        )}
      </FormControl>

      {/* Credential-compatibility preview: which bound servers refuse a
          built-in identity. Server-side guard remains authoritative. */}
      {builtInSelected && (perIdentityServers ?? []).length > 0 && (
        <Alert
          severity="warning"
          data-testid="identity-credential-requirement"
          action={
            <Button
              color="inherit"
              size="small"
              onClick={() => navigate('/system/identity-providers')}
            >
              {t('agents.types.credentialRequirementConnectProvider')}
            </Button>
          }
        >
          <Typography variant="body2" fontWeight={700}>
            {t('agents.types.credentialRequirementTitle')}
          </Typography>
          <Typography variant="body2" mt={0.5}>
            {t('agents.types.credentialRequirementHint')}
          </Typography>
          <Box component="ul" sx={{ m: 0, mt: 0.5, pl: 2.5 }}>
            {(perIdentityServers ?? []).map((server) => (
              <li key={server.server_id}>
                <Typography variant="body2">
                  {t('agents.types.credentialRequirementServer', {
                    server: server.server_name,
                  })}
                  {server.tools.length > 0 &&
                    ` · ${t('agents.types.credentialRequirementTools', {
                      tools: server.tools.join(', '),
                    })}`}
                </Typography>
              </li>
            ))}
          </Box>
        </Alert>
      )}

      <FormControl fullWidth error={!selectedRoleIsAssigned}>
        <InputLabel>{t('agents.types.role')}</InputLabel>
        <Select
          value={values.role_id}
          label={t('agents.types.role')}
          onChange={(e) => set('role_id', e.target.value)}
        >
          <MenuItem value=""><em>{t('agents.types.noRole')}</em></MenuItem>
          {(roles ?? []).map((r) => (
            <MenuItem key={r.id} value={r.id}>{r.name}</MenuItem>
          ))}
        </Select>
        {!selectedRoleIsAssigned && (
          <FormHelperText>{t('agents.types.roleNotAssignedToIdentity')}</FormHelperText>
        )}
      </FormControl>

      <FormControl fullWidth>
        <InputLabel>{t('agents.types.modelId')}</InputLabel>
        <Select
          value={values.model_id}
          label={t('agents.types.modelId')}
          onChange={(e) => set('model_id', e.target.value)}
        >
          <MenuItem value=""><em>{t('agents.types.noModel')}</em></MenuItem>
          {flatModels.map((m) => (
            <MenuItem key={m.modelId} value={m.modelId}>{m.label}</MenuItem>
          ))}
        </Select>
      </FormControl>

      {/* ── Workflow Configuration ────────────────────────────────────── */}
      <Divider sx={{ my: 1 }} />
      <Typography variant="subtitle1" fontWeight={600}>
        {t('agents.types.workflowConfig')}
      </Typography>

      <TextField
        label={t('agents.types.systemInstruction')}
        value={values.system_instruction}
        onChange={(e) => set('system_instruction', e.target.value)}
        fullWidth
        multiline
        rows={3}
      />

      {/* ── SOP / Skill Bindings Section ──────────────────────────────── */}
      <Box>
        <Typography variant="subtitle1" fontWeight={600} gutterBottom>
          {t('agents.types.bindings.title')}
        </Typography>
        <Typography variant="body2" color="text.secondary" mb={1}>
          {t('agents.types.bindings.sectionHint')}
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ fontStyle: 'italic', mb: 1 }}>
          {t('agents.types.bindings.skillsLazyHint')}
        </Typography>

        {values.sop_bindings.length === 0 && values.skill_bindings.length === 0 && (
          <Typography variant="body2" color="error" sx={{ fontStyle: 'italic', mb: 1 }}>
            {t('agents.types.bindings.validationRequired')}
          </Typography>
        )}

        {hasOrphans && (
          <Alert severity="warning" sx={{ mb: 1.5 }} action={
            <Button size="small" color="inherit" onClick={handleRemoveOrphans}>
              {t('agents.types.bindings.removeOrphans')}
            </Button>
          }>
            <Typography variant="body2">
              {t('agents.types.bindings.orphanWarning')}
            </Typography>
            {orphanSopNames && (
              <Typography variant="body2" component="div" sx={{ mt: 0.5 }}>
                <strong>SOP:</strong> {orphanSopNames}
              </Typography>
            )}
            {orphanSkillNames && (
              <Typography variant="body2" component="div">
                <strong>{t('agents.types.bindings.typeSkill')}:</strong> {orphanSkillNames}
              </Typography>
            )}
          </Alert>
        )}

        {/* Render sorted merged bindings */}
        {[...values.sop_bindings.map((b) => ({ ...b, type: 'sop' as const })),
          ...values.skill_bindings.map((b) => ({ ...b, type: 'skill' as const }))]
          .sort((a, b) => a.order - b.order)
          .map((binding) => {
            const isSop = binding.type === 'sop'
            const item = isSop
              ? (sops ?? []).find((s) => s.id === (binding as typeof binding & { sop_id: string }).sop_id)
              : (skills ?? []).find((s) => s.id === (binding as typeof binding & { skill_id: string }).skill_id)
            const listIndex = isSop
              ? values.sop_bindings.findIndex((b) => b.sop_id === (binding as typeof binding & { sop_id: string }).sop_id)
              : values.skill_bindings.findIndex((b) => b.skill_id === (binding as typeof binding & { skill_id: string }).skill_id)
            const list = isSop ? values.sop_bindings : values.skill_bindings
            const isFirst = listIndex === 0
            const isLast = listIndex === list.length - 1
            const isOrphan = isSop
              ? !roleSopIdSet.has((binding as typeof binding & { sop_id: string }).sop_id)
              : !roleSkillIdSet.has((binding as typeof binding & { skill_id: string }).skill_id)
            return (
              <Box key={`${isSop ? 'sop' : 'skill'}-${isSop ? (binding as typeof binding & { sop_id: string }).sop_id : (binding as typeof binding & { skill_id: string }).skill_id}`}
                display="flex" alignItems="center" gap={1} mb={0.5}
                sx={isOrphan ? { border: 1, borderColor: 'warning.main', borderRadius: 1, p: 0.5, bgcolor: 'warning.50' } : undefined}>
                <Typography variant="body2" color="text.secondary" sx={{ minWidth: 28 }}>
                  #{binding.order}
                </Typography>
                <Chip
                  label={isSop ? t('agents.types.bindings.typeSop') : t('agents.types.bindings.typeSkill')}
                  color={isSop ? 'primary' : 'secondary'}
                  size="small"
                  variant="outlined"
                />
                <Typography variant="body2" sx={{ flex: 1 }}>
                  {item?.name ?? t('agents.types.bindings.brokenReference')}
                </Typography>
                <IconButton
                  size="small"
                  onClick={() => handleMoveBinding(isSop ? 'sop' : 'skill', listIndex, 'up')}
                  disabled={isFirst}
                  aria-label={t('agents.types.bindings.moveUp')}
                >
                  <ArrowUpwardIcon fontSize="small" />
                </IconButton>
                <IconButton
                  size="small"
                  onClick={() => handleMoveBinding(isSop ? 'sop' : 'skill', listIndex, 'down')}
                  disabled={isLast}
                  aria-label={t('agents.types.bindings.moveDown')}
                >
                  <ArrowDownwardIcon fontSize="small" />
                </IconButton>
                <IconButton
                  size="small"
                  color="error"
                  onClick={() => handleRemoveBinding(isSop ? 'sop' : 'skill', listIndex)}
                  aria-label={t('agents.types.bindings.remove')}
                >
                  <CloseIcon fontSize="small" />
                </IconButton>
              </Box>
            )
          })}

        {showAddBinding ? (
          <Box display="flex" alignItems="center" gap={1} mt={1}>
            <ToggleButtonGroup
              value={addBindingType}
              exclusive
              onChange={(_, v) => { if (v) { setAddBindingType(v); setAddBindingId('') } }}
              size="small"
            >
              <ToggleButton value="sop">{t('agents.types.bindings.typeSop')}</ToggleButton>
              <ToggleButton value="skill">{t('agents.types.bindings.typeSkill')}</ToggleButton>
            </ToggleButtonGroup>
            <FormControl size="small" sx={{ minWidth: 200 }}>
              <Select
                value={addBindingId}
                displayEmpty
                onChange={(e) => setAddBindingId(e.target.value)}
              >
                <MenuItem value="" disabled>
                  <em>{t('agents.types.bindings.selectPlaceholder')}</em>
                </MenuItem>
                {addBindingType === 'sop'
                  ? roleSops
                      .filter((s) => !boundSopIds.has(s.id))
                      .map((s) => (
                        <MenuItem key={s.id} value={s.id}>{s.name}</MenuItem>
                      ))
                  : roleSkills
                      .filter((s) => !boundSkillIds.has(s.id))
                      .map((s) => (
                        <MenuItem key={s.id} value={s.id}>{s.name}</MenuItem>
                      ))
                }
              </Select>
            </FormControl>
            <Button
              size="small"
              variant="contained"
              onClick={handleAddBinding}
              disabled={!addBindingId}
            >
              {t('app.add')}
            </Button>
            <Button
              size="small"
              onClick={() => { setShowAddBinding(false); setAddBindingId('') }}
            >
              {t('app.cancel')}
            </Button>
          </Box>
        ) : (
          <Box mt={1}>
            <Button
              size="small"
              startIcon={<AddIcon />}
              onClick={() => setShowAddBinding(true)}
              disabled={!values.role_id}
            >
              {t('agents.types.bindings.addBinding')}
            </Button>
          </Box>
        )}
      </Box>

      {/* ── Input / Output ────────────────────────────────────────────── */}
      <Divider sx={{ my: 1 }} />
      <Typography variant="subtitle1" fontWeight={600}>
        {t('agents.types.inputOutput')}
      </Typography>

      {values.legacy_auto && (
        <Alert severity="info" data-testid="legacy-auto-note">
          {t('agents.types.contract.legacyAutoNote', {
            defaultValue:
              'This agent still stores the legacy result type "auto". It now reads as the explicit type selected below — save to confirm it. "Auto" is no longer selectable.',
          })}
        </Alert>
      )}

      {isConversation && (
        <Alert severity="info" data-testid="conversational-result-note">
          {t('agents.types.contract.conversationalFixedText', {
            defaultValue: 'Text — automatic. Conversational turns always answer in Markdown; no result type is configurable.',
          })}
        </Alert>
      )}

      {values.legacy_input_schema && (
        <Alert severity="warning" data-testid="legacy-input-schema-note">
          <Typography variant="body2" fontWeight={600}>
            {t('agents.types.contract.legacySchemaTitle', { defaultValue: 'Legacy free-text input schema (read-only)' })}
          </Typography>
          <Typography variant="body2" sx={{ mt: 0.5 }}>
            {t('agents.types.contract.legacySchemaNote', {
              defaultValue:
                'This agent stores a legacy free-text schema. It stays readable and untouched — recreate it as a data type in the registry to use structured contracts.',
            })}
          </Typography>
          <Box
            component="pre"
            sx={{ mt: 1, mb: 0, p: 1, fontSize: 12, overflowX: 'auto', bgcolor: 'grey.50', borderRadius: 1, m: 0 }}
          >
            {values.legacy_input_schema}
          </Box>
        </Alert>
      )}

      {values.legacy_output_schema && (
        <Alert severity="warning" data-testid="legacy-output-schema-note">
          <Typography variant="body2" fontWeight={600}>
            {t('agents.types.contract.legacySchemaTitle', { defaultValue: 'Legacy free-text output schema (read-only)' })}
          </Typography>
          <Typography variant="body2" sx={{ mt: 0.5 }}>
            {t('agents.types.contract.legacySchemaNote', {
              defaultValue:
                'This agent stores a legacy free-text schema. It stays readable and untouched — recreate it as a data type in the registry to use structured contracts.',
            })}
          </Typography>
          <Box
            component="pre"
            sx={{ mt: 1, mb: 0, p: 1, fontSize: 12, overflowX: 'auto', bgcolor: 'grey.50', borderRadius: 1, m: 0 }}
          >
            {values.legacy_output_schema}
          </Box>
        </Alert>
      )}

      {/* Input type: radio group — unified vocabulary on both panels. */}
      <FormControl error={contractErrors.input_type !== undefined}>
        <Typography variant="body2" fontWeight={600} gutterBottom>
          {t('agents.types.inputType')}
        </Typography>
        <RadioGroup
          row
          value={values.input_type}
          onChange={(_, v) => {
            const newType = v as AgentInputType
            const updated: AgentTypeFormValues = { ...values, input_type: newType }
            // Input contract cleanup: typed keeps its data type, the other
            // modes carry none.
            if (newType !== 'typed') updated.input_data_type_id = ''
            // The description only applies to the text input mode.
            if (newType !== 'text') updated.input_description = ''
            // Conversational agents have no configurable result type — the
            // output collapses to the fixed text type.
            if (newType === 'conversation') {
              updated.output_type = 'text'
              updated.output_data_type_id = ''
            }
            onChange(updated)
          }}
        >
          <FormControlLabel value="none" control={<Radio />} label={t('agents.types.inputNone')} />
          <FormControlLabel value="conversation" control={<Radio />} label={t('agents.types.inputConversation')} />
          <FormControlLabel value="typed" control={<Radio />} label={t('agents.types.inputTyped')} />
          <FormControlLabel value="text" control={<Radio />} label={t('agents.types.inputText')} />
        </RadioGroup>
        {contractErrors.input_type && (
          <FormHelperText>{t(contractErrors.input_type)}</FormHelperText>
        )}
      </FormControl>

      {values.input_type === 'text' && (
        <TextField
          label={t('agents.types.contract.inputDescription')}
          value={values.input_description}
          onChange={(e) => set('input_description', e.target.value)}
          fullWidth
          required
          multiline
          rows={2}
          error={contractErrors.input_description !== undefined}
          helperText={
            contractErrors.input_description
              ? t(contractErrors.input_description)
              : t('agents.types.contract.inputDescriptionHint', {
                  defaultValue: 'Shown to operators on the launch form — describe what to provide.',
                })
          }
        />
      )}

      {values.input_type === 'typed' && (
        <>
          <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 1 }}>
          <FormControl fullWidth error={contractErrors.input_data_type_id !== undefined}>
            <InputLabel>{t('agents.types.contract.inputDataType')}</InputLabel>
            <Select
              value={dataTypes !== undefined ? values.input_data_type_id : ''}
              label={t('agents.types.contract.inputDataType')}
              onChange={(e) => set('input_data_type_id', e.target.value)}
            >
              <MenuItem value="">
                <em>{t('agents.types.contract.noInputDataType')}</em>
              </MenuItem>
              {(dataTypes ?? []).map((dt) => (
                <MenuItem key={dt.id} value={dt.id}>
                  {dt.name}
                </MenuItem>
              ))}
            </Select>
            <FormHelperText error={contractErrors.input_data_type_id !== undefined}>
              {contractErrors.input_data_type_id
                ? t(contractErrors.input_data_type_id)
                : t('agents.types.contract.inputDataTypeHint', {
                    defaultValue: 'Runs receive a structured record matching this data type.',
                  })}
            </FormHelperText>
          </FormControl>
          <Tooltip title={t('agents.types.contract.previewIconButton', { defaultValue: 'Preview data type schema' })}>
            <span>
              <IconButton
                aria-label={t('agents.types.contract.previewIconButton', { defaultValue: 'Preview data type schema' })}
                data-testid="preview-input-dt"
                disabled={!selectedInputDataType}
                onClick={() => setPreviewKind('input')}
                size="small"
                sx={{ mt: 1 }}
              >
                <VisibilityOutlinedIcon />
              </IconButton>
            </span>
          </Tooltip>
          </Box>
        </>
      )}

      {/* Result type: task agents only. Conversational agents show the
          fixed "Markdown — automatic" note above and no selector at all. */}
      {!isConversation && (
        <>
          <FormControl error={contractErrors.output_type !== undefined}>
            <Typography variant="body2" fontWeight={600} gutterBottom>
              {t('agents.types.contract.resultType')}
            </Typography>
            <RadioGroup
              row
              value={values.output_type}
              onChange={(_, v) => {
                const newType = v as AgentOutputType
                const updated: AgentTypeFormValues = { ...values, output_type: newType }
                // Typed is the only result type that carries a data type.
                if (newType !== 'typed') updated.output_data_type_id = ''
                onChange(updated)
              }}
            >
              {SELECTABLE_RESULT_TYPES.map((rt) => (
                <FormControlLabel key={rt} value={rt} control={<Radio />} label={resultTypeLabel(rt)} />
              ))}
            </RadioGroup>
            {contractErrors.output_type && (
              <FormHelperText error>{t(contractErrors.output_type)}</FormHelperText>
            )}
            <FormHelperText>
              {t('agents.types.contract.resultTypeHint', {
                defaultValue:
                  'Declares what every run of this agent returns. Typed is scriptable; Text is semantic (rendered as Markdown).',
              })}
            </FormHelperText>
          </FormControl>

          {values.output_type === 'typed' ? (
            <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 1 }}>
            <FormControl fullWidth error={contractErrors.output_data_type_id !== undefined}>
              <InputLabel>{t('agents.types.outputDataType')}</InputLabel>
              <Select
                value={dataTypes !== undefined ? values.output_data_type_id : ''}
                label={t('agents.types.outputDataType')}
                onChange={(e) => set('output_data_type_id', e.target.value)}
              >
                <MenuItem value="">
                  <em>{t('agents.types.noOutputDataType')}</em>
                </MenuItem>
                {(dataTypes ?? []).map((dt) => (
                  <MenuItem key={dt.id} value={dt.id}>
                    {dt.name}
                  </MenuItem>
                ))}
              </Select>
              <FormHelperText error={contractErrors.output_data_type_id !== undefined}>
                {contractErrors.output_data_type_id
                  ? t(contractErrors.output_data_type_id)
                  : t('agents.types.outputDataTypeHint')}
              </FormHelperText>
            </FormControl>
            <Tooltip title={t('agents.types.contract.previewIconButton', { defaultValue: 'Preview data type schema' })}>
              <span>
                <IconButton
                  aria-label={t('agents.types.contract.previewIconButton', { defaultValue: 'Preview data type schema' })}
                  data-testid="preview-output-dt"
                  disabled={!selectedOutputDataType}
                  onClick={() => setPreviewKind('output')}
                  size="small"
                  sx={{ mt: 1 }}
                >
                  <VisibilityOutlinedIcon />
                </IconButton>
              </span>
            </Tooltip>
            </Box>
          ) : (
            <>
              <FormControl fullWidth disabled>
                <InputLabel>{t('agents.types.outputDataType')}</InputLabel>
                <Select value="" label={t('agents.types.outputDataType')}>
                  <MenuItem value="">
                    <em>{t('agents.types.noOutputDataType')}</em>
                  </MenuItem>
                </Select>
                <FormHelperText>
                  {t('agents.types.contract.dataTypeNeedsTyped', {
                    defaultValue: 'A data type can only be attached to the Typed result type.',
                  })}
                </FormHelperText>
              </FormControl>
              {values.output_data_type_id && (
                <Typography variant="caption" color="warning.main">
                  {t('agents.types.contract.dataTypeClearedOnSwitch', {
                    defaultValue: 'The attached data type will be cleared when you save.',
                  })}
                </Typography>
              )}
            </>
          )}
        </>
      )}

      <Accordion variant="outlined" defaultExpanded={false}>
        <AccordionSummary expandIcon={<ExpandMoreIcon />}>
          <Box>
            <Typography variant="subtitle1" fontWeight={600}>
              {t('agents.types.guardrails.title')}
            </Typography>
            <Typography variant="body2" color="text.secondary">
              {t('agents.types.guardrails.sectionHint')}
            </Typography>
          </Box>
        </AccordionSummary>
        <AccordionDetails>
          <Box display="flex" flexDirection="column" gap={2}>
            <Box display="grid" gridTemplateColumns={{ xs: '1fr', md: '1fr 1fr' }} gap={2}>
              <TextField
                type="number"
                label={t('agents.types.guardrails.maxIterations')}
                value={values.guardrail_max_iterations}
                onChange={(e) => set('guardrail_max_iterations', Number(e.target.value || 0))}
                inputProps={{ min: 1, max: 1000 }}
                fullWidth
              />
              <TextField
                type="number"
                label={t('agents.types.guardrails.timeoutSeconds')}
                value={values.guardrail_execution_timeout_seconds}
                onChange={(e) => set('guardrail_execution_timeout_seconds', Number(e.target.value || 0))}
                inputProps={{ min: 1, max: 86400 }}
                fullWidth
              />
              <TextField
                type="number"
                label={t('agents.types.guardrails.maxDelegationDepth')}
                value={values.guardrail_max_delegation_depth}
                onChange={(e) => set('guardrail_max_delegation_depth', Number(e.target.value || 0))}
                inputProps={{ min: 0 }}
                fullWidth
              />
              <TextField
                type="number"
                label={t('agents.types.guardrails.maxDelegatedSteps')}
                value={values.guardrail_max_delegated_steps}
                onChange={(e) => set('guardrail_max_delegated_steps', Number(e.target.value || 0))}
                inputProps={{ min: 0, max: 5000 }}
                fullWidth
              />
            </Box>

            <Divider />

            <Box>
              <Typography variant="subtitle2" gutterBottom>
                {isConversation
                  ? t('agents.types.guardrails.conversationalSectionTitle')
                  : t('agents.types.guardrails.nonConversationalSectionTitle')}
              </Typography>
              <Box display="grid" gridTemplateColumns={{ xs: '1fr', md: '1fr 1fr' }} gap={2}>
                <TextField
                  type="number"
                  label={t('agents.types.guardrails.tokenBudget')}
                  value={values.guardrail_token_budget}
                  onChange={(e) => set('guardrail_token_budget', e.target.value)}
                  inputProps={{ min: 1 }}
                  InputProps={{
                    endAdornment: <InputAdornment position="end">{t('agents.types.guardrails.tokenBudgetUnit')}</InputAdornment>,
                  }}
                  fullWidth
                  helperText={tokenBudgetHelperText}
                />

                {!isConversation ? (
                  <>
                    <FormControl fullWidth>
                      <InputLabel>{t('agents.types.guardrails.tokenEnforcementMode')}</InputLabel>
                      <Select
                        value={values.guardrail_token_enforcement_mode}
                        label={t('agents.types.guardrails.tokenEnforcementMode')}
                        onChange={(e) => set('guardrail_token_enforcement_mode', e.target.value as 'observe' | 'enforce')}
                      >
                        <MenuItem value="observe">{t('agents.types.guardrails.observeMode')}</MenuItem>
                        <MenuItem value="enforce">{t('agents.types.guardrails.enforceMode')}</MenuItem>
                      </Select>
                    </FormControl>
                    <FormControl fullWidth>
                      <InputLabel>{t('agents.types.guardrails.tokenFallbackMode')}</InputLabel>
                      <Select
                        value={values.guardrail_token_fallback_mode}
                        label={t('agents.types.guardrails.tokenFallbackMode')}
                        onChange={(e) => set('guardrail_token_fallback_mode', e.target.value as 'observe_and_log' | 'stop_on_next_hard_guardrail')}
                      >
                        <MenuItem value="observe_and_log">{t('agents.types.guardrails.observeAndLog')}</MenuItem>
                        <MenuItem value="stop_on_next_hard_guardrail">{t('agents.types.guardrails.stopOnNextHardGuardrail')}</MenuItem>
                      </Select>
                    </FormControl>
                  </>
                ) : (
                  <>
                    <FormControl fullWidth>
                      <InputLabel>{t('agents.types.guardrails.conversationalVisibilityMode')}</InputLabel>
                      <Select
                        value={values.guardrail_conversational_token_visibility_mode}
                        label={t('agents.types.guardrails.conversationalVisibilityMode')}
                        onChange={(e) => set('guardrail_conversational_token_visibility_mode', e.target.value as 'enabled' | 'disabled')}
                      >
                        <MenuItem value="enabled">{t('agents.types.guardrails.visibilityEnabled')}</MenuItem>
                        <MenuItem value="disabled">{t('agents.types.guardrails.visibilityDisabled')}</MenuItem>
                      </Select>
                    </FormControl>
                    <FormControl fullWidth>
                      <InputLabel>{t('agents.types.guardrails.conversationalContinuationPolicy')}</InputLabel>
                      <Select
                        value={values.guardrail_conversational_continuation_policy}
                        label={t('agents.types.guardrails.conversationalContinuationPolicy')}
                        onChange={(e) => set('guardrail_conversational_continuation_policy', e.target.value as 'allow')}
                      >
                        <MenuItem value="allow">{t('agents.types.guardrails.continueAllowed')}</MenuItem>
                      </Select>
                    </FormControl>
                  </>
                )}
              </Box>
            </Box>
          </Box>
        </AccordionDetails>
      </Accordion>
      {/* Data-type contract preview dialog — opened from the icon next to
          the input/output data type select. */}
      <Dialog
        open={previewKind !== null}
        onClose={() => setPreviewKind(null)}
        maxWidth="sm"
        fullWidth
      >
        <DialogTitle>
          {previewKind !== null &&
            t('agents.types.contract.previewTitle', {
              kind: previewKind === 'input'
                ? t('agents.types.contract.inputBoundary')
                : t('agents.types.contract.outputBoundary'),
              name: (previewKind === 'input' ? selectedInputDataType : selectedOutputDataType)?.name ?? '',
              defaultValue: `{{name}} — {{kind}} contract preview`,
            })}
        </DialogTitle>
        <DialogContent dividers>
          {previewKind !== null && (
            <ContractSchemaPreview
              dataType={previewKind === 'input' ? selectedInputDataType : selectedOutputDataType}
              kind={previewKind}
              registry={dataTypes}
              variant="dialog"
            />
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setPreviewKind(null)}>{t('app.close')}</Button>
        </DialogActions>
      </Dialog>
    </Box>
  )
}

