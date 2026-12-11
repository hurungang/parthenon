/**
 * Tenant auth API — public tenant discovery and membership listing for
 * multi-tenant sign-in, account-first registration and platform-password
 * sign-in.  All types mirror backend schemas in app/api/v1/auth_tenant.py.
 */
import apiClient from './apiClient'
import type { TenantDiscovery, TenantMembership } from '../types'
import type { VerificationOutcome } from './verificationApi'

/**
 * Resolve the tenant for the current host (or an explicit slug).
 * Public endpoint — safe to call before authentication.
 * Returns the tenancy switch state with no tenant when multi-tenancy is
 * off, so callers can stay inert.
 */
export async function discoverTenant(slug?: string): Promise<TenantDiscovery> {
  const params = slug ? { slug } : undefined
  const resp = await apiClient.get<TenantDiscovery>('/auth/tenant', { params })
  return resp.data
}

/**
 * List the authenticated caller's active tenant memberships (org picker).
 * Empty when multi-tenancy is off.
 */
export async function getMyTenantMemberships(): Promise<TenantMembership[]> {
  const resp = await apiClient.get<{
    multi_tenancy_enabled: boolean
    items: TenantMembership[]
  }>('/auth/tenant-memberships')
  return resp.data.items
}

/**
 * Storage helpers for the resolved tenant slug (per-tab, sessionStorage —
 * one session = one tenant; never persisted durably).
 */
const TENANT_SLUG_KEY = 'parthenon_tenant_slug'

export function setResolvedTenantSlug(slug: string | null): void {
  if (slug) {
    sessionStorage.setItem(TENANT_SLUG_KEY, slug)
  } else {
    sessionStorage.removeItem(TENANT_SLUG_KEY)
  }
}

export function getResolvedTenantSlug(): string | null {
  return sessionStorage.getItem(TENANT_SLUG_KEY)
}

/**
 * Convenience binding for returning visitors on the workspace-address
 * sign-in flow ("Remember this workspace"): a durable localStorage hint
 * that skips the find-workspace step on the next visit to /login.  Never
 * used for access decisions — the slug is always re-verified through the
 * public discovery endpoint before it is bound to the tab.
 */
const REMEMBERED_TENANT_KEY = 'parthenon_login_tenant'

export function setRememberedTenantSlug(slug: string | null): void {
  if (slug) {
    localStorage.setItem(REMEMBERED_TENANT_KEY, slug)
  } else {
    localStorage.removeItem(REMEMBERED_TENANT_KEY)
  }
}

export function getRememberedTenantSlug(): string | null {
  return localStorage.getItem(REMEMBERED_TENANT_KEY)
}

// ── Self-serve registration & platform-password sign-in (Phase 10) ─────────

export interface RegisterAccountInput {
  email: string
  password: string
  organization_name: string
  slug: string
}

/**
 * True outcome of the post-registration verification send attempt.
 *
 * `sent` = provider accepted; `unconfirmed` = configured but not proven;
 * `unavailable` = no usable integration or a provider failure. It never
 * claims a send that did not happen.
 */
export interface VerificationAttempt {
  outcome: VerificationOutcome
  detail?: string | null
}

/**
 * Verification-required registration result — **no token, no session**.
 *
 * The account, workspace and root membership exist, but the account is
 * `unverified` and cannot sign in until the emailed link is opened. The Web UI
 * routes to the check-email screen using this result; it must never write the
 * auth store or reach onboarding.
 */
export interface RegisterAccountResult {
  tenant_id: string
  name: string
  slug: string
  your_role: 'platform_admin' | 'tenant_admin' | 'member'
  is_root: boolean
  email: string
  email_status: 'unverified'
  verification_required: true
  verification: VerificationAttempt
  next_step: 'check_email'
}

/**
 * PUBLIC account-first registration: creates the platform account, the
 * tenant and the owner's root membership atomically. Returns the
 * verification-required result only — no access token is issued and the
 * caller must NOT sign the user in.
 */
export async function registerAccount(
  input: RegisterAccountInput,
): Promise<RegisterAccountResult> {
  const resp = await apiClient.post<RegisterAccountResult>('/auth/register', input)
  return resp.data
}

