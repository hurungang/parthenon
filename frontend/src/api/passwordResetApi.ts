/**
 * Password reset & signed-in password change API.
 *
 * Mirrors the Control Center routes in
 * `backend/app/api/v1/auth_password.py` exactly:
 *
 * - `GET  /auth/password-reset/capability` → public, account-free availability
 * - `POST /auth/password-reset/request`    → public, non-enumerable request
 * - `POST /auth/password-reset/redeem`     → public, single-use redemption
 * - `POST /auth/password/change`           → authenticated, re-mints this session
 *
 * Nothing in this module persists a reset token: the caller holds the raw token
 * in component state/memory only and passes it straight to `redeemPasswordReset`.
 * The request and capability calls carry no token; the change call relies on the
 * shared `apiClient` auth injection.
 */
import apiClient from './apiClient'
import type { PlatformEmailAvailability } from './platformEmailApi'

// ── Capability (public, account-free) ──────────────────────────────────────

/**
 * Deployment-level reset-mail availability.
 *
 * `email_status` is the same derived vocabulary the platform email integration
 * reports; it is never per-address, so it is safe to show every visitor.
 */
export interface PasswordResetCapability {
  email_available: boolean
  email_status: PlatformEmailAvailability
  reset_link_ttl_minutes: number
  unavailable_message: string | null
}

/** Read the public reset-mail availability probe. */
export async function getPasswordResetCapability(): Promise<PasswordResetCapability> {
  const resp = await apiClient.get<PasswordResetCapability>(
    '/auth/password-reset/capability',
  )
  return resp.data
}

/**
 * React Query key for the public reset-mail availability probe.
 *
 * Shared by the sign-in page (reset-mail note) and the forgot-password page so
 * both surfaces read the same deployment-level fact.
 */
export const PASSWORD_RESET_CAPABILITY_QUERY_KEY = [
  'auth',
  'password-reset-capability',
] as const

// ── Request (public, neutral) ──────────────────────────────────────────────

export type PasswordResetRequestStatus = 'acknowledged' | 'use_identity_provider'

export type PasswordResetNextStep = 'check_inbox' | 'use_identity_provider'

/**
 * Neutral reset-request acknowledgement.
 *
 * `acknowledged` is byte-identical for an existing account, an unknown address
 * and a silently account-throttled request. `use_identity_provider` is the one
 * documented disclosure (a federated-only address; no reset row is created).
 */
export interface PasswordResetRequestResult {
  status: PasswordResetRequestStatus
  message: string
  next_step: PasswordResetNextStep
  /** Deployment-level availability (never a per-address send outcome). */
  email_available: boolean
  unavailable_message: string | null
  reset_link_ttl_minutes: number
}

/** Request a reset link. Public; carries no token and no session. */
export async function requestPasswordReset(email: string): Promise<PasswordResetRequestResult> {
  const resp = await apiClient.post<PasswordResetRequestResult>(
    '/auth/password-reset/request',
    { email },
  )
  return resp.data
}

// ── Redemption (public, no session) ────────────────────────────────────────

export type PasswordResetEmailStatus = 'unverified' | 'verified'

/** True lifecycle-mail delivery outcome (never assumed success). */
export type PasswordMailOutcome =
  | 'sent'
  | 'unconfirmed'
  | 'unavailable'
  | 'failed'
  | 'not_attempted'

export interface PasswordDeliveryOutcome {
  outcome: PasswordMailOutcome
  detail: string | null
  delivery_id: string | null
}

/**
 * Redemption success — deliberately carries **no session** and **no token**.
 *
 * The credential-generation bump signs the account out everywhere (including
 * this browser). `email_verification_required` states that an unverified
 * account stays blocked from sign-in until verification — a reset never
 * verifies.
 */
export interface PasswordResetRedeemResult {
  status: 'completed'
  credential_version: number
  email_status: PasswordResetEmailStatus
  email_verification_required: boolean
  next_step: 'sign_in' | 'verify_email'
  message: string
  delivery: PasswordDeliveryOutcome | null
}

