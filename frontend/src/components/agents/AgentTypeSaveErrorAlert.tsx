import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Alert, Box, Button, Typography } from '@mui/material'
import WarningAmberIcon from '@mui/icons-material/WarningAmber'
import QuotaBlockedAlert from '../tenant/QuotaBlockedAlert'
import {
  extractCredentialRequirementFailure,
  extractDeprovisionedIdentityFailure,
} from '../../utils/errorUtils'

interface AgentTypeSaveErrorAlertProps {
  error: unknown
  fallbackMessage?: string
}

/**
 * Save-time refusal renderer for agent-type writes.
 *
 * - `credential_requirement_failed` (422) — banner naming the offending
 *   server, its requirement, the affected tools and the available remedies
 *   (select a provider-backed identity / remove the server / connect a
 *   provider).
 * - `identity_deprovisioned` (422) — retired identity selected.
 * - anything else delegates to the shared quota / permission alert so the
 *   standard dialog error handling still applies.
 */
export default function AgentTypeSaveErrorAlert({
  error,
  fallbackMessage,
}: AgentTypeSaveErrorAlertProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()

  const credentialFailure = extractCredentialRequirementFailure(error)
  if (credentialFailure && credentialFailure.errors.length > 0) {
    const first = credentialFailure.errors[0]
    return (
      <Box
        role="alert"
        data-testid="credential-requirement-failure"
        sx={{
          mb: 2,
          p: 2,
          border: 1,
          borderColor: 'error.light',
          borderLeft: 4,
          borderLeftColor: 'error.main',
          borderRadius: 1,
          bgcolor: 'error.50',
        }}
      >
        <Box display="flex" alignItems="flex-start" gap={1.5}>
          <WarningAmberIcon color="error" />
          <Box flex={1} minWidth={0}>
            <Typography
              variant="caption"
              fontWeight={800}
              textTransform="uppercase"
              color="error.dark"
              display="block"
            >
              {t('agents.types.saveRefusalEyebrow')}
            </Typography>
            <Typography variant="subtitle2" fontWeight={700} color="error.dark">
              {t('agents.types.saveRefusalTitle', { server: first.server_name })}
            </Typography>
            <Typography variant="body2" color="error.dark" mt={0.5}>
              {t('agents.types.saveRefusalBody')}
            </Typography>

            <Box component="ul" sx={{ mt: 1, mb: 0, pl: 2.5 }}>
              {credentialFailure.errors.map((failure) => (
                <li key={failure.server_id}>
                  <Typography variant="body2" color="error.dark">
                    {t('agents.types.saveRefusalServerLine', {
                      server: failure.server_name,
                      requirement: t('agents.types.credentialRequirementPerIdentity'),
                    })}
                    {failure.tools.length > 0 &&
                      ` · ${t('agents.types.credentialRequirementTools', {
                        tools: failure.tools.join(', '),
                      })}`}
                  </Typography>
                </li>
              ))}
            </Box>

            <Box display="flex" gap={1} flexWrap="wrap" mt={1.5}>
              <Button
                size="small"
                variant="contained"
                onClick={() => navigate(credentialFailure.provider_route)}
              >
                {t('agents.identities.connectProvider')}
              </Button>
            </Box>
            <Typography variant="caption" color="error.dark" display="block" mt={1}>
              {t('agents.types.saveRefusalRemedy')}
            </Typography>
          </Box>
        </Box>
      </Box>
    )
  }

  const deprovisioned = extractDeprovisionedIdentityFailure(error)
  if (deprovisioned) {
    return (
      <Alert severity="error" sx={{ mb: 2 }} data-testid="identity-deprovisioned-failure">
        <Typography variant="subtitle2" fontWeight={700}>
          {t('agents.types.deprovisionedRefusalTitle')}
        </Typography>
        <Typography variant="body2">
          {t('agents.types.deprovisionedRefusalBody')}
        </Typography>
      </Alert>
    )
  }

  return <QuotaBlockedAlert error={error} fallbackMessage={fallbackMessage} />
}
