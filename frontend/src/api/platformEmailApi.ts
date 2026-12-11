/**
 * Platform Email API — typed client for the singleton platform email
 * integration owned by Control Center.
 *
 * Mirrors `backend/app/api/v1/platform/email_integration.py` exactly:
 *
 * - `GET    /platform/settings/email-integration`             → view
 * - `PUT    /platform/settings/email-integration`             → view
 * - `DELETE /platform/settings/email-integration?confirm=true` → view
 * - `POST   /platform/settings/email-integration/test-send`   → test outcome
 * - `GET    /platform/settings/email-integration/deliveries`  → delivery record
 *
 * The view carries **configured indicators only**: there is deliberately no
 * field on any type in this module that can hold a credential value, fragment
 * or length.
 */
import apiClient from './apiClient'

// ── Types ──────────────────────────────────────────────────────────────────

/** The email families the platform already supports for notifications. */
export type PlatformEmailProviderFamily = 'smtp' | 'sendgrid' | 'resend'

/** Derived, never stored: the four-value availability vocabulary. */
export type PlatformEmailAvailability =
  | 'not_configured'
  | 'configured_unverified'
  | 'working'
  | 'failing'

/** Which platform consumer produced a delivery attempt. */
export type PlatformEmailConsumer =
  | 'registration_verification'
  | 'password_reset'
  | 'password_changed'
  | 'test_send'

/** Terminal (or in-flight) state of one platform delivery attempt. */
export type PlatformEmailDeliveryStatus = 'pending' | 'delivered' | 'failed'

/** Typed outcome of one dispatcher attempt. */
export type PlatformEmailDispatchStatus = 'sent' | 'unconfirmed' | 'unavailable' | 'failed'

/** Derived availability plus the facts it is derived from. */
export interface PlatformEmailAvailabilityFacts {
  status: PlatformEmailAvailability
  last_success_at: string | null
  last_failure_at: string | null
  last_failure_reason: string | null
  last_tested_at: string | null
}

/** Integration view — configured indicators only, never a value. */
export interface PlatformEmailIntegrationRead {
  configured: boolean
  enabled: boolean
  provider_family: PlatformEmailProviderFamily | null
  sender_address: string | null
  sender_name: string | null
  /** Non-secret settings, readable for editing. */
  settings: Record<string, string>
  /** Per-secret-key configured flag derived from row presence. */
  secret_configured: Record<string, boolean>
  availability: PlatformEmailAvailabilityFacts
  last_tested_at: string | null
}

/**
 * Create / update / disable input.
 *
 * `credential` is optional on update — omitting it keeps the stored value.
 * A disable-only request may supply just `{ enabled: false }`.
 */
export interface PlatformEmailIntegrationWrite {
  enabled: boolean
  provider_family?: PlatformEmailProviderFamily | null
  sender_address?: string | null
  sender_name?: string | null
  settings?: Record<string, string>
  credential?: string | null
}

/** True send outcome plus the refreshed derived availability. */
export interface PlatformEmailTestSendResult {
  status: PlatformEmailDispatchStatus
  error: string | null
  delivery_id: string | null
  availability: PlatformEmailAvailabilityFacts
}

/** Delivery record row — metadata only (no body, link, token or credential). */
export interface PlatformEmailDelivery {
  id: string
  consumer: PlatformEmailConsumer
  recipient_address: string
  sender_address: string | null
  status: PlatformEmailDeliveryStatus
  error: string | null
  platform_user_id: string | null
  correlation_id: string | null
  created_at: string
  delivered_at: string | null
}

/** Paged delivery record with the applied limit / offset. */
export interface PlatformEmailDeliveryList {
  items: PlatformEmailDelivery[]
  limit: number
  offset: number
}

/** Delivery-record filters (all optional; newest first on the server). */
export interface PlatformEmailDeliveryFilters {
  consumer?: PlatformEmailConsumer
  status?: PlatformEmailDeliveryStatus
  /** ISO datetime lower bound (inclusive). */
  date_from?: string
  /** ISO datetime upper bound (inclusive). */
  date_to?: string
  limit?: number
  offset?: number
}

