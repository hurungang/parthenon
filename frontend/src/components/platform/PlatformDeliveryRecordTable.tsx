/**
 * PlatformDeliveryRecordTable — the platform email delivery record.
 *
 * One row per attempt (consumer, recipient, outcome, time, failure reason),
 * newest first, filterable by consumer, status and date range with paging.
 * Metadata only: a record never contains a body, link, token or credential.
 *
 * Empty states distinguish "no integration configured" from "no attempts yet";
 * neither claims a message was sent.
 */
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  CircularProgress,
  MenuItem,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from '@mui/material'
import type { ChipProps } from '@mui/material'
import {
  listPlatformEmailDeliveries,
  type PlatformEmailConsumer,
  type PlatformEmailDeliveryFilters,
  type PlatformEmailDeliveryStatus,
} from '../../api/platformEmailApi'

const PAGE_SIZE = 25

const CONSUMERS: PlatformEmailConsumer[] = [
  'registration_verification',
  'password_reset',
  'password_changed',
  'test_send',
]
const DELIVERY_STATUSES: PlatformEmailDeliveryStatus[] = ['pending', 'delivered', 'failed']

const STATUS_COLOR: Record<PlatformEmailDeliveryStatus, ChipProps['color']> = {
  pending: 'warning',
  delivered: 'success',
  failed: 'error',
}

function toIsoBoundary(value: string, endOfDay: boolean): string | undefined {
  if (!value) return undefined
  return `${value}T${endOfDay ? '23:59:59' : '00:00:00'}`
}

interface PlatformDeliveryRecordTableProps {
  /** Whether an integration is currently configured (drives the empty-state copy). */
  configured: boolean
}

