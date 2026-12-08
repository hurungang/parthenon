import type { AgentIdentity, AgentIdentityKind } from '../types'

/**
 * Resolves an identity's kind, defaulting a missing/legacy value to
 * `provider_backed` — mirroring the backend read fallback so no identity is
 * ever treated as kind-less on the client.
 */
export function identityKindOf(
  identity: Pick<AgentIdentity, 'identity_kind'> | null | undefined,
): AgentIdentityKind {
  return identity?.identity_kind === 'built_in' ? 'built_in' : 'provider_backed'
}

/** True for a token-free, provider-free built-in identity. */
export function isBuiltInIdentity(
  identity: Pick<AgentIdentity, 'identity_kind'> | null | undefined,
): boolean {
  return identityKindOf(identity) === 'built_in'
}

/** True when the identity can no longer be newly bound to an agent type. */
export function isRetiredIdentity(
  identity: Pick<AgentIdentity, 'status'> | null | undefined,
): boolean {
  return identity?.status === 'deprovisioned'
}
