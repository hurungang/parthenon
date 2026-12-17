import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Alert,
  Box,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  InputLabel,
  MenuItem,
  Select,
  TextField,
  Typography,
} from '@mui/material'
import { DynamicSchemaForm } from '../../components/DynamicSchemaForm'
import PermissionDeniedAlert from '../../components/permissions/PermissionDeniedAlert'
import { useDialogErrorHandler } from '../../hooks/useDialogErrorHandler'
import {
  useApiIntegrationSessions,
  useTestApiOperation,
} from '../../hooks/useApiIntegrations'
import type { ApiOperation } from '../../types'
import {
  extractErrorText,
  operationDisplayKey,
  operationEffectiveDescription,
} from './apiIntegrationUtils'
import { OperationSchemaPreview } from './ApiOperationsCurationStep'

export interface ApiOperationTestDialogProps {
  open: boolean
  integrationId: string
  versionId: string
  versionNumber?: number | null
  operation: ApiOperation | null
  onClose: () => void
}

function formatResult(payload: Record<string, unknown> | null | undefined): string {
  try {
    return JSON.stringify(payload ?? {}, null, 2)
  } catch {
    return String(payload)
  }
}

/** Try a single API operation using the integration's shared sessions. */
export function ApiOperationTestDialog({
  open,
  integrationId,
  versionId,
  versionNumber,
  operation,
  onClose,
}: ApiOperationTestDialogProps) {
  const { t } = useTranslation()
  const { dialogError, setDialogError } = useDialogErrorHandler()
  const sessionsQuery = useApiIntegrationSessions(open ? integrationId : null)
  const testMutation = useTestApiOperation()

  const [selectedSessionId, setSelectedSessionId] = useState('')
  const [typedInputData, setTypedInputData] = useState<Record<string, unknown>>({})
  const [rawJsonInput, setRawJsonInput] = useState('{}')
  const [useRawJson, setUseRawJson] = useState(false)
  const [inputError, setInputError] = useState<string | null>(null)
  const [result, setResult] = useState<{
    success: boolean
    result?: Record<string, unknown> | null
    error?: string | null
    raw_response?: Record<string, unknown> | null
  } | null>(null)
  const [resultOpen, setResultOpen] = useState(false)

  const sessions = sessionsQuery.data ?? []
  const activeSessions = sessions.filter((session) => session.is_active !== false)
  const description = operation ? operationEffectiveDescription(operation) : null

  useEffect(() => {
    if (!open) return
    setDialogError(null)
    setTypedInputData({})
    setRawJsonInput('{}')
    setUseRawJson(false)
    setInputError(null)
    setResult(null)
    setResultOpen(false)
  }, [open, operation?.operation_key, setDialogError])

  useEffect(() => {
    if (!open) return
    const available = sessions.filter((session) => session.is_active !== false)
    if (selectedSessionId && available.some((session) => session.id === selectedSessionId)) {
      return
    }
    const preferred =
      available.find((session) => session.is_default) ??
      (available.length === 1 ? available[0] : null) ??
      available[0]
    setSelectedSessionId(preferred?.id ?? '')
  }, [open, sessions, selectedSessionId])

  const close = () => {
    setDialogError(null)
    setResult(null)
    setResultOpen(false)
    setInputError(null)
    onClose()
  }

  const handleTest = async () => {
    if (!operation) return
    try {
      setDialogError(null)
      setInputError(null)
      setResult(null)
      let toolInput: Record<string, unknown>
      if (useRawJson) {
        try {
          const parsed = JSON.parse(rawJsonInput)
          if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
            throw new Error('not an object')
          }
          toolInput = parsed as Record<string, unknown>
        } catch {
          setInputError(t('apiIntegrations.test.invalidJson'))
          return
        }
      } else {
        toolInput = typedInputData
      }
      const response = await testMutation.mutateAsync({
        integrationId,
        versionId,
        operationKey: operation.operation_key,
        sessionId: selectedSessionId || null,
        toolInput,
      })
      setResult(response)
      setResultOpen(true)
    } catch (err) {
      setDialogError(err)
      setResult({
        success: false,
        result: null,
        error: extractErrorText(err, t('apiIntegrations.test.errorLabel')),
        raw_response: null,
      })
      setResultOpen(true)
    }
  }

  const operationName = operation
    ? operation.summary || operationDisplayKey(operation)
    : ''
  const displayName = operation?.is_selected ? operation.tool_name : operationName
  const canTest =
    !!operation && !!versionId && !!selectedSessionId && !testMutation.isPending

  const toggleRawJson = () => {
    if (!useRawJson) {
      setRawJsonInput(JSON.stringify(typedInputData ?? {}, null, 2))
      setInputError(null)
      setUseRawJson(true)
      return
    }
    try {
      const parsed = JSON.parse(rawJsonInput || '{}')
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        setTypedInputData(parsed as Record<string, unknown>)
      }
    } catch {
      // Keep the last valid form data when the JSON text is incomplete.
    }
    setInputError(null)
    setUseRawJson(false)
  }

  return (
    <>
      <Dialog open={open} onClose={close} maxWidth="lg" fullWidth>
      <DialogTitle>
        {t('apiIntegrations.test.title', { name: displayName })}
        {operation && (
          <Box display="flex" alignItems="center" gap={1} mt={0.5} flexWrap="wrap">
            <Chip
              label={operation.method.toUpperCase()}
              size="small"
              sx={{ fontFamily: 'monospace', fontWeight: 600 }}
            />
            <Typography variant="body2" component="code">
              {operation.path}
            </Typography>
            {versionNumber != null && (
              <Chip
                size="small"
                variant="outlined"
                label={t('apiIntegrations.test.versionContext', { number: versionNumber })}
              />
            )}
          </Box>
        )}
      </DialogTitle>
      <DialogContent dividers>
        {dialogError != null && (
          <PermissionDeniedAlert error={dialogError} fallbackMessage={t('app.error')} />
        )}
        <Box display="flex" flexDirection="column" gap={2}>
          <Box>
            <Typography variant="subtitle2">
              {t('apiIntegrations.test.toolInformation')}
            </Typography>
            <Typography variant="body2" color="text.secondary">
              {description || t('apiIntegrations.test.descriptionFallback')}
            </Typography>
            {operation?.is_selected && (
              <Typography
                variant="caption"
                color="text.secondary"
                sx={{ fontFamily: 'monospace' }}
              >
                {operation.tool_name}
              </Typography>
            )}
          </Box>

          {operation && <OperationSchemaPreview operation={operation} />}

          <FormControl fullWidth size="small">
            <InputLabel>{t('apiIntegrations.test.apiSessionLabel')}</InputLabel>
            <Select
              value={selectedSessionId}
              onChange={(e) => setSelectedSessionId(String(e.target.value))}
              label={t('apiIntegrations.test.apiSessionLabel')}
              disabled={sessionsQuery.isLoading || activeSessions.length === 0}
            >
              {activeSessions.map((session) => (
                <MenuItem key={session.id} value={session.id}>
                  {session.name}
                  {session.is_default ? ` (${t('apiIntegrations.sessions.defaultLabel')})` : ''}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
          {!sessionsQuery.isLoading && activeSessions.length === 0 && (
            <Alert severity="info">{t('apiIntegrations.test.noSessions')}</Alert>
          )}

          {operation?.input_schema ? (
            <Box>
              <Box display="flex" justifyContent="space-between" alignItems="center" mb={1}>
                <Typography variant="subtitle2">{t('apiIntegrations.test.inputTitle')}</Typography>
                <Button size="small" onClick={toggleRawJson}>
                  {useRawJson
                    ? t('apiIntegrations.test.useFormInput')
                    : t('apiIntegrations.test.useRawJson')}
                </Button>
              </Box>
              {useRawJson ? (
                <TextField
                  fullWidth
                  multiline
                  rows={8}
                  value={rawJsonInput}
                  onChange={(e) => setRawJsonInput(e.target.value)}
                  placeholder={JSON.stringify(operation.input_schema, null, 2)}
                  sx={{ fontFamily: 'monospace', fontSize: '0.875rem' }}
                />
              ) : (
                <DynamicSchemaForm
                  schema={JSON.stringify(operation.input_schema)}
                  value={typedInputData}
                  onChange={setTypedInputData}
                />
              )}
              {inputError && (
                <Alert severity="error" sx={{ mt: 1 }}>
                  {inputError}
                </Alert>
              )}
            </Box>
          ) : (
            <Alert severity="info">{t('apiIntegrations.test.noSchema')}</Alert>
          )}

        </Box>
      </DialogContent>
      <DialogActions>
        <Button onClick={close}>{t('apiIntegrations.test.close')}</Button>
        <Button
          variant="contained"
          onClick={() => void handleTest()}
          disabled={!canTest}
        >
          {testMutation.isPending
            ? t('apiIntegrations.test.running')
            : t('apiIntegrations.test.run')}
        </Button>
      </DialogActions>
      </Dialog>

      <Dialog
        open={resultOpen}
        onClose={() => setResultOpen(false)}
        maxWidth="md"
        fullWidth
      >
        <DialogTitle>{t('apiIntegrations.test.resultTitle')}</DialogTitle>
        <DialogContent dividers>
          {result?.success ? (
            <Box>
              <Alert severity="success" sx={{ mb: 1.5 }}>
                {t('apiIntegrations.test.success')}
              </Alert>
              <TextField
                fullWidth
                multiline
                minRows={10}
                maxRows={24}
                value={formatResult(result.result ?? result.raw_response)}
                InputProps={{ readOnly: true }}
                sx={{ fontFamily: 'monospace', fontSize: '0.875rem' }}
              />
            </Box>
          ) : (
            <Alert severity="error">
              <Typography variant="body2" fontWeight="bold">
                {t('apiIntegrations.test.errorLabel')}:
              </Typography>
              <Typography
                variant="body2"
                sx={{ whiteSpace: 'pre-wrap', fontFamily: 'monospace' }}
              >
                {result?.error || '—'}
              </Typography>
            </Alert>
          )}
        </DialogContent>
        <DialogActions>
          <Button variant="contained" onClick={() => setResultOpen(false)}>
            {t('apiIntegrations.test.close')}
          </Button>
        </DialogActions>
      </Dialog>
    </>
  )
}

export default ApiOperationTestDialog
