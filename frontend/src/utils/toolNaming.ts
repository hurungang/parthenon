/**
 * Canonical tool-name helpers shared by tool pickers and permission UIs.
 *
 * Tool names use the canonical `server____tool` format (four underscores).
 * Reserved server slugs cannot be used for custom MCP servers:
 * - `utility` — built-in utility tools (`utility____save_data`, …)
 * - `decision` — user-defined decision tools (`decision____<name>`)
 */
export const TOOL_SEPARATOR = '____'

export const RESERVED_SERVER_NAMES: readonly string[] = ['utility', 'decision']

export const DECISION_SERVER_SLUG = 'decision'

/**
 * Per-tenant Control Center MCP entity slug (FIX-20261101-014511).
 * A protected integration: only roles granted
 * `integration::control_center:read` see it; `manage` is required to
 * configure anything around it.
 */
export const CONTROL_CENTER_SERVER_SLUG = 'cc'

export function isControlCenterServer(name: string): boolean {
  return name === CONTROL_CENTER_SERVER_SLUG
}

export function buildToolName(server: string, tool: string): string {
  return `${server}${TOOL_SEPARATOR}${tool}`
}

export function isReservedServerName(name: string): boolean {
  return RESERVED_SERVER_NAMES.includes(name)
}

export function canonicalizeToolName(name: string): string {
  if (!name) return name

  if (name === 'save_result' || name === 'send_notification' || name === 'get_recipient_group') {
    return `utility____${name}`
  }

  if (name.includes(TOOL_SEPARATOR)) {
    return name
  }

  if (name.includes('/')) {
    const [server, tool] = name.split('/', 2)
    if (server && tool) {
      return `${server}${TOOL_SEPARATOR}${tool}`
    }
  }

  return name
}
