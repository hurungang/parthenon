import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Alert,
  Box,
  Button,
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
import { useQuery } from '@tanstack/react-query'
import apiClient from '../../api/apiClient'
import { DynamicSchemaForm } from '../../components/DynamicSchemaForm'
import type { McpSessionAuthType } from '../../types'

interface McpSession {
  id: string
  name: string
  server_id?: string
  auth_type: McpSessionAuthType
  is_default?: boolean
  is_active?: boolean
}

interface AgentIdentity {
  id: string
  name: string
  realm_username: string | null
}

interface McpTool {
  id: string
  name: string
  original_name: string
  description: string | null
  input_schema: Record<string, any> | null
  server_id: string
  server_kind?: string
}

interface TestMcpToolDialogProps {
  open: boolean
  tool: McpTool | null
  onClose: () => void
}

export function TestMcpToolDialog({ open, tool, onClose }: TestMcpToolDialogProps) {
  const { t } = useTranslation()
  const [selectedSessionId, setSelectedSessionId] = useState<string>('')
  const [selectedAgentSubject, setSelectedAgentSubject] = useState<string>('')
  const [typedInputData, setTypedInputData] = useState<Record<string, any>>({})
  const [rawJsonInput, setRawJsonInput] = useState<string>('{}')
  const [useRawJson, setUseRawJson] = useState(false)
  const [showSchema, setShowSchema] = useState(false)
  const [testResult, setTestResult] = useState<any>(null)
  const [resultOpen, setResultOpen] = useState(false)
  const [testing, setTesting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Extract and format MCP response data
  const formatMcpResponse = (response: any): string => {
    try {
      // MCP protocol wraps data in content array with text field containing JSON string
      if (response?.content?.[0]?.text) {
        const parsedData = JSON.parse(response.content[0].text)
        return JSON.stringify(parsedData, null, 2)
      }
      // Fallback to raw response
      return JSON.stringify(response, null, 2)
    } catch (e) {
      // If parsing fails, return as-is
      return JSON.stringify(response, null, 2)
    }
  }

  const isApiTool = tool?.server_kind === 'api'

  // Fetch sessions for the tool's server (MCP server or API integration)
  const { data: sessions, isLoading: loadingSessions } = useQuery<McpSession[]>({
    queryKey: isApiTool
      ? ['api-integrations', tool?.server_id, 'sessions']
      : ['mcp', 'servers', tool?.server_id, 'sessions'],
    queryFn: async () => {
      const path = isApiTool
        ? `/api-integrations/${tool!.server_id}/sessions`
        : `/mcp/servers/${tool!.server_id}/sessions`
      const { data } = await apiClient.get<McpSession[]>(path)
      return Array.isArray(data) ? data : []
    },
    enabled: open && !!tool,
  })

  // Determine if the server uses passthrough auth (MCP-only; API integrations never do)
  const passthroughSession = isApiTool
    ? null
    : (sessions?.find((s) => s.auth_type === 'passthrough') ?? null)
  const isPassthrough = passthroughSession !== null

  // API sessions default to the designated/sole active session for convenience.
  useEffect(() => {
    if (!open || !isApiTool) return
    const active = (sessions ?? []).filter((s) => s.is_active !== false)
    if (selectedSessionId && active.some((s) => s.id === selectedSessionId)) return
    const preferred =
      active.find((s) => s.is_default) ??
      (active.length === 1 ? active[0] : null) ??
      active[0]
    setSelectedSessionId(preferred?.id ?? '')
  }, [open, isApiTool, sessions, selectedSessionId])

  // Fetch agent identities when the server uses passthrough auth
  const { data: agentIdentities, isLoading: loadingIdentities } = useQuery<AgentIdentity[]>({
    queryKey: ['agents', 'identities'],
    queryFn: async () => {
      const { data } = await apiClient.get<AgentIdentity[]>('/agents/identities')
      return data
    },
    enabled: open && isPassthrough,
  })

  const toggleRawJson = () => {
    if (!useRawJson) {
      setRawJsonInput(JSON.stringify(typedInputData ?? {}, null, 2))
      setUseRawJson(true)
      return
    }
    try {
      const parsed = JSON.parse(rawJsonInput || '{}')
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        setTypedInputData(parsed as Record<string, any>)
      }
    } catch {
      // Keep the last valid form data when the JSON text is incomplete.
    }
    setUseRawJson(false)
  }

  const handleTest = async () => {
    if (!tool) return
    if (!isPassthrough && !selectedSessionId) return

    setTesting(true)
    setError(null)
    setTestResult(null)
    setResultOpen(false)

    try {
      let inputData: Record<string, any>

      if (useRawJson) {
        try {
          inputData = JSON.parse(rawJsonInput)
        } catch (e) {
          const message = t('agents.sessions.invalidJson')
          setError(message)
          setTestResult({ success: false, error: message })
          setResultOpen(true)
          setTesting(false)
          return
        }
      } else {
        inputData = typedInputData
      }

      const payload: Record<string, any> = {
        tool_input: inputData,
      }

      if (isPassthrough && passthroughSession) {
        payload.session_id = passthroughSession.id
        if (selectedAgentSubject) {
          payload.agent_subject = selectedAgentSubject
        }
      } else {
        payload.session_id = selectedSessionId
      }

      const { data } = await apiClient.post(`/mcp/tools/${tool.id}/test`, payload)

      setTestResult(data)
      setResultOpen(true)
    } catch (err: any) {
      const message = err.response?.data?.detail || err.message || 'Test failed'
      setError(message)
      setTestResult({ success: false, error: message })
      setResultOpen(true)
    } finally {
      setTesting(false)
    }
  }

  const handleClose = () => {
    setSelectedSessionId('')
    setSelectedAgentSubject('')
    setTypedInputData({})
    setRawJsonInput('{}')
    setTestResult(null)
    setResultOpen(false)
    setError(null)
    setUseRawJson(false)
    setShowSchema(false)
    onClose()
  }

  const canTest = isPassthrough || !!selectedSessionId

  return (
    <>
      <Dialog open={open} onClose={handleClose} maxWidth="lg" fullWidth>
      <DialogTitle>
        Test Tool: {tool?.name}
      </DialogTitle>

      <DialogContent dividers>
        {error && (
          <Alert severity="error" sx={{ mb: 2 }}>
            {error}
          </Alert>
        )}

        <Box display="flex" flexDirection="column" gap={2}>
          {/* Tool Info */}
          <Box>
            <Typography variant="subtitle2">Tool Information</Typography>
            <Typography variant="body2" color="text.secondary">
              {tool?.description || 'No description available'}
            </Typography>
            <Typography variant="caption" color="text.secondary" sx={{ fontFamily: 'monospace' }}>
              {tool?.original_name}
            </Typography>
          </Box>

          {/* Session / Identity Selection */}
          {isPassthrough ? (
            <Box>
              <Alert severity="info" sx={{ mb: 1 }}>
                {t('mcp.sessions.passthroughInfo')}
              </Alert>
              <FormControl fullWidth>
                <InputLabel>Execute as agent identity</InputLabel>
                <Select
                  value={selectedAgentSubject}
                  onChange={(e) => setSelectedAgentSubject(e.target.value)}
                  label="Execute as agent identity"
                  disabled={loadingIdentities}
                >
                  <MenuItem value="">
                    <em>Current caller (my identity)</em>
                  </MenuItem>
                  {(agentIdentities ?? []).map((identity) => (
                    <MenuItem key={identity.id} value={identity.realm_username ?? identity.id}>
                      {identity.name}
                      {identity.realm_username && (
                        <Typography variant="caption" color="text.secondary" sx={{ ml: 1 }}>
                          ({identity.realm_username})
                        </Typography>
                      )}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            </Box>
          ) : (
            <Box>
              <FormControl fullWidth>
                <InputLabel>
                  {isApiTool ? t('apiIntegrations.test.apiSessionLabel') : 'MCP Session'}
                </InputLabel>
                <Select
                  value={selectedSessionId}
                  onChange={(e) => setSelectedSessionId(e.target.value)}
                  label={isApiTool ? t('apiIntegrations.test.apiSessionLabel') : 'MCP Session'}
                  disabled={loadingSessions}
                >
                  {(sessions ?? [])
                    .filter((session) => !isApiTool || session.is_active !== false)
                    .map((session) => (
                      <MenuItem key={session.id} value={session.id}>
                        {session.name}
                      </MenuItem>
                    ))}
                </Select>
              </FormControl>
              {isApiTool &&
                !loadingSessions &&
                (sessions ?? []).filter((session) => session.is_active !== false).length === 0 && (
                  <Alert severity="info" sx={{ mt: 1 }}>
                    {t('apiIntegrations.test.noSessions')}
                  </Alert>
                )}
            </Box>
          )}

          {/* Input Form */}
          {tool?.input_schema ? (
            <Box>
              <Box display="flex" justifyContent="space-between" alignItems="center" mb={1}>
                <Typography variant="subtitle2">Tool Input</Typography>
                <Box display="flex" gap={0.5}>
                  <Button size="small" onClick={() => setShowSchema((prev) => !prev)}>
                    {t('apiIntegrations.wizard.operations.viewSchema')}
                  </Button>
                  <Button
                    size="small"
                    onClick={toggleRawJson}
                  >
                    {useRawJson ? t('agents.sessions.useFormInput') : t('agents.sessions.useRawJson')}
                  </Button>
                </Box>
              </Box>

              {showSchema && (
                <Box
                  component="pre"
                  sx={{
                    m: 0,
                    mb: 1.5,
                    p: 1,
                    bgcolor: 'action.hover',
                    borderRadius: 1,
                    fontSize: '0.75rem',
                    fontFamily: 'monospace',
                    whiteSpace: 'pre-wrap',
                    wordBreak: 'break-word',
                    maxHeight: 220,
                    overflow: 'auto',
                  }}
                >
                  {JSON.stringify(tool.input_schema, null, 2)}
                </Box>
              )}

              {useRawJson ? (
                <TextField
                  fullWidth
                  multiline
                  rows={8}
                  value={rawJsonInput}
                  onChange={(e) => setRawJsonInput(e.target.value)}
                  placeholder={JSON.stringify(tool.input_schema, null, 2)}
                  sx={{ fontFamily: 'monospace', fontSize: '0.875rem' }}
                />
              ) : (
                <DynamicSchemaForm
                  schema={JSON.stringify(tool.input_schema)}
                  value={typedInputData}
                  onChange={setTypedInputData}
                />
              )}
            </Box>
          ) : (
            <Alert severity="info">No input schema defined for this tool</Alert>
          )}

        </Box>
      </DialogContent>

      <DialogActions>
        <Button onClick={handleClose}>{t('app.close')}</Button>
        <Button
          variant="contained"
          onClick={handleTest}
          disabled={!canTest || testing}
        >
          {testing ? 'Testing...' : 'Test Tool'}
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
          {testResult?.success ? (
            <Box>
              <Alert severity="success" sx={{ mb: 1.5 }}>
                {t('apiIntegrations.test.success')}
              </Alert>
              <TextField
                fullWidth
                multiline
                minRows={10}
                maxRows={24}
                value={formatMcpResponse(testResult.raw_response || testResult.result)}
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
                {testResult?.error || error || '—'}
              </Typography>
            </Alert>
          )}
        </DialogContent>
        <DialogActions>
          <Button variant="contained" onClick={() => setResultOpen(false)}>
            {t('app.close')}
          </Button>
        </DialogActions>
      </Dialog>
    </>
  )
}
