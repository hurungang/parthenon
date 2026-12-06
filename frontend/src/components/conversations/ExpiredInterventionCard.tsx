import { Alert, Box, Button, Paper, Stack, Typography } from '@mui/material'
import { useTranslation } from 'react-i18next'
import { ContentRenderer } from '../ContentRenderer'
import type { InterveneRequestMessage } from '../../types'

interface ExpiredInterventionCardProps {
  request: InterveneRequestMessage
  /** ISO expiry timestamp (null when the server did not provide one). */
  expiredAt: string | null
  testId: (suffix: string) => string
  /** Abandon the pending work and return the conversation to idle. */
  onCancelWork: () => void
  /** Ask the assistant to verify state and re-raise a fresh preview. */
  onReevaluate: () => void
}

/**
 * Read-only card for a confirmation whose answerable window elapsed.
 *
 * The action controls and inputs are disabled (the pause can no longer be
 * resumed), but the conversation itself stays actionable: the operator can
 * cancel the pending work or ask the assistant to re-evaluate the situation
 * and raise a fresh approval. Nothing from the expired request was applied, so
 * re-evaluation is always safe.
 */
export function ExpiredInterventionCard({
  request,
  expiredAt,
  testId,
  onCancelWork,
  onReevaluate,
}: ExpiredInterventionCardProps) {
  const { t } = useTranslation()
  const expiredTime = expiredAt ? new Date(expiredAt).toLocaleString() : null

  return (
    <Paper
      variant="outlined"
      data-testid={testId('intervention-expired')}
      data-expired-request-id={request.request_id}
      sx={{
        mt: 1,
        mb: 1.5,
        p: 2,
        borderRadius: 2,
        borderColor: 'divider',
        bgcolor: 'action.hover',
      }}
    >
      <Alert severity="warning" sx={{ mb: 1.5 }}>
        <Typography variant="subtitle2" fontWeight={700}>
          {t('conversations.sessions.intervention.expiredTitle')}
        </Typography>
        <Typography variant="body2">
          {expiredTime
            ? t('conversations.sessions.intervention.expiredBody', { time: expiredTime })
            : t('conversations.sessions.intervention.expiredBodyNoTime')}
        </Typography>
      </Alert>

      {/* The original preview stays visible as read-only evidence, visibly
          disabled because it can no longer be approved. */}
      <Box
        sx={{
          opacity: 0.6,
          pointerEvents: 'none',
          userSelect: 'text',
          overflowX: 'auto',
          mb: 1.5,
        }}
        data-testid={testId('intervention-expired-preview')}
      >
        <ContentRenderer content={request.reason} />
      </Box>

      <Stack direction="row" spacing={1}>
        <Button
          size="small"
          variant="contained"
          data-testid={testId('intervention-expired-reevaluate')}
          onClick={onReevaluate}
        >
          {t('conversations.sessions.intervention.reevaluate')}
        </Button>
        <Button
          size="small"
          variant="outlined"
          color="inherit"
          data-testid={testId('intervention-expired-cancel')}
          onClick={onCancelWork}
        >
          {t('conversations.sessions.intervention.cancelWork')}
        </Button>
      </Stack>
    </Paper>
  )
}