/** Redeem a reset token once. Public; issues no session. */
export async function redeemPasswordReset(
  token: string,
  newPassword: string,
): Promise<PasswordResetRedeemResult> {
  const resp = await apiClient.post<PasswordResetRedeemResult>(
    '/auth/password-reset/redeem',
    { token, new_password: newPassword },
  )
  return resp.data
}

// ── Change (authenticated) ────────────────────────────────────────────────

export interface ChangePasswordInput {
  current_password: string
  new_password: string
}

/**
 * Change success — the acting session is re-minted at the new generation.
 *
 * `access_token` replaces the stored token so this device stays signed in while
 * every other device's older-generation token stops validating.
 */
export interface ChangePasswordResult {
  status: 'changed'
  access_token: string
  token_type: 'bearer'
  credential_version: number
  account_wide: boolean
  note: string
  delivery: PasswordDeliveryOutcome | null
  email_status: PasswordResetEmailStatus
  email_verification_required: boolean
}

/** Change the signed-in platform account's password. */
export async function changePassword(input: ChangePasswordInput): Promise<ChangePasswordResult> {
  const resp = await apiClient.post<ChangePasswordResult>('/auth/password/change', input)
  return resp.data
}

// ── Reset-link states & error extraction ──────────────────────────────────

/**
 * Stable machine codes the reset surfaces react to (never the raw message).
 *
 * `reset_link_*` codes are the `410`/`400` redemption refusals; `weak_password`
 * is a `422` that leaves the token usable; `federated_account` is the `409`
 * provider-owned refusal. `invalid_email` / `source_throttled` come from the
 * public request; `invalid_current_password` is the change form's `400`.
 */
export type PasswordApiErrorCode =
  | 'invalid_email'
  | 'source_throttled'
  | 'reset_link_expired'
  | 'reset_link_used'
  | 'reset_link_superseded'
  | 'reset_link_revoked'
  | 'reset_link_invalid'
  | 'weak_password'
  | 'federated_account'
  | 'invalid_current_password'

/** Why a presented reset link cannot open the form. */
export type ResetLinkState = 'expired' | 'used' | 'superseded' | 'revoked' | 'invalid'

/** Structured error body common to every password lifecycle refusal. */
export interface PasswordApiError {
  status: number
  code: PasswordApiErrorCode | string
  message: string
  /** Present on a `429 source_throttled` refusal. */
  retryAfterSeconds: number | null
  /** Present on a `422 weak_password` refusal (field-level reason). */
  reason: string | null
}

/**
 * Extract the structured refusal from a failed password API call.
 *
 * Returns `null` for transport failures and unrecognised bodies so callers can
 * fall back to the generic error copy.
 */
export function extractPasswordApiError(error: unknown): PasswordApiError | null {
  if (!error || typeof error !== 'object') return null
  const response = (error as { response?: { status?: number; data?: { detail?: unknown } } })
    .response
  const status = typeof response?.status === 'number' ? response.status : 0
  const detail = response?.data?.detail
  if (!detail || typeof detail !== 'object') return null
  const body = detail as {
    code?: unknown
    message?: unknown
    retry_after_seconds?: unknown
    reason?: unknown
  }
  if (typeof body.code !== 'string') return null
  return {
    status,
    code: body.code,
    message: typeof body.message === 'string' ? body.message : '',
    retryAfterSeconds:
      typeof body.retry_after_seconds === 'number' ? body.retry_after_seconds : null,
    reason: typeof body.reason === 'string' ? body.reason : null,
  }
}

/**
 * Map a redemption refusal code to the reset-link panel state.
 *
 * Returns `null` for codes that are handled separately (`weak_password`,
 * `federated_account`) so the page never mistakes them for a dead link.
 */
export function resetLinkStateFromErrorCode(code: string): ResetLinkState | null {
  switch (code) {
    case 'reset_link_expired':
      return 'expired'
    case 'reset_link_used':
      return 'used'
    case 'reset_link_superseded':
      return 'superseded'
    case 'reset_link_revoked':
      return 'revoked'
    case 'reset_link_invalid':
      return 'invalid'
    default:
      return null
  }
}
