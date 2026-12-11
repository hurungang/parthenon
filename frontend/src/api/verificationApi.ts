/**
 * Email verification & registration-availability API.
 *
 * Mirrors the Control Center routes exactly:
 *
 * - `GET  /auth/registration/availability` → public, account-free readiness
 * - `GET  /auth/verification/status`       → authenticated account status
 * - `POST /auth/verification/resend`       → **public**, throttled, neutral
 * - `POST /auth/verification/confirm`      → **public**, issues no session
 *
 * Nothing in this module stores or returns a session artefact: resend takes
 * the caller's own address (an unverified user has no session) and confirm
 * takes only the presented token. The raw token is never persisted here — the
 * caller keeps it in component state for the single confirmation call.
 *
 * Backend sources:
 *   backend/app/api/v1/auth_tenant.py         (registration availability)
 *   backend/app/api/v1/auth_verification.py   (status / resend / confirm)
 */
import apiClient from './apiClient'
import type { PlatformEmailAvailability } from './platformEmailApi'

// ── Registration availability ──────────────────────────────────────────────

/** The two stable closed-gate reasons (never a free-form message). */
export type RegistrationUnavailableReason = 'not_configured' | 'failing'

/**
 * Public, account-free registration readiness.
 *
 * Identical for every visitor: the derived availability plus whether the
 * registration gate is open (configured, enabled and not failing).
 */
export interface RegistrationAvailability {
  registration_open: boolean
  email_available: boolean
  email_status: PlatformEmailAvailability
  reason: RegistrationUnavailableReason | null
  message: string | null
}

/** Read the deployment-level registration readiness (public). */
export async function getRegistrationAvailability(): Promise<RegistrationAvailability> {
  const resp = await apiClient.get<RegistrationAvailability>('/auth/registration/availability')
  return resp.data
}

/**
 * Backend 503 body when the registration gate is closed:
 * `{ detail: { code: 'registration_unavailable', reason, message } }`.
 */
export interface RegistrationUnavailableDetail {
  code: 'registration_unavailable'
  reason: RegistrationUnavailableReason
  message: string
}

/**
 * Extract the structured closed-gate refusal from a failed registration call.
 * Returns `null` for every other failure so the ordinary error handling stays
 * in charge.
 */
export function getRegistrationUnavailableDetail(
  error: unknown,
): RegistrationUnavailableDetail | null {
  if (!error || typeof error !== 'object') return null
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data
    ?.detail
  if (!detail || typeof detail !== 'object') return null
  const body = detail as Partial<RegistrationUnavailableDetail>
  if (body.code !== 'registration_unavailable') return null
  const reason: RegistrationUnavailableReason =
    body.reason === 'failing' ? 'failing' : 'not_configured'
  return {
    code: 'registration_unavailable',
    reason,
    message: typeof body.message === 'string' ? body.message : '',
  }
}

// ── Verification status (authenticated) ────────────────────────────────────

/**
 * `provider_owned` is reported for federated accounts: their address is the
 * identity provider's responsibility and there is no actionable resend.
 */
export type VerificationEmailStatus = 'unverified' | 'verified' | 'provider_owned'

/** Live facts about the signed-in account's verification state. */
export interface EmailVerificationStatus {
  provider_owned: boolean
  email: string | null
  email_status: VerificationEmailStatus
  email_verified_at: string | null
  verification_required: boolean
  has_pending_request: boolean
  resend_available: boolean
  retry_after_seconds: number | null
}

/** Read the signed-in account's verification status (authenticated). */
export async function getEmailVerificationStatus(): Promise<EmailVerificationStatus> {
  const resp = await apiClient.get<EmailVerificationStatus>('/auth/verification/status')
  return resp.data
}

// ── Resend (public, throttled, neutral) ─────────────────────────────────────

/** Honest, deployment-level delivery outcome (never a per-address "sent"). */
export type VerificationOutcome = 'sent' | 'unconfirmed' | 'unavailable'

export type VerificationResendStatus = 'acknowledged' | 'throttled'

/**
 * Neutral public-resend acknowledgement.
 *
 * `outcome` is deliberately deployment-level so it can never disclose whether
 * an account exists; `status` reports whether the request was accepted or
 * refused by the derived throttle.
 */
export interface VerificationResendResult {
  status: VerificationResendStatus
  message: string
  email_available: boolean
  email_status: PlatformEmailAvailability
  outcome: Exclude<VerificationOutcome, 'sent'>
  retry_after_seconds: number | null
  next_step: 'check_inbox'
}

/**
 * Request a new verification email for the caller's own address.
 *
 * Public — an unverified user has no session. Never creates a second account
 * or workspace and never invalidates the existing one.
 */
export async function resendEmailVerification(email: string): Promise<VerificationResendResult> {
  const resp = await apiClient.post<VerificationResendResult>('/auth/verification/resend', {
    email,
  })
  return resp.data
}

// ── Confirm (public, no session) ───────────────────────────────────────────

/** Why a presented verification token is (or is not) redeemable. */
export type VerificationTokenState =
  | 'verified'
  | 'already_verified'
  | 'expired'
  | 'consumed'
  | 'superseded'
  | 'revoked'
  | 'unknown'

export type VerificationConfirmNextStep = 'sign_in' | 'request_new_link'

/**
 * Verification result — deliberately carries **no session** or token. A
 * successful redemption only tells the page to direct the user to sign in.
 */
export interface VerificationConfirmResult {
  status: VerificationTokenState
  message: string
  email_status: 'unverified' | 'verified' | null
  email_verification_required: boolean
  next_step: VerificationConfirmNextStep
  /** Workspace carried by the link (or derived from the account) when known. */
  workspace_slug?: string | null
  workspace_name?: string | null
}

/** Redeem a verification token once (public, issues no session). */
export async function confirmEmailVerification(
  token: string,
): Promise<VerificationConfirmResult> {
  const resp = await apiClient.post<VerificationConfirmResult>('/auth/verification/confirm', {
    token,
  })
  return resp.data
}

// ── Helpers ────────────────────────────────────────────────────────────────

/** True when the token state admits the account (nothing further to do). */
export function isVerificationAdmitted(status: VerificationTokenState): boolean {
  return status === 'verified' || status === 'already_verified'
}

/** True when the token was refused and a new link is the route forward. */
export function isVerificationRefusal(status: VerificationTokenState): boolean {
  return !isVerificationAdmitted(status)
}
