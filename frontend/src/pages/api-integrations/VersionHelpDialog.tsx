import { useTranslation } from 'react-i18next'
import {
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  IconButton,
  List,
  ListItem,
  ListItemText,
  Typography,
} from '@mui/material'
import CloseIcon from '@mui/icons-material/Close'

export interface VersionHelpDialogProps {
  open: boolean
  onClose: () => void
}

interface HelpItem {
  titleKey: string
  bodyKey: string
}

const HELP_ITEMS: HelpItem[] = [
  {
    titleKey: 'apiIntegrations.catalogue.help.items.versionsTitle',
    bodyKey: 'apiIntegrations.catalogue.help.items.versionsBody',
  },
  {
    titleKey: 'apiIntegrations.catalogue.help.items.curationTitle',
    bodyKey: 'apiIntegrations.catalogue.help.items.curationBody',
  },
  {
    titleKey: 'apiIntegrations.catalogue.help.items.draftTitle',
    bodyKey: 'apiIntegrations.catalogue.help.items.draftBody',
  },
  {
    titleKey: 'apiIntegrations.catalogue.help.items.upgradeTitle',
    bodyKey: 'apiIntegrations.catalogue.help.items.upgradeBody',
  },
  {
    titleKey: 'apiIntegrations.catalogue.help.items.activationTitle',
    bodyKey: 'apiIntegrations.catalogue.help.items.activationBody',
  },
  {
    titleKey: 'apiIntegrations.catalogue.help.items.oneActiveTitle',
    bodyKey: 'apiIntegrations.catalogue.help.items.oneActiveBody',
  },
  {
    titleKey: 'apiIntegrations.catalogue.help.items.rollbackTitle',
    bodyKey: 'apiIntegrations.catalogue.help.items.rollbackBody',
  },
  {
    titleKey: 'apiIntegrations.catalogue.help.items.sessionsTitle',
    bodyKey: 'apiIntegrations.catalogue.help.items.sessionsBody',
  },
  {
    titleKey: 'apiIntegrations.catalogue.help.items.bindingsTitle',
    bodyKey: 'apiIntegrations.catalogue.help.items.bindingsBody',
  },
  {
    titleKey: 'apiIntegrations.catalogue.help.items.changedTitle',
    bodyKey: 'apiIntegrations.catalogue.help.items.changedBody',
  },
]

/**
 * Concise help for versioning, rollback, in-place curation, shared sessions,
 * preserved bindings and what "changed" means. Opened only from help (?) icons.
 */
export function VersionHelpDialog({ open, onClose }: VersionHelpDialogProps) {
  const { t } = useTranslation()

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth>
      <DialogTitle>
        <Box display="flex" justifyContent="space-between" alignItems="flex-start" gap={2}>
          <Box>
            <Typography variant="h6">
              {t('apiIntegrations.catalogue.help.title')}
            </Typography>
            <Typography variant="body2" color="text.secondary">
              {t('apiIntegrations.catalogue.help.subtitle')}
            </Typography>
          </Box>
          <IconButton size="small" aria-label={t('app.close')} onClick={onClose}>
            <CloseIcon />
          </IconButton>
        </Box>
      </DialogTitle>
      <DialogContent dividers>
        <List dense disablePadding>
          {HELP_ITEMS.map((item) => (
            <ListItem key={item.titleKey} alignItems="flex-start" disableGutters>
              <ListItemText
                primary={
                  <Typography variant="subtitle2" component="span" fontWeight={600}>
                    {t(item.titleKey)}
                  </Typography>
                }
                secondary={t(item.bodyKey)}
              />
            </ListItem>
          ))}
        </List>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>{t('apiIntegrations.catalogue.help.close')}</Button>
      </DialogActions>
    </Dialog>
  )
}

export default VersionHelpDialog