export interface LoginPasswordResult {
  access_token: string
  token_type: 'bearer'
  tenant_id: string
  tenant_slug: string
  tenant_name: string
  your_role: 'platform_admin' | 'tenant_admin' | 'member'
}

/** One workspace the account may enter after a multi-membership sign-in. */
export interface WorkspaceOption {
  tenant_id: string
  tenant_slug: string
  tenant_name: string
  your_role: 'platform_admin' | 'tenant_admin' | 'member'
  is_default: boolean
}

/**
 * Multi-membership sign-in result: credentials were correct, but the account
 * belongs to several workspaces. `selection_token` is a short-lived,
 * single-purpose credential — it is exchanged for a tenant-bound session by
 * `selectWorkspace` and must never be used as an API bearer token.
 */
export interface WorkspaceSelectionRequired {
  requires_workspace_selection: true
  selection_token: string
  workspaces: WorkspaceOption[]
}

export type LoginPasswordResponse = LoginPasswordResult | WorkspaceSelectionRequired

/** True when a sign-in result requires the caller to choose a workspace. */
export function isWorkspaceSelectionRequired(
  result: LoginPasswordResponse,
): result is WorkspaceSelectionRequired {
  return (result as WorkspaceSelectionRequired).requires_workspace_selection === true
}

/**
 * PUBLIC sign-in for platform-issued accounts; issues a tenant-bound
 * token validated by the existing tenant-claim machinery.
 *
 * `workspace` is optional: one membership (or a matching explicit workspace)
 * returns the session directly; several memberships return a selection
 * credential instead (never a session).
 */
export async function loginPassword(
  email: string,
  password: string,
  workspace?: string | null,
): Promise<LoginPasswordResponse> {
  const body: { email: string; password: string; workspace?: string } = { email, password }
  if (workspace) body.workspace = workspace
  const resp = await apiClient.post<LoginPasswordResponse>('/auth/login-password', body)
  return resp.data
}

/**
 * Exchange the short-lived selection credential plus a chosen workspace for
 * a tenant-bound session. The backend re-checks membership and tenant status
 * at this point; an expired credential is rejected with 401.
 */
export async function selectWorkspace(
  selectionToken: string,
  workspace: string,
): Promise<LoginPasswordResult> {
  const resp = await apiClient.post<LoginPasswordResult>('/auth/select-workspace', {
    selection_token: selectionToken,
    workspace,
  })
  return resp.data
}

// ── Sign-in admission refusal (`email_not_verified`) ───────────────────────

/**
 * Distinct, actionable sign-in refusal for a correct password on an
 * unverified platform account. Carries **no** session and no token.
 */
export interface EmailNotVerifiedOutcome {
  code: 'email_not_verified'
  message: string
  email: string
  next_step: 'verify_email'
  resend_available: boolean
  retry_after_seconds: number | null
}

/**
 * Extract the structured `email_not_verified` refusal from a failed
 * `loginPassword` call.
 *
 * Returns `null` for every other failure (wrong password, unknown account,
 * workspace denial, network error) so the generic auth failure stays generic
 * and the gate never widens the authentication oracle.
 */
export function getEmailNotVerifiedOutcome(error: unknown): EmailNotVerifiedOutcome | null {
  if (!error || typeof error !== 'object') return null
  const response = (
    error as { response?: { status?: number; data?: { detail?: unknown } } }
  ).response
  if (response?.status !== 403) return null
  const detail = response.data?.detail
  if (!detail || typeof detail !== 'object') return null
  const body = detail as Partial<EmailNotVerifiedOutcome>
  if (body.code !== 'email_not_verified') return null
  if (typeof body.email !== 'string' || body.email === '') return null
  return {
    code: 'email_not_verified',
    message: typeof body.message === 'string' ? body.message : '',
    email: body.email,
    next_step: 'verify_email',
    resend_available: body.resend_available !== false,
    retry_after_seconds:
      typeof body.retry_after_seconds === 'number' ? body.retry_after_seconds : null,
  }
}