export function PlatformDeliveryRecordTable({ configured }: PlatformDeliveryRecordTableProps) {
  const { t } = useTranslation()
  const [consumer, setConsumer] = useState<PlatformEmailConsumer | ''>('')
  const [status, setStatus] = useState<PlatformEmailDeliveryStatus | ''>('')
  const [dateFrom, setDateFrom] = useState('')
  const [dateTo, setDateTo] = useState('')
  const [offset, setOffset] = useState(0)

  const filters: PlatformEmailDeliveryFilters = {
    limit: PAGE_SIZE,
    offset,
  }
  if (consumer) filters.consumer = consumer
  if (status) filters.status = status
  const fromBound = toIsoBoundary(dateFrom, false)
  const toBound = toIsoBoundary(dateTo, true)
  if (fromBound) filters.date_from = fromBound
  if (toBound) filters.date_to = toBound

  const query = useQuery({
    queryKey: ['platform', 'email-integration', 'deliveries', filters],
    queryFn: () => listPlatformEmailDeliveries(filters),
  })

  const items = query.data?.items ?? []
  const page = Math.floor(offset / PAGE_SIZE) + 1

  return (
    <Card>
      <CardContent>
        <Box display="flex" alignItems="flex-start" justifyContent="space-between" gap={2}>
          <Box>
            <Typography variant="h6">{t('platformEmail.deliveries.title')}</Typography>
            <Typography variant="body2" color="text.secondary" maxWidth={640}>
              {t('platformEmail.deliveries.subtitle')}
            </Typography>
          </Box>
          <Button color="inherit" onClick={() => void query.refetch()} disabled={query.isFetching}>
            {t('app.refresh')}
          </Button>
        </Box>

        <Stack direction="row" spacing={1.5} mt={2} sx={{ flexWrap: 'wrap' }} useFlexGap>
          <TextField
            select
            size="small"
            label={t('platformEmail.deliveries.filterConsumer')}
            value={consumer}
            onChange={(e) => {
              setConsumer(e.target.value as PlatformEmailConsumer | '')
              setOffset(0)
            }}
            sx={{ minWidth: 210 }}
          >
            <MenuItem value="">{t('platformEmail.deliveries.all')}</MenuItem>
            {CONSUMERS.map((value) => (
              <MenuItem key={value} value={value}>
                {t(`platformEmail.consumers.${value}`)}
              </MenuItem>
            ))}
          </TextField>
          <TextField
            select
            size="small"
            label={t('platformEmail.deliveries.filterStatus')}
            value={status}
            onChange={(e) => {
              setStatus(e.target.value as PlatformEmailDeliveryStatus | '')
              setOffset(0)
            }}
            sx={{ minWidth: 170 }}
          >
            <MenuItem value="">{t('platformEmail.deliveries.all')}</MenuItem>
            {DELIVERY_STATUSES.map((value) => (
              <MenuItem key={value} value={value}>
                {t(`platformEmail.deliveryStatuses.${value}`)}
              </MenuItem>
            ))}
          </TextField>
          <TextField
            size="small"
            type="date"
            label={t('platformEmail.deliveries.dateFrom')}
            value={dateFrom}
            onChange={(e) => {
              setDateFrom(e.target.value)
              setOffset(0)
            }}
            slotProps={{ inputLabel: { shrink: true } }}
          />
          <TextField
            size="small"
            type="date"
            label={t('platformEmail.deliveries.dateTo')}
            value={dateTo}
            onChange={(e) => {
              setDateTo(e.target.value)
              setOffset(0)
            }}
            slotProps={{ inputLabel: { shrink: true } }}
          />
        </Stack>

        {query.isError && (
          <Alert severity="error" sx={{ mt: 2 }}>
            {t('platformEmail.deliveries.loadError')}
          </Alert>
        )}

        {query.isLoading ? (
          <Box display="flex" justifyContent="center" py={4}>
            <CircularProgress size={24} />
          </Box>
        ) : items.length === 0 ? (
          <Box textAlign="center" py={4}>
            <Typography variant="subtitle1" fontWeight={600}>
              {t('platformEmail.deliveries.emptyTitle')}
            </Typography>
            <Typography variant="body2" color="text.secondary">
              {configured
                ? t('platformEmail.deliveries.emptyConfigured')
                : t('platformEmail.deliveries.emptyNotConfigured')}
            </Typography>
          </Box>
        ) : (
          <TableContainer sx={{ mt: 2 }}>
            <Table size="small">
              <TableHead>
                <TableRow>
                  <TableCell>{t('platformEmail.deliveries.time')}</TableCell>
                  <TableCell>{t('platformEmail.deliveries.consumer')}</TableCell>
                  <TableCell>{t('platformEmail.deliveries.recipient')}</TableCell>
                  <TableCell>{t('platformEmail.deliveries.outcome')}</TableCell>
                  <TableCell>{t('platformEmail.deliveries.failureReason')}</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {items.map((row) => (
                  <TableRow key={row.id} hover>
                    <TableCell sx={{ whiteSpace: 'nowrap' }}>
                      {new Date(row.created_at).toLocaleString()}
                    </TableCell>
                    <TableCell>{t(`platformEmail.consumers.${row.consumer}`)}</TableCell>
                    <TableCell sx={{ fontFamily: 'monospace' }}>{row.recipient_address}</TableCell>
                    <TableCell>
                      <Chip
                        size="small"
                        label={t(`platformEmail.deliveryStatuses.${row.status}`)}
                        color={STATUS_COLOR[row.status]}
                      />
                    </TableCell>
                    <TableCell sx={{ maxWidth: 360 }}>
                      {row.error ? (
                        <Typography variant="caption" sx={{ fontFamily: 'monospace' }}>
                          {row.error}
                        </Typography>
                      ) : (
                        <Typography variant="caption" color="text.secondary">
                          —
                        </Typography>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        )}

        <Box display="flex" alignItems="center" justifyContent="space-between" mt={2}>
          <Typography variant="caption" color="text.secondary">
            {t('platformEmail.deliveries.pageInfo', { page })}
          </Typography>
          <Box display="flex" gap={1}>
            <Button
              size="small"
              variant="outlined"
              disabled={offset === 0 || query.isFetching}
              onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
            >
              {t('platformEmail.deliveries.previous')}
            </Button>
            <Button
              size="small"
              variant="outlined"
              disabled={items.length < PAGE_SIZE || query.isFetching}
              onClick={() => setOffset(offset + PAGE_SIZE)}
            >
              {t('platformEmail.deliveries.next')}
            </Button>
          </Box>
        </Box>

        <Typography variant="caption" color="text.secondary" display="block" mt={1.5}>
          {t('platformEmail.deliveries.footer')}
        </Typography>
      </CardContent>
    </Card>
  )
}

export default PlatformDeliveryRecordTable
