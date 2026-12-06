import { useState } from 'react'
import {
  Box,
  Button,
  Chip,
  CircularProgress,
  FormControl,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TablePagination,
  TableRow,
  TextField,
  Typography,
} from '@mui/material'
import OpenInNewIcon from '@mui/icons-material/OpenInNew'
import { useTranslation } from 'react-i18next'
import { useQuery } from '@tanstack/react-query'
import apiClient from '../../api/apiClient'
import type {
  AgentJob,
  AgentJobStatus,
  ConversationSession,
} from '../../types'
import PermissionDeniedAlert from '../../components/permissions/PermissionDeniedAlert'
import { useAgentTypes } from '../../hooks/useAgentTypes'
import { usePagination } from '../../hooks/usePagination'
import { AgentExecutionDetailsDialog } from '../../components/agents/AgentExecutionDetailsDialog'

const STATUS_OPTIONS: AgentJobStatus[] = ['queued', 'running', 'waiting_for_human', 'completed', 'failed']

function statusColor(
  status: AgentJobStatus,
): 'default' | 'warning' | 'info' | 'success' | 'error' {
  if (status === 'queued') return 'default'
  if (status === 'running') return 'info'
  if (status === 'waiting_for_human') return 'warning'
  if (status === 'completed') return 'success'
  if (status === 'failed') return 'error'
  return 'warning'
}

interface AgentInstanceDashboardPageProps {
  agentTypeId?: string
}

