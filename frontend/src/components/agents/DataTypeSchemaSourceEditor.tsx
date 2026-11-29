import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  InputAdornment,
  List,
  ListItem,
  ListItemText,
  TextField,
  Typography,
} from '@mui/material'
import CheckCircleIcon from '@mui/icons-material/CheckCircle'
import ErrorIcon from '@mui/icons-material/Error'
import ContentCopyIcon from '@mui/icons-material/ContentCopy'
import type { DataTypeProblem } from '../../types'

interface DataTypeSchemaSourceEditorProps {
  /** JSON source text (controlled). */
  value: string
  onChange: (value: string) => void
  /** Invoked by the Validate button; the parent owns the validate mutation. */
  onValidate: () => Promise<void>
  /** Invoked by Apply (only rendered when ``canApply``). */
  onApply: () => void
  /** Whether the last validation succeeded (Apply gate). */
  canApply: boolean
  /** Whether a validation run has completed. */
  validated?: boolean
  validating?: boolean
  /** Whether the current definition is guided-representable. */
  isGuidedRepresentable?: boolean
  /** Field-specific problems from the last validation. */
  problems?: DataTypeProblem[]
  /** Whether the source editor is disabled (e.g. while saving). */
  disabled?: boolean
}

/**
 * Source view of the data-type editor: a paste/copy friendly monospace JSON
 * textarea with a validate-only step and an explicit Apply that loads the
 * validated projection into the guided fields. Never persists on its own.
 */
export function DataTypeSchemaSourceEditor({
  value,
  onChange,
  onValidate,
  onApply,
  canApply,
  validated = false,
  validating = false,
  isGuidedRepresentable = true,
  problems = [],
  disabled = false,
}: DataTypeSchemaSourceEditorProps) {
  const { t } = useTranslation()
  const [copied, setCopied] = useState(false)

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(value)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 2000)
    } catch {
      // Clipboard unavailable — silently ignore.
    }
  }

  const lineCount = value.split('\n').length

  return (
    <Box data-testid="schema-source-editor">
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
        {t('admin.dataTypes.sourceHelper')}
      </Typography>
      <TextField
        label={t('admin.dataTypes.schemaSource')}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        fullWidth
        disabled={disabled}
        multiline
        minRows={8}
        maxRows={20}
        inputProps={{ 'data-testid': 'schema-source-input' }}
        InputProps={{
          sx: { fontFamily: 'monospace', fontSize: 13 },
          endAdornment: (
            <InputAdornment position="end" sx={{ alignSelf: 'flex-start', mt: 1 }}>
              <Button
                size="small"
                startIcon={<ContentCopyIcon />}
                onClick={handleCopy}
                data-testid="schema-source-copy"
              >
                {copied ? t('admin.dataTypes.copied') : t('admin.dataTypes.copy')}
              </Button>
            </InputAdornment>
          ),
        }}
      />
      <Typography variant="caption" color="text.secondary" sx={{ mt: 0.5, display: 'block' }}>
        {t('admin.dataTypes.sourceLines', { count: lineCount })}
      </Typography>

      <Box display="flex" gap={1} alignItems="center" sx={{ mt: 1 }}>
        <Button
          variant="outlined"
          onClick={() => void onValidate()}
          disabled={disabled || validating || value.trim().length === 0}
          data-testid="schema-source-validate"
        >
          {validating ? <CircularProgress size={16} /> : t('admin.dataTypes.validate')}
        </Button>
        <Button
          variant="contained"
          onClick={onApply}
          disabled={disabled || !canApply}
          data-testid="schema-source-apply"
        >
          {t('admin.dataTypes.apply')}
        </Button>
      </Box>

      {validated && problems.length === 0 && (
        <Alert
          severity={isGuidedRepresentable ? 'success' : 'warning'}
          icon={isGuidedRepresentable ? <CheckCircleIcon fontSize="inherit" /> : <ErrorIcon fontSize="inherit" />}
          sx={{ mt: 1 }}
          data-testid="schema-source-result"
        >
          {isGuidedRepresentable
            ? t('admin.dataTypes.sourceValid')
            : t('admin.dataTypes.sourceValidNotRepresentable')}
        </Alert>
      )}

      {problems.length > 0 && (
        <Alert severity="error" sx={{ mt: 1 }} data-testid="schema-source-problems">
          <Typography variant="body2" fontWeight={600}>
            {t('admin.dataTypes.sourceInvalid')}
          </Typography>
          <List dense disablePadding>
            {problems.map((p, i) => (
              <ListItem key={i} disableGutters>
                <ListItemText
                  primary={p.field ? `${p.field}: ${p.message}` : p.message}
                  primaryTypographyProps={{ variant: 'body2', fontFamily: 'monospace' }}
                />
              </ListItem>
            ))}
          </List>
        </Alert>
      )}
    </Box>
  )
}
