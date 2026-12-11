import { Box, Chip, Typography } from '@mui/material'
import { useTranslation } from 'react-i18next'
import { HelpPopover } from '../common/HelpPopover'
import type { SuperAdminStatusResponse } from '../../api/systemConfigApi'

interface SuperAdminConfigSectionProps {
  status: SuperAdminStatusResponse | null
}

export function SuperAdminConfigSection({
  status,
}: SuperAdminConfigSectionProps) {
  const { t } = useTranslation()

  const isEnabled = status?.is_enabled ?? false
  const envControlled = status?.env_controlled ?? false

  return (
    <Box>
      <Box display="flex" alignItems="center" gap={1} mb={2}>
        <Typography variant="h6">{t('systemConfig.superAdmin.title')}</Typography>
        <HelpPopover
          ariaLabel={t('common.help')}
          title={t('systemConfig.superAdmin.title')}
          testId="super-admin-help"
        >
          <Typography component="p" variant="body2">
            {envControlled
              ? t('systemConfig.superAdmin.envControlled')
              : isEnabled
                ? t('systemConfig.superAdmin.enableDescription')
                : t('systemConfig.superAdmin.disabledByEnv', {
                    envVar: 'PARTHENON_SUPER_ADMIN_ENABLED',
                  })}
          </Typography>
        </HelpPopover>
      </Box>

      <Box mb={2} p={2} bgcolor="grey.50" borderRadius={1}>
        <Box display="flex" alignItems="center" gap={1} mb={1}>
          <Typography variant="body2" color="text.secondary">
            {t('systemConfig.superAdmin.statusLabel')}:
          </Typography>
          <Chip
            size="small"
            label={isEnabled ? 'Enabled' : 'Disabled'}
            color={isEnabled ? 'success' : 'error'}
          />
        </Box>
        {!!status && (
          <Typography variant="body2">
            {t('auth.username')}
            {': '}
            <strong>{status.username ?? t('app.noData')}</strong>
          </Typography>
        )}
      </Box>
    </Box>
  )
}
