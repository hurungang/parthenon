/**
 * useVerificationResend — shared resend state for the check-email screen and
 * the blocked sign-in refusal.
 *
 * Owns:
 *  - the in-flight flag (deduplicates repeat clicks — a second click during a
 *    request sends nothing),
 *  - the throttled retry hint/countdown ("try again in Ns"),
 *  - the last **honest** outcome (`sent` / `unconfirmed` / `unavailable`).
 *
 * It holds no verification token and no persistent state: a reload starts
 * fresh and the server remains the throttle authority. It never asserts a send
 * the API did not report — an unavailable deployment never renders as sent.
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  resendEmailVerification,
  type VerificationOutcome,
  type VerificationResendStatus,
} from '../api/verificationApi'

/**
 * Local UX cooldown applied after an acknowledged request so the button cannot
 * be hammered. The server's derived throttle stays authoritative — a click
 * after this elapses may still be answered with `throttled`.
 */
export const VERIFICATION_RESEND_LOCAL_COOLDOWN_SECONDS = 30

/** Fallback hint when the server throttles without a retry hint. */
const THROTTLE_FALLBACK_SECONDS = 60

export interface UseVerificationResendOptions {
  /** The address to resend to (the caller's own). Empty disables the action. */
  email: string
  /** Honest outcome already known from the registration result, if any. */
  initialOutcome?: VerificationOutcome | null
  /** Retry hint already known (from the sign-in refusal), if any. */
  initialRetryAfterSeconds?: number | null
}

export interface UseVerificationResendResult {
  /** Request in flight — repeated clicks are ignored. */
  sending: boolean
  /** Last honest delivery outcome (never inferred). */
  outcome: VerificationOutcome | null
  /** Server acknowledgement status for the last request. */
  status: VerificationResendStatus | null
  /** Deployment-level availability reported by the last response. */
  emailAvailable: boolean | null
  /** Seconds until another request is allowed (0 = allowed now). */
  retryAfterSeconds: number
  /** True while the last request was refused by the server throttle. */
  throttled: boolean
  /** Request failed at the transport/validation layer. */
  error: unknown
  /** Whether the resend action is currently actionable. */
  canResend: boolean
  /** Fire the resend request (no-op while in flight or throttled). */
  resend: () => Promise<void>
  /** Clear the last outcome/error (used when the screen resets). */
  reset: () => void
}

/**
 * @param options.email The address to resend to.
 */
export function useVerificationResend({
  email,
  initialOutcome = null,
  initialRetryAfterSeconds = null,
}: UseVerificationResendOptions): UseVerificationResendResult {
  const [sending, setSending] = useState(false)
  const [outcome, setOutcome] = useState<VerificationOutcome | null>(initialOutcome)
  const [status, setStatus] = useState<VerificationResendStatus | null>(null)
  const [emailAvailable, setEmailAvailable] = useState<boolean | null>(null)
  const [retryAfterSeconds, setRetryAfterSeconds] = useState<number>(
    Math.max(0, initialRetryAfterSeconds ?? 0),
  )
  const [error, setError] = useState<unknown>(null)

  // In-flight guard as a ref: two synchronous clicks in the same tick must
  // never start two requests (state updates are async).
  const inFlightRef = useRef(false)
  // The live address, so the callback never captures a stale value.
  const emailRef = useRef(email)
  emailRef.current = email

  // Reset when the address changes (sign-in refusal → a different account).
  const lastEmailRef = useRef(email)
  useEffect(() => {
    if (lastEmailRef.current === email) return
    lastEmailRef.current = email
    inFlightRef.current = false
    setSending(false)
    setOutcome(initialOutcome)
    setStatus(null)
    setEmailAvailable(null)
    setError(null)
    setRetryAfterSeconds(Math.max(0, initialRetryAfterSeconds ?? 0))
  }, [email, initialOutcome, initialRetryAfterSeconds])

  // Countdown tick (1s). Cleared at zero so nothing keeps running.
  const cooldownActive = retryAfterSeconds > 0
  useEffect(() => {
    if (!cooldownActive) return
    const timer = setInterval(() => {
      setRetryAfterSeconds((current) => (current <= 1 ? 0 : current - 1))
    }, 1000)
    return () => clearInterval(timer)
  }, [cooldownActive])

  const reset = useCallback(() => {
    inFlightRef.current = false
    setSending(false)
    setOutcome(null)
    setStatus(null)
    setEmailAvailable(null)
    setError(null)
    setRetryAfterSeconds(0)
  }, [])

  const resend = useCallback(async () => {
    const address = emailRef.current.trim().toLowerCase()
    if (address === '' || inFlightRef.current || retryAfterSeconds > 0) return
    inFlightRef.current = true
    setSending(true)
    setError(null)
    try {
      const result = await resendEmailVerification(address)
      setStatus(result.status)
      setEmailAvailable(result.email_available)
      // Never upgrade an honest outcome: only what the server reported.
      setOutcome(result.outcome)
      if (result.status === 'throttled') {
        setRetryAfterSeconds(result.retry_after_seconds ?? THROTTLE_FALLBACK_SECONDS)
      } else {
        setRetryAfterSeconds(
          result.retry_after_seconds ?? VERIFICATION_RESEND_LOCAL_COOLDOWN_SECONDS,
        )
      }
    } catch (err) {
      setError(err)
      setStatus(null)
      // A failed request must never look like a send; keep the previous
      // honest outcome untouched.
    } finally {
      inFlightRef.current = false
      setSending(false)
    }
  }, [retryAfterSeconds])

  const canResend = !sending && retryAfterSeconds <= 0 && email.trim() !== ''

  return {
    sending,
    outcome,
    status,
    emailAvailable,
    retryAfterSeconds,
    throttled: status === 'throttled',
    error,
    canResend,
    resend,
    reset,
  }
}

export default useVerificationResend
