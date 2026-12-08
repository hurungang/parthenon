import apiClient from '../api/apiClient'
import type {
  CredentialRequirementServer,
  McpServer,
  McpSession,
  Skill,
} from '../types'

/** One MCP session assigned to an agent role (backend role-session read). */
export interface RoleMcpSessionInfo {
  id: string
  name: string
  server_id: string
  server_name: string
  server_slug?: string | null
}

interface ResolveParams {
  /** Selected role; its assigned sessions are the primary server source. */
  roleId: string | null
  /** Skill ids bound to the agent type (their tools reach servers too). */
  skillIds: string[]
  /** Loaded skill registry (used for tool → server resolution). */
  skills: Skill[]
  /**
   * Persisted read view from the agent-type GET. Used when the form has not
   * changed the identity/role/skills away from the persisted configuration —
   * one GET is enough, with no extra calls.
   */
  knownServers?: CredentialRequirementServer[] | null
}

function mergeServer(
  map: Map<string, CredentialRequirementServer>,
  serverId: string,
  serverName: string,
  serverSlug: string | null | undefined,
  tools: Iterable<string>,
): void {
  const existing = map.get(serverId)
  const toolSet = new Set(existing?.tools ?? [])
  for (const tool of tools) toolSet.add(tool)
  map.set(serverId, {
    server_id: serverId,
    server_name: serverName,
    server_slug: serverSlug ?? null,
    requirement: 'per_identity',
    tools: [...toolSet].sort(),
  })
}

async function fetchServerSessions(serverId: string): Promise<McpSession[]> {
  const { data } = await apiClient.get<McpSession[]>(`/mcp/servers/${serverId}/sessions`)
  return data ?? []
}

async function fetchAllServers(): Promise<McpServer[]> {
  const pageSize = 200
  const collected: McpServer[] = []
  for (let page = 0; page < 10; page += 1) {
    const { data } = await apiClient.get<McpServer[]>('/mcp/servers', {
      params: { limit: pageSize, offset: collected.length },
    })
    const rows = data ?? []
    collected.push(...rows)
    if (rows.length < pageSize) break
  }
  return collected
}

/**
 * Resolves the bound MCP servers whose effective credential requirement is
 * `per_identity` for a candidate (role, skills) binding.
 *
 * No new endpoint: it combines the role's assigned MCP sessions with the
 * server session reads, and the bound skills' tool server references. A
 * provider-backed identity never needs this — callers guard on the identity
 * kind. Advisory only: failures return an empty list rather than blocking the
 * form (the server-side guard remains authoritative on save).
 */
export async function resolvePerIdentityCredentialServers({
  roleId,
  skillIds,
  skills,
  knownServers,
}: ResolveParams): Promise<CredentialRequirementServer[]> {
  if (knownServers && knownServers.length > 0) {
    return knownServers
  }

  const map = new Map<string, CredentialRequirementServer>()
  const boundSkillIds = new Set(skillIds)

  try {
    // ── Role-assigned sessions ───────────────────────────────────────────
    if (roleId) {
      const { data: roleSessions } = await apiClient.get<RoleMcpSessionInfo[]>(
        `/agents/roles/${roleId}/mcp-sessions`,
      )
      const assigned = roleSessions ?? []
      const byServer = new Map<string, RoleMcpSessionInfo[]>()
      for (const session of assigned) {
        const list = byServer.get(session.server_id) ?? []
        list.push(session)
        byServer.set(session.server_id, list)
      }
      for (const [serverId, sessions] of byServer) {
        const assignedIds = new Set(sessions.map((s) => s.id))
        const serverSessions = await fetchServerSessions(serverId)
        const info = sessions[0]
        if (
          serverSessions.some(
            (s) => assignedIds.has(s.id) && s.credential_requirement === 'per_identity',
          )
        ) {
          mergeServer(map, serverId, info.server_name, info.server_slug, [])
        }
      }
    }

    // ── Servers reached through bound skills' tools ──────────────────────
    const skillTools = new Map<string, Set<string>>() // serverKey → tool names
    const skillRefs = new Map<string, { name: string; slug: string | null }>()
    for (const skill of skills) {
      if (!boundSkillIds.has(skill.id)) continue
      for (const tool of skill.tool_bindings ?? []) {
        const slug = tool.server_slug ?? null
        const name = tool.server_name ?? null
        if (!slug && !name) continue // virtual / system tool
        const key = (slug ?? name) as string
        const tools = skillTools.get(key) ?? new Set<string>()
        if (tool.name) tools.add(tool.name)
        skillTools.set(key, tools)
        skillRefs.set(key, { name: name ?? key, slug })
      }
    }
    if (skillTools.size > 0) {
      const servers = await fetchAllServers()
      for (const [key, tools] of skillTools) {
        const ref = skillRefs.get(key)
        const server = servers.find(
          (candidate) =>
            (ref?.slug && candidate.slug === ref.slug) ||
            (ref?.name && candidate.name === ref.name),
        )
        if (!server) continue
        const serverSessions = await fetchServerSessions(server.id)
        if (serverSessions.some((s) => s.credential_requirement === 'per_identity')) {
          mergeServer(map, server.id, server.name, server.slug, tools)
        }
      }
    }
  } catch {
    // Advisory read: the save-time guard is authoritative.
    return []
  }

  return [...map.values()].sort((a, b) =>
    a.server_name.localeCompare(b.server_name),
  )
}
