import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogContentText,
  DialogTitle,
  IconButton,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TablePagination,
  TableRow,
  Tooltip,
  Typography,
} from '@mui/material'
import AddIcon from '@mui/icons-material/Add'
import EditIcon from '@mui/icons-material/Edit'
import DeleteIcon from '@mui/icons-material/Delete'
import PermissionDeniedAlert from '../../components/permissions/PermissionDeniedAlert'
import { useDataTypes, useDeleteDataType, fetchDataTypeUsage } from '../../hooks/useDataTypes'
import { usePagination } from '../../hooks/usePagination'
import { DataTypeFormDialog } from '../../components/agents/DataTypeFormDialog'
import type { AgentDataType, DataTypeUsageInfo } from '../../types'

/**
 * Data Types admin page — list, create, edit, delete data types.
 * Per row: field count, child-reference count, consumers ("Referenced by") and
 * a legacy marker for definitions the guided editor cannot represent.
 */
export function DataTypesPage() {
  const { t } = useTranslation()
  const pag = usePagination()
  const deleteMutation = useDeleteDataType()

  const { data: dataTypesResponse, isLoading, error } = useDataTypes({
    page: pag.page + 1,
    page_size: pag.rowsPerPage,
  })

  // Form dialog state
  const [formOpen, setFormOpen] = useState(false)
  const [editDataType, setEditDataType] = useState<AgentDataType | null>(null)

  // Delete confirmation state
  const [deleteTarget, setDeleteTarget] = useState<AgentDataType | null>(null)
  const [deleteUsage, setDeleteUsage] = useState<DataTypeUsageInfo | null>(null)
  const [deleteLoading, setDeleteLoading] = useState(false)
  const [deleteError, setDeleteError] = useState<unknown>(null)

  const items = dataTypesResponse?.items ?? []
  const usageMap = dataTypesResponse?.usage ?? {}

  const handleOpenCreate = () => {
    setEditDataType(null)
    setFormOpen(true)
  }

  const handleOpenEdit = (dt: AgentDataType) => {
    setEditDataType(dt)
    setFormOpen(true)
  }

  const handleCloseForm = () => {
    setFormOpen(false)
    setEditDataType(null)
  }

  const handleSaved = async () => {
    // Data is refreshed automatically via React Query cache invalidation
  }

  /** Rendered text for the "Referenced by" cell of one row. */
  const referencedBySummary = (dt: AgentDataType): string => {
    const usage = dt.usage ?? usageMap[dt.id]
    if (!usage) return '—'
    const parts: string[] = []
    const parentNames = usage.parent_data_types.map((p) => p.name)
    if (parentNames.length > 0) parts.push(parentNames.join(', '))
    const agentCount = usage.output_agent_types.length + usage.input_agent_types.length
    if (agentCount > 0) parts.push(t('admin.dataTypes.agentTypesCount', { count: agentCount }))
    if (usage.decision_tools.length > 0)
      parts.push(t('admin.dataTypes.decisionToolsCount', { count: usage.decision_tools.length }))
    return parts.length > 0 ? parts.join(' · ') : '—'
  }

  const handleDeleteClick = async (dt: AgentDataType) => {
    setDeleteTarget(dt)
    setDeleteError(null)
    setDeleteUsage(null)
    try {
      const usage = await fetchDataTypeUsage(dt.id)
      setDeleteUsage(usage)
    } catch {
      // If the usage fetch fails, still allow the flow — the server re-checks.
      setDeleteUsage({
        referencing_agent_types: [],
        output_agent_types: [],
        input_agent_types: [],
        parent_data_types: [],
        decision_tools: [],
        child_references: [],
        total_dependents: 0,
      })
    }
  }

  const handleDeleteConfirm = async () => {
    if (!deleteTarget) return
    try {
      setDeleteError(null)
      setDeleteLoading(true)
      await deleteMutation.mutateAsync(deleteTarget.id)
      setDeleteTarget(null)
      setDeleteUsage(null)
    } catch (err) {
      // A 409 here names the dependents — render it in the dialog.
      setDeleteError(err)
    } finally {
      setDeleteLoading(false)
    }
  }

  const handleCloseDelete = () => {
    setDeleteTarget(null)
    setDeleteUsage(null)
    setDeleteError(null)
  }

  const dependents = deleteUsage
  const isReferenced = (dependents?.total_dependents ?? 0) > 0

  const total = dataTypesResponse?.total ?? items.length

  return (
    <Box>
      {/* Page header */}
      <Box display="flex" justifyContent="space-between" alignItems="center" mb={3}>
        <Typography variant="h4" fontWeight={700}>
          {t('admin.dataTypes.title')}
        </Typography>
        <Button
          variant="contained"
          startIcon={<AddIcon />}
          onClick={handleOpenCreate}
        >
          {t('admin.dataTypes.create')}
        </Button>
      </Box>

      {/* Error state */}
      {error && <PermissionDeniedAlert error={error} fallbackMessage={t('app.error')} />}

      {/* Loading state */}
      {isLoading ? (
        <Box display="flex" justifyContent="center" py={4}>
          <CircularProgress />
        </Box>
      ) : (
        <Box>
          <TableContainer component={Paper}>
            <Table>
              <TableHead>
                <TableRow>
                  <TableCell>{t('admin.dataTypes.name')}</TableCell>
                  <TableCell>{t('admin.dataTypes.slug')}</TableCell>
                  <TableCell>{t('admin.dataTypes.fieldCount')}</TableCell>
                  <TableCell>{t('admin.dataTypes.childrenCount')}</TableCell>
                  <TableCell>{t('admin.dataTypes.referencedByColumn')}</TableCell>
                  <TableCell>{t('app.createdAt')}</TableCell>
                  <TableCell>{t('app.actions')}</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {items.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={7} align="center">
                      {t('app.noData')}
                    </TableCell>
                  </TableRow>
                ) : (
                  items.map((dt) => {
                    const notRepresentable =
                      dt.schema != null && dt.is_guided_representable === false
                    return (
                      <TableRow key={dt.id} data-testid={`data-type-row-${dt.slug}`}>
                        <TableCell>
                          <Typography fontWeight={500}>{dt.name}</Typography>
                          {dt.description && (
                            <Typography variant="body2" color="text.secondary" noWrap sx={{ maxWidth: 300 }}>
                              {dt.description}
                            </Typography>
                          )}
                          {notRepresentable && (
                            <Chip
                              size="small"
                              color="warning"
                              variant="outlined"
                              sx={{ mt: 0.5 }}
                              label={t('admin.dataTypes.legacyMarker')}
                              data-testid={`legacy-marker-${dt.slug}`}
                            />
                          )}
                        </TableCell>
                        <TableCell>
                          <Typography variant="body2" fontFamily="monospace" color="text.secondary">
                            {dt.slug}
                          </Typography>
                        </TableCell>
                        <TableCell>{dt.fields.length}</TableCell>
                        <TableCell data-testid={`children-count-${dt.slug}`}>
                          {dt.child_reference_count ?? 0}
                        </TableCell>
                        <TableCell data-testid={`referenced-by-${dt.slug}`}>
                          {referencedBySummary(dt)}
                        </TableCell>
                        <TableCell>
                          {new Date(dt.created_at).toLocaleString()}
                        </TableCell>
                        <TableCell>
                          <Box display="flex" gap={0.5}>
                            <Tooltip title={t('app.edit')}>
                              <IconButton
                                size="small"
                                onClick={() => handleOpenEdit(dt)}
                              >
                                <EditIcon fontSize="small" />
                              </IconButton>
                            </Tooltip>
                            <Tooltip title={t('app.delete')}>
                              <span>
                                <IconButton
                                  size="small"
                                  color="error"
                                  onClick={() => handleDeleteClick(dt)}
                                >
                                  <DeleteIcon fontSize="small" />
                                </IconButton>
                              </span>
                            </Tooltip>
                          </Box>
                        </TableCell>
                      </TableRow>
                    )
                  })
                )}
              </TableBody>
            </Table>
          </TableContainer>
          <TablePagination
            component="div"
            count={total}
            page={pag.page}
            onPageChange={pag.onPageChange}
            rowsPerPage={pag.rowsPerPage}
            onRowsPerPageChange={pag.onRowsPerPageChange}
            rowsPerPageOptions={pag.rowsPerPageOptions}
            labelRowsPerPage={t('app.rowsPerPage')}
          />
        </Box>
      )}

      {/* Create/Edit Dialog */}
      <DataTypeFormDialog
        open={formOpen}
        editDataType={editDataType}
        onClose={handleCloseForm}
        onSaved={handleSaved}
      />

      {/* Delete Confirmation Dialog with Named Dependents */}
      <Dialog
        open={!!deleteTarget}
        onClose={handleCloseDelete}
        maxWidth="sm"
        fullWidth
      >
        <DialogTitle>{t('admin.dataTypes.confirmDelete')}</DialogTitle>
        <DialogContent>
          {deleteError !== null && (
            <PermissionDeniedAlert error={deleteError} fallbackMessage={t('app.error')} />
          )}

          {isReferenced && dependents ? (
            <Box data-testid="delete-blocked-dependents">
              <Alert severity="warning" sx={{ mb: 2 }}>
                {t('admin.dataTypes.inUse')}
              </Alert>
              {dependents.parent_data_types.length > 0 && (
                <>
                  <DialogContentText sx={{ mb: 0.5 }}>
                    {t('admin.dataTypes.parentDataTypes')}
                  </DialogContentText>
                  <Box component="ul" sx={{ mt: 0, pl: 2, mb: 1 }}>
                    {dependents.parent_data_types.map((p) => (
                      <li key={p.id}>
                        <Typography variant="body2">
                          {p.name} ·{' '}
                          {p.fields
                            .map((f) =>
                              f.is_list
                                ? t('admin.dataTypes.listOfField', { field: f.field_name })
                                : f.field_name,
                            )
                            .join(', ')}
                        </Typography>
                      </li>
                    ))}
                  </Box>
                </>
              )}
              {dependents.output_agent_types.length > 0 && (
                <>
                  <DialogContentText sx={{ mb: 0.5 }}>
                    {t('admin.dataTypes.outputAgentTypes')}
                  </DialogContentText>
                  <Box component="ul" sx={{ mt: 0, pl: 2, mb: 1 }}>
                    {dependents.output_agent_types.map((a) => (
                      <li key={a.id}>
                        <Typography variant="body2">{a.name}</Typography>
                      </li>
                    ))}
                  </Box>
                </>
              )}
              {dependents.input_agent_types.length > 0 && (
                <>
                  <DialogContentText sx={{ mb: 0.5 }}>
                    {t('admin.dataTypes.inputAgentTypes')}
                  </DialogContentText>
                  <Box component="ul" sx={{ mt: 0, pl: 2, mb: 1 }}>
                    {dependents.input_agent_types.map((a) => (
                      <li key={a.id}>
                        <Typography variant="body2">{a.name}</Typography>
                      </li>
                    ))}
                  </Box>
                </>
              )}
              {dependents.decision_tools.length > 0 && (
                <>
                  <DialogContentText sx={{ mb: 0.5 }}>
                    {t('admin.dataTypes.decisionTools')}
                  </DialogContentText>
                  <Box component="ul" sx={{ mt: 0, pl: 2, mb: 1 }}>
                    {dependents.decision_tools.map((d) => (
                      <li key={d.id}>
                        <Typography variant="body2">{d.name}</Typography>
                      </li>
                    ))}
                  </Box>
                </>
              )}
            </Box>
          ) : (
            <DialogContentText>
              {t('admin.dataTypes.confirmDeleteMessage', {
                name: deleteTarget?.name ?? '',
              })}
            </DialogContentText>
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={handleCloseDelete}>{t('app.cancel')}</Button>
          <Button
            variant="contained"
            color="error"
            onClick={handleDeleteConfirm}
            disabled={isReferenced || deleteLoading}
            data-testid="confirm-delete-button"
          >
            {deleteLoading ? t('app.saving') : t('app.delete')}
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  )
}
