import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Typography,
} from '@mui/material'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  deleteAgentIdentity,
  listAgentTypesForIdentity,
  parseAgentIdentityConflict,
  type AgentIdentityConflictDetail,
} from '../../api/agentIdentityApi'
import PermissionDeniedAlert from '../permissions/PermissionDeniedAlert'
import { identityKindOf } from '../../utils/agentIdentityUtils'
import { invalidateIdentityAndUsage } from '../../utils/identityQueries'
import type { AgentIdentity, AgentType } from '../../types'

interface AgentIdentityDeleteDialogProps {
  open: boolean
  identity: AgentIdentity | null
  onClose: () => void
  /** Called after a successful delete (row removed, quota slot released). */
  onSaved?: () => Promise<void> | void
  /** Opens the offending agent type so the operator can re-point it. */
  onOpenAgentType?: (agentTypeId: string) => void
}

/**
 * Delete confirmation for an agent identity.
 *
 * Distinguishes the referenced case (blocked — lists the agent types and
 * offers to open them) from the unreferenced case (deletes, frees a built-in
 * quota slot and makes the name reusable). The backend 409 detail is parsed so
 * a race between the pre-check and the delete still surfaces the blocker.
 * Follows the Dialog Error Handling Standard.
 */
export function AgentIdentityDeleteDialog({
  open,
  identity,
  onClose,
  onSaved,
  onOpenAgentType,
}: AgentIdentityDeleteDialogProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [dialogError, setDialogError] = useState<unknown>(null)
  const [conflict, setConflict] = useState<AgentIdentityConflictDetail | null>(null)
  const [deleting, setDeleting] = useState(false)

  const isBuiltIn = identityKindOf(identity) === 'built_in'

  useEffect(() => {
    if (open) {
      setDialogError(null)
      setConflict(null)
      setDeleting(false)
    }
  }, [open])

  // Pre-emptive reference check for built-in identities (server remains
  // authoritative on delete — the 409 detail is still parsed below).
  const { data: linkedAgentTypes, isLoading: linkedLoading } = useQuery<AgentType[]>({
    queryKey: ['agents', 'types', 'linked-to-identity', identity?.id],
    queryFn: () => listAgentTypesForIdentity(identity!.id),
    enabled: open && isBuiltIn && !!identity?.id,
    retry: false,
  })

  const linked = linkedAgentTypes ?? []
  const isBlocked = !!conflict || linked.length > 0

  const handleClose = () => {
    onClose()
    setDialogError(null)
    setConflict(null)
  }

  const handleDelete = async () => {
    if (!identity) return
    try {
      setDeleting(true)
      setDialogError(null)
      await deleteAgentIdentity(identity.id)
      await invalidateIdentityAndUsage(queryClient)
      await onSaved?.()
      handleClose()
    } catch (err) {
      const response = (err as { response?: { status?: number; data?: { detail?: unknown } } })
        ?.response
      if (response?.status === 409) {
        setConflict(parseAgentIdentityConflict(response.data?.detail))
        // Always refresh the reference list — the conflict is authoritative.
        await queryClient.invalidateQueries({
          queryKey: ['agents', 'types', 'linked-to-identity', identity.id],
        })
      } else {
        setDialogError(err)
      }
    } finally {
      setDeleting(false)
    }
  }

  const openAgentType = (agentTypeId: string) => {
    handleClose()
    onOpenAgentType?.(agentTypeId)
  }

  return (
    <Dialog open={open} onClose={handleClose} maxWidth="sm" fullWidth>
      <DialogTitle>
        {t('agents.identities.deleteConfirmTitle')}
        <Typography variant="body2" color="text.secondary" mt={0.5}>
          {t(
            isBuiltIn
              ? 'agents.identities.deleteSubtitleBuiltIn'
              : 'agents.identities.deleteSubtitleProvider',
            { name: identity?.name ?? '' },
          )}
        </Typography>
      </DialogTitle>

      <DialogContent dividers>
        {dialogError != null && (
          <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
        )}

        {isBlocked ? (
          <>
            <Alert severity="error">
              <Typography variant="body2" fontWeight={600} mb={0.5}>
                {t('agents.identities.deleteReferencedTitle', {
                  count: conflict ? 1 : linked.length,
                })}
              </Typography>
              <Typography variant="body2">
                {conflict?.message ?? t('agents.identities.deleteReferencedBody')}
              </Typography>
            </Alert>

            <Box mt={2}>
              {conflict ? (
                <LinkedAgentTypeRow
                  name={conflict.agentTypeName}
                  onOpen={() => openAgentType(conflict.agentTypeId)}
                />
              ) : (
                linked.map((agentType) => (
                  <LinkedAgentTypeRow
                    key={agentType.id}
                    name={agentType.name}
                    onOpen={() => openAgentType(agentType.id)}
                  />
                ))
              )}
            </Box>

            <Typography variant="caption" color="text.secondary" display="block" mt={2}>
              {t('agents.identities.deleteUnlinkedNote')}
            </Typography>
          </>
        ) : (
          <>
            {linkedLoading ? (
              <Box display="flex" justifyContent="center" py={2}>
                <CircularProgress size={20} />
              </Box>
            ) : (
              <Typography variant="body2" sx={{ lineHeight: 1.6 }}>
                {t('agents.identities.deleteConfirm', { name: identity?.name ?? '' })}
              </Typography>
            )}

            <Alert severity={isBuiltIn ? 'info' : 'warning'} sx={{ mt: 2 }}>
              <Typography variant="body2">
                {isBuiltIn
                  ? t('agents.identities.deleteUnreferencedBody')
                  : t('agents.identities.deleteProviderBody', {
                      realm: identity?.realm_name ?? '—',
                    })}
              </Typography>
            </Alert>

            <Typography variant="caption" color="text.secondary" display="block" mt={2}>
              {t('agents.identities.deleteHistoryNote')}
            </Typography>
          </>
        )}
      </DialogContent>

      <DialogActions>
        <Button onClick={handleClose} disabled={deleting}>
          {t('app.cancel')}
        </Button>
        <Button
          color="error"
          variant="contained"
          onClick={handleDelete}
          disabled={deleting || isBlocked || linkedLoading}
          startIcon={deleting ? <CircularProgress size={16} color="inherit" /> : undefined}
        >
          {t('app.delete')}
        </Button>
      </DialogActions>
    </Dialog>
  )
}

function LinkedAgentTypeRow({ name, onOpen }: { name: string; onOpen: () => void }) {
  const { t } = useTranslation()
  return (
    <Box
      display="flex"
      alignItems="center"
      justifyContent="space-between"
      gap={1}
      py={1}
      sx={{ borderBottom: 1, borderColor: 'divider' }}
    >
      <Box>
        <Typography variant="body2" fontWeight={600}>
          {name}
        </Typography>
        <Typography variant="caption" color="text.secondary">
          {t('agents.identities.deleteLinkedItemSub')}
        </Typography>
      </Box>
      <Button size="small" onClick={onOpen}>
        {t('agents.identities.openAgentType')}
      </Button>
    </Box>
  )
}
