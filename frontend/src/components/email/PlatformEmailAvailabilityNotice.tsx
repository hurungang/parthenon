/**
 * PlatformEmailAvailabilityNotice — the one deployment-level availability
 * message shared by every email-dependent visitor surface (registration,
 * sign-in, verification resend, password reset).
 *
 * It is **presentation only**: the availability fact is passed in as a prop;
 * this component performs no fetch and accepts no address, so the message is
 * identical for every visitor and can never vary per account.
 *
 * The healthy states (`configured_unverified`, `working`) are hidden by
 * default because an open deployment has nothing to warn about; pass
 * `showHealthy` to render the positive state too (for example, a confirmation
 * panel that states delivery is proven).
 */
import { Alert, type AlertColor, type SxProps, type Theme } from '@mui/material'
import { useTranslation } from 'react-i18next'
import type { PlatformEmailAvailability } from '../../api/platformEmailApi'

/** Which email-dependent surface is reporting the fact (never who is asking). */
export type PlatformEmailAvailabilityContext =
  | 'registration'
  | 'verification'
  | 'password_reset'
  | 'generic'

interface PlatformEmailAvailabilityNoticeProps {
  /** Derived availability — a deployment-level fact, not an account fact. */
  availability: PlatformEmailAvailability
  /** Surface context; used only for a fixed extra line, never per-visitor copy. */
  context?: PlatformEmailAvailabilityContext
  /** Last provider failure reason shown with the failing state, when known. */
  failureReason?: string | null
  /** Render the positive states too (default: only the closed/unproven states). */
  showHealthy?: boolean
  sx?: SxProps<Theme>
}

const CLOSED_STATES: readonly PlatformEmailAvailability[] = ['not_configured', 'failing']

function severityFor(status: PlatformEmailAvailability): AlertColor {
  switch (status) {
    case 'failing':
      return 'error'
    case 'not_configured':
      return 'warning'
    case 'configured_unverified':
      return 'info'
    case 'working':
      return 'success'
  }
}

export function PlatformEmailAvailabilityNotice({
  availability,
  context = 'generic',
  failureReason,
  showHealthy = false,
  sx,
}: PlatformEmailAvailabilityNoticeProps) {
  const { t } = useTranslation()

  const closed = CLOSED_STATES.includes(availability)
  if (!closed && !showHealthy) return null

  const title = t(`platformEmail.availability.notice.${availability}.title`)
  const body = t(`platformEmail.availability.notice.${availability}.body`)

  return (
    <Alert severity={severityFor(availability)} sx={sx}>
      <strong>{title}</strong>
      <div>{body}</div>
      {availability === 'failing' && failureReason && (
        <div style={{ marginTop: 6, fontFamily: 'monospace' }}>
          {t('platformEmail.availability.notice.failureReason', { reason: failureReason })}
        </div>
      )}
      {context === 'registration' && closed && (
        <div style={{ marginTop: 6 }}>
          {t('platformEmail.availability.notice.registrationClosed')}
        </div>
      )}
    </Alert>
  )
}

export default PlatformEmailAvailabilityNotice
