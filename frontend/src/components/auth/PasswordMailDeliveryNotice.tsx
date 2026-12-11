/**
 * PasswordMailDeliveryNotice — honest rendering of the password-lifecycle mail
 * outcome returned by the reset-redemption and password-change endpoints.
 *
 * The backend reports the real dispatcher outcome (`sent`, `unconfirmed`,
 * `unavailable`, `failed`, `not_attempted`) and never assumes success. This
 * component never upgrades that outcome: a deployment without working email
 * renders the closed state even though the password change itself succeeded.
 */
import { Alert, type AlertColor } from '@mui/material'
import { useTranslation } from 'react-i18next'
import type { PasswordDeliveryOutcome, PasswordMailOutcome } from '../../api/passwordResetApi'

interface PasswordMailDeliveryNoticeProps {
  delivery: PasswordDeliveryOutcome | null | undefined
  testId?: string
}

function severityFor(outcome: PasswordMailOutcome): AlertColor {
  switch (outcome) {
    case 'sent':
      return 'success'
    case 'unconfirmed':
      return 'warning'
    case 'unavailable':
    case 'failed':
      return 'error'
    case 'not_attempted':
      return 'info'
  }
}

export function PasswordMailDeliveryNotice({
  delivery,
  testId = 'password-mail-delivery',
}: PasswordMailDeliveryNoticeProps) {
  const { t } = useTranslation()
  if (!delivery) return null

  return (
    <Alert
      severity={severityFor(delivery.outcome)}
      sx={{ mb: 2, textAlign: 'left' }}
      data-testid={testId}
      data-outcome={delivery.outcome}
    >
      <strong>{t(`passwordReset.delivery.${delivery.outcome}.title`)}</strong>
      <div>{t(`passwordReset.delivery.${delivery.outcome}.body`)}</div>
    </Alert>
  )
}

export default PasswordMailDeliveryNotice
