import type { QueryClient } from '@tanstack/react-query'
import {
  AGENT_IDENTITIES_QUERY_KEY,
  TENANT_USAGE_QUERY_KEY,
} from '../api/agentIdentityApi'

/**
 * Refreshes everything derived from the identity list after a create /
 * update / retire / delete: the list itself (under its `['agents',
 * 'identities', ...]` key family) and the tenant-usage read that drives the
 * built-in quota strip and the pre-emptive limit panel. Keeps counts correct
 * without a page reload.
 */
export async function invalidateIdentityAndUsage(
  queryClient: QueryClient,
): Promise<void> {
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: AGENT_IDENTITIES_QUERY_KEY }),
    queryClient.invalidateQueries({ queryKey: TENANT_USAGE_QUERY_KEY }),
  ])
}