/**
 * Backend 422 body for an invalid integration payload:
 * `{ detail: { error: 'invalid_platform_email_configuration', fields: {...} } }`.
 */
export interface PlatformEmailFieldErrorDetail {
  error: 'invalid_platform_email_configuration'
  fields: Record<string, string>
}

// ── Client calls ───────────────────────────────────────────────────────────

/** Read the singleton integration view (a not-configured view when absent). */
export async function getPlatformEmailIntegration(): Promise<PlatformEmailIntegrationRead> {
  const resp = await apiClient.get<PlatformEmailIntegrationRead>(
    '/platform/settings/email-integration',
  )
  return resp.data
}

/** Create / update / disable the singleton integration. */
export async function savePlatformEmailIntegration(
  body: PlatformEmailIntegrationWrite,
): Promise<PlatformEmailIntegrationRead> {
  const resp = await apiClient.put<PlatformEmailIntegrationRead>(
    '/platform/settings/email-integration',
    body,
  )
  return resp.data
}

/** Remove the integration (destroys the credential; delivery rows survive). */
export async function removePlatformEmailIntegration(): Promise<PlatformEmailIntegrationRead> {
  const resp = await apiClient.delete<PlatformEmailIntegrationRead>(
    '/platform/settings/email-integration',
    { params: { confirm: true } },
  )
  return resp.data
}

/** Send one real test message to an operator-chosen address. */
export async function sendPlatformEmailTest(
  recipient: string,
): Promise<PlatformEmailTestSendResult> {
  const resp = await apiClient.post<PlatformEmailTestSendResult>(
    '/platform/settings/email-integration/test-send',
    { recipient },
  )
  return resp.data
}

/** Read the platform delivery record, newest first, filtered and paged. */
export async function listPlatformEmailDeliveries(
  filters: PlatformEmailDeliveryFilters = {},
): Promise<PlatformEmailDeliveryList> {
  const resp = await apiClient.get<PlatformEmailDeliveryList>(
    '/platform/settings/email-integration/deliveries',
    { params: filters },
  )
  return resp.data
}

// ── Helpers ────────────────────────────────────────────────────────────────

/** Non-secret setting keys accepted per provider family (mirrors the backend spec). */
export const PLATFORM_EMAIL_PROVIDER_NON_SECRET_KEYS: Record<
  PlatformEmailProviderFamily,
  readonly string[]
> = {
  smtp: ['smtp_host', 'smtp_port', 'smtp_username', 'use_tls'],
  sendgrid: [],
  resend: [],
}

/** The single secret key each provider family reads. */
export const PLATFORM_EMAIL_PROVIDER_SECRET_KEY: Record<PlatformEmailProviderFamily, string> = {
  smtp: 'smtp_password',
  sendgrid: 'api_key',
  resend: 'api_key',
}

/** True when any credential is stored (configured indicator, never a value). */
export function isPlatformEmailCredentialConfigured(
  integration: Pick<PlatformEmailIntegrationRead, 'secret_configured'> | null | undefined,
): boolean {
  if (!integration) return false
  return Object.values(integration.secret_configured ?? {}).some(Boolean)
}

/**
 * Extracts the structured field errors from a failed save (`422`).
 *
 * Returns `null` for any other failure so the standard dialog error handling
 * (permission denial, network failure, …) stays in charge.
 */
export function extractPlatformEmailFieldErrors(
  error: unknown,
): Record<string, string> | null {
  if (!error || typeof error !== 'object') return null
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data
    ?.detail
  if (!detail || typeof detail !== 'object') return null
  const body = detail as Partial<PlatformEmailFieldErrorDetail>
  if (body.error !== 'invalid_platform_email_configuration') return null
  if (!body.fields || typeof body.fields !== 'object') return null
  const fields: Record<string, string> = {}
  for (const [key, value] of Object.entries(body.fields)) {
    if (typeof value === 'string' && value) fields[key] = value
  }
  return fields
}