export function AgentInstanceDashboardPage({ agentTypeId: agentTypeIdProp }: AgentInstanceDashboardPageProps = {}) {
  const { t } = useTranslation()

  const [filterStatus, setFilterStatus] = useState<AgentJobStatus | ''>()
  const [fromDate, setFromDate] = useState('')
  const [toDate, setToDate] = useState('')
  const [filterAgentTypeId, setFilterAgentTypeId] = useState<string>('')
  const [executionDetailsDialogOpen, setExecutionDetailsDialogOpen] = useState(false)
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(null)

  const { data: agentTypes } = useAgentTypes()

  const pag = usePagination()

  // When a prop is supplied (embedded in dialog), use that; otherwise use local state
  const effectiveAgentTypeId = agentTypeIdProp ?? filterAgentTypeId

  // Check if the effective agent type is conversational
  const effectiveAgentType = (agentTypes ?? []).find((at) => at.id === effectiveAgentTypeId)
  const isConversationAgent = effectiveAgentType?.input_type === 'conversation'

  // Fetch conversation sessions when viewing a conversation-type agent
  const { data: convSessions } = useQuery<ConversationSession[]>({
    queryKey: ['conversations', effectiveAgentTypeId],
    queryFn: async () => {
      const { data } = await apiClient.get<ConversationSession[]>(
        `/conversations?agent_type_id=${effectiveAgentTypeId}`,
      )
      return data
    },
    enabled: isConversationAgent && !!effectiveAgentTypeId,
  })

  // Build a Map<agentJobId, sessionTitle> for fast lookup
  const jobToSessionTitle = new Map<string, string | null>(
    (convSessions ?? []).flatMap((s) =>
      s.agent_job_id ? [[s.agent_job_id, s.title]] : [],
    ),
  )

  const queryParams = new URLSearchParams()
  if (filterStatus) queryParams.set('status', filterStatus)
  if (fromDate) queryParams.set('from_date', new Date(fromDate).toISOString())
  if (toDate) queryParams.set('to_date', new Date(toDate).toISOString())
  if (effectiveAgentTypeId) queryParams.set('agent_type_id', effectiveAgentTypeId)
  queryParams.set('limit', String(pag.limit))
  queryParams.set('offset', String(pag.offset))

  const {
    data: sessions,
    isLoading,
    error,
    refetch,
  } = useQuery<AgentJob[]>({
    queryKey: ['agents', 'sessions', 'dashboard', filterStatus, fromDate, toDate, effectiveAgentTypeId, pag.page, pag.rowsPerPage],
    queryFn: async () => {
      const qs = queryParams.toString()
      const { data } = await apiClient.get<AgentJob[]>(`/agents/sessions${qs ? `?${qs}` : ''}`)
      return data
    },
  })

  const handleClearFilters = () => {
    setFilterStatus('')
    setFromDate('')
    setToDate('')
    setFilterAgentTypeId('')
  }

  return (
    <Box>
      <Box display="flex" justifyContent="space-between" alignItems="flex-start" mb={3}>
        <Box>
          <Typography variant="h4" fontWeight={700} mb={0.5}>
            {t('agents.sessions.dashboardTitle')}
          </Typography>
          <Typography variant="body2" color="text.secondary">
            {t('agents.sessions.dashboardSubtitle')}
          </Typography>
        </Box>
        <Button variant="outlined" onClick={() => void refetch()}>
          {t('app.refresh')}
        </Button>
      </Box>

      {/* Filter controls */}
      <Paper sx={{ p: 2, mb: 3 }}>
        <Box display="flex" gap={2} flexWrap="wrap" alignItems="center">
          {/* Agent type filter — hidden when agentTypeId is supplied via prop */}
          {!agentTypeIdProp && (
            <FormControl size="small" sx={{ minWidth: 200 }}>
              <InputLabel>{t('agents.sessions.filterByType')}</InputLabel>
              <Select
                value={filterAgentTypeId}
                label={t('agents.sessions.filterByType')}
                onChange={(e) => setFilterAgentTypeId(e.target.value)}
              >
                <MenuItem value=""><em>{t('agents.sessions.allTypes')}</em></MenuItem>
                {(agentTypes ?? []).map((at) => (
                  <MenuItem key={at.id} value={at.id}>{at.name}</MenuItem>
                ))}
              </Select>
            </FormControl>
          )}

          <FormControl size="small" sx={{ minWidth: 160 }}>
            <InputLabel>{t('agents.sessions.filterStatus')}</InputLabel>
            <Select
              value={filterStatus}
              label={t('agents.sessions.filterStatus')}
              onChange={(e) => setFilterStatus(e.target.value as AgentJobStatus | '')}
            >
              <MenuItem value=""><em>{t('agents.sessions.allStatuses')}</em></MenuItem>
              {STATUS_OPTIONS.map((s) => (
                <MenuItem key={s} value={s}>
                  {t(`agents.sessions.status${s.replace(/^./, (c: string) => c.toUpperCase())}`)}
                </MenuItem>
              ))}
            </Select>
          </FormControl>

          <TextField
            label={t('agents.sessions.filterFrom')}
            type="datetime-local"
            value={fromDate}
            onChange={(e) => setFromDate(e.target.value)}
            size="small"
            InputLabelProps={{ shrink: true }}
          />

          <TextField
            label={t('agents.sessions.filterTo')}
            type="datetime-local"
            value={toDate}
            onChange={(e) => setToDate(e.target.value)}
            size="small"
            InputLabelProps={{ shrink: true }}
          />

          {(filterStatus || fromDate || toDate || filterAgentTypeId) && (
            <Button variant="text" size="small" onClick={handleClearFilters}>
              {t('agents.sessions.clearFilters')}
            </Button>
          )}
        </Box>
      </Paper>

      {error && <PermissionDeniedAlert error={error} fallbackMessage={t('app.error')} />}

      {isLoading ? (
        <Box display="flex" justifyContent="center" pt={4}>
          <CircularProgress />
        </Box>
      ) : sessions && sessions.length === 0 ? (
        <Paper sx={{ p: 4, textAlign: 'center' }}>
          <Typography color="text.secondary">{t('agents.sessions.dashboardEmpty')}</Typography>
        </Paper>
      ) : (
        <Paper>
          <TableContainer>
            <Table>
                  <TableHead>
                    <TableRow>
                      <TableCell>{t('agents.sessions.sessionId')}</TableCell>
                      <TableCell>{t('agents.agentType')}</TableCell>
                      <TableCell>{t('agents.sessions.triggeredBy')}</TableCell>
                      <TableCell>{t('app.status')}</TableCell>
                      <TableCell>{t('agents.sessions.createdAt')}</TableCell>
                      <TableCell>{t('agents.sessions.startedAt')}</TableCell>
                      <TableCell>{t('agents.sessions.completedAt')}</TableCell>
                      {isConversationAgent && <TableCell>{t('conversations.sessions.dashboardColumn')}</TableCell>}
                      <TableCell align="right">{t('app.actions')}</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {(sessions ?? []).map((session) => (
                      <TableRow key={session.id} hover>
                        <TableCell>
                          <Typography variant="body2" fontFamily="monospace" fontSize={12}>
                            {session.id.slice(0, 8)}…
                          </Typography>
                        </TableCell>
                        <TableCell>
                          <Typography variant="body2">
                            {session.agent_type_name ?? session.agent_type_id.slice(0, 8) + '…'}
                          </Typography>
                        </TableCell>
                        <TableCell>
                          <Typography variant="body2">
                            {session.triggered_by_user_name ?? '—'}
                          </Typography>
                        </TableCell>
                    <TableCell>
                      <Box display="flex" gap={0.5} alignItems="center" flexWrap="wrap">
                        <Chip
                          label={t(`agents.sessions.status${session.status.replace(/^./, (c: string) => c.toUpperCase())}`)}
                          color={statusColor(session.status)}
                          size="small"
                        />
                        {session.is_optimization && (
                          <Chip
                            label={t('agents.sessions.optimization')}
                            color="secondary"
                            size="small"
                            variant="outlined"
                            data-testid="session-optimization-chip"
                          />
                        )}
                      </Box>
                    </TableCell>
                    <TableCell>
                      <Typography variant="body2">
                        {new Date(session.created_at).toLocaleString()}
                      </Typography>
                    </TableCell>
                    <TableCell>
                      <Typography variant="body2">
                        {session.started_at ? new Date(session.started_at).toLocaleString() : '—'}
                      </Typography>
                    </TableCell>
                    <TableCell>
                      <Typography variant="body2">
                        {session.completed_at ? new Date(session.completed_at).toLocaleString() : '—'}
                      </Typography>
                    </TableCell>
                    {isConversationAgent && (
                      <TableCell>
                        <Typography variant="body2">
                          {jobToSessionTitle.has(session.id)
                            ? (jobToSessionTitle.get(session.id) ?? '—')
                            : '—'}
                        </Typography>
                      </TableCell>
                    )}
                    <TableCell align="right">
                      <Button
                        size="small"
                        endIcon={<OpenInNewIcon fontSize="small" />}
                        onClick={() => {
                          setSelectedSessionId(session.id)
                          setExecutionDetailsDialogOpen(true)
                        }}
                      >
                        {t('agents.sessions.view')}
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
          <TablePagination
            component="div"
            count={-1}
            page={pag.page}
            onPageChange={pag.onPageChange}
            rowsPerPage={pag.rowsPerPage}
            onRowsPerPageChange={pag.onRowsPerPageChange}
            rowsPerPageOptions={pag.rowsPerPageOptions}
            labelRowsPerPage={t('app.rowsPerPage')}
          />
        </Paper>
      )}

      {/* Agent execution details dialog */}
      {selectedSessionId && (
        <AgentExecutionDetailsDialog
          open={executionDetailsDialogOpen}
          onClose={() => {
            setExecutionDetailsDialogOpen(false)
            setSelectedSessionId(null)
          }}
          sessionId={selectedSessionId}
        />
      )}
    </Box>
  )
}
