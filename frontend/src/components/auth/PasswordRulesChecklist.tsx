/**
 * PasswordRulesChecklist — the live password-rule indicators shared by the
 * reset-password and change-password forms.
 *
 * The rule set itself lives in `utils/passwordRules` (a mirror of the backend
 * `validate_password_rules`). This component is presentation only; the server
 * stays authoritative and its refusal is still rendered inline.
 */
import { Box, List, ListItem, ListItemIcon, ListItemText, Typography } from '@mui/material'
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline'
import RadioButtonUncheckedIcon from '@mui/icons-material/RadioButtonUnchecked'
import { useTranslation } from 'react-i18next'
import { evaluatePasswordRules } from '../../utils/passwordRules'

interface PasswordRulesChecklistProps {
  /** The candidate password to evaluate (never stored or sent by this component). */
  password: string
  /** Render the "Password requirements" heading (default: true). */
  showTitle?: boolean
}

export function PasswordRulesChecklist({
  password,
  showTitle = true,
}: PasswordRulesChecklistProps) {
  const { t } = useTranslation()
  const rules = evaluatePasswordRules(password)

  return (
    <Box data-testid="password-rules-checklist">
      {showTitle && (
        <Typography variant="caption" color="text.secondary" component="div" sx={{ mb: 0.5 }}>
          {t('passwordRules.title')}
        </Typography>
      )}
      <List dense disablePadding aria-live="polite">
        {rules.map((rule) => (
          <ListItem key={rule.key} disableGutters sx={{ py: 0 }} data-rule={rule.key}>
            <ListItemIcon sx={{ minWidth: 26 }}>
              {rule.satisfied ? (
                <CheckCircleOutlineIcon color="success" fontSize="small" />
              ) : (
                <RadioButtonUncheckedIcon color="disabled" fontSize="small" />
              )}
            </ListItemIcon>
            <ListItemText
              primary={t(`passwordRules.${rule.key}`)}
              primaryTypographyProps={{
                variant: 'caption',
                color: rule.satisfied ? 'text.primary' : 'text.secondary',
              }}
            />
          </ListItem>
        ))}
      </List>
    </Box>
  )
}

export default PasswordRulesChecklist
