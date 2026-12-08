/**
 * Agent identity API helpers (builtin-agent-identities).
 *
 * Thin typed wrappers over the Control Center identity endpoints so the
 * list/detail/create surfaces share one contract and one place to reason about
 * the kind discriminator. The provider-backed OAuth creation flow is unchanged
 * — it still starts from `GET /agents/identities/oauth/authorize`.
 */
import apiClient from './apiClient'
import type { AgentIdentity, AgentRole, AgentType } from '../types'

/** Create payload for a token-free built-in identity (name only). */
export interface BuiltInIdentityCreateInput {
  name: string
  identity_kind: 'built_in'
}

export const AGENT_IDENTITIES_QUERY_KEY = ['agents', 'identities'] as const
export const TENANT_USAGE_QUERY_KEY = ['tenant', 'usage'] as const

export async function listAgentIdentities(params?: {
  limit?: number
  offset?: number
}): Promise<AgentIdentity[]> {
  const resp = await apiClient.get<AgentIdentity[]>('/agents/identities', { params })
  return resp.data
}

/** Create a provider-free, token-free built-in identity (quota-gated). */
export async function createBuiltInIdentity(
  input: BuiltInIdentityCreateInput,
): Promise<AgentIdentity> {
  const resp = await apiClient.post<AgentIdentity>('/agents/identities', {
    name: input.name,
    identity_kind: input.identity_kind,
  })
  return resp.data
}

/** Move an identity to `deprovisioned` (idempotent; references preserved). */
export async function retireAgentIdentity(identityId: string): Promise<AgentIdentity> {
  const resp = await apiClient.post<AgentIdentity>(
    `/agents/identities/${identityId}/retire`,
  )
  return resp.data
}

/** Delete an identity; refused with 409 while an agent type references it. */
export async function deleteAgentIdentity(identityId: string): Promise<void> {
  await apiClient.delete(`/agents/identities/${identityId}`)
}

/** Roles currently assigned to one identity (shared by both kinds). */
export async function listIdentityRoles(identityId: string): Promise<AgentRole[]> {
  const resp = await apiClient.get<AgentRole[]>(`/agents/identities/${identityId}/roles`)
  return resp.data
}

/** Agent types — used to resolve an identity's linked references client-side. */
export async function listAgentTypesForIdentity(identityId: string): Promise<AgentType[]> {
  const resp = await apiClient.get<AgentType[]>('/agents/types', {
    params: { limit: 500, offset: 0 },
  })
  return resp.data.filter((agentType) => agentType.identity_id === identityId)
}

/**
 * Parses the structured identity-delete conflict detail:
 * `agent_type_id:{uuid}|agent_type_name:{name}|{message}`.
 */
export interface AgentIdentityConflictDetail {
  agentTypeId: string
  agentTypeName: string
  message: string
}

export function parseAgentIdentityConflict(
  detail: unknown,
): AgentIdentityConflictDetail | null {
  if (typeof detail !== 'string') return null
  const match = detail.match(/agent_type_id:([^|]+)\|agent_type_name:([^|]+)\|(.+)/)
  if (!match) return null
  return { agentTypeId: match[1], agentTypeName: match[2], message: match[3] }
}
