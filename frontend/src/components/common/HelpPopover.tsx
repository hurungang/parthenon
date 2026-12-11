/**
 * HelpPopover — the shared `?` help control for configuration surfaces.
 *
 * Configuration pages keep status, the primary selector/toggle and the primary
 * action inline; the long explanation lives behind this control so the page
 * stays scannable while the information remains one click away.
 *
 * Accessibility:
 * - The trigger is an `IconButton` with an explicit `aria-label` (pass a
 *   translated string) and a `Tooltip`.
 * - The panel is a labelled `dialog` popover: Escape closes it and focus
 *   returns to the trigger (MUI Modal restores focus automatically).
 *
 * All text is supplied by the caller (`t()` strings) — the component never
 * hardcodes user-visible copy.
 */
import { useId, useState, type ReactNode } from 'react'
import { Box, IconButton, Popover, Tooltip, Typography } from '@mui/material'
import HelpOutlineIcon from '@mui/icons-material/HelpOutline'

export interface HelpPopoverProps {
  /** Accessible name for the `?` button; also the default tooltip. */
  ariaLabel: string
  /** Heading shown at the top of the popover. */
  title: string
  /** Explanation body — already-translated strings or nodes. */
  children?: ReactNode
  /** Optional tooltip override (defaults to `ariaLabel`). */
  tooltip?: string
  /** `data-testid` of the button; the panel uses `${testId}-content`. */
  testId?: string
  /** Icon button size. */
  size?: 'small' | 'medium'
}

export function HelpPopover({
  ariaLabel,
  title,
  children,
  tooltip,
  testId = 'help-popover-button',
  size = 'small',
}: HelpPopoverProps) {
  const [anchorEl, setAnchorEl] = useState<HTMLElement | null>(null)
  const open = Boolean(anchorEl)
  const headingId = useId()

  return (
    <>
      <Tooltip title={tooltip ?? ariaLabel}>
        <IconButton
          size={size}
          aria-label={ariaLabel}
          aria-haspopup="dialog"
          aria-expanded={open}
          data-testid={testId}
          onClick={(event) => setAnchorEl(event.currentTarget)}
          sx={{ color: 'text.secondary' }}
        >
          <HelpOutlineIcon fontSize={size === 'small' ? 'small' : 'medium'} />
        </IconButton>
      </Tooltip>
      <Popover
        open={open}
        anchorEl={anchorEl}
        onClose={() => setAnchorEl(null)}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
        transformOrigin={{ vertical: 'top', horizontal: 'right' }}
        slotProps={{ paper: { sx: { p: 2, maxWidth: 440 } } }}
      >
        <Box
          role="dialog"
          aria-labelledby={headingId}
          data-testid={`${testId}-content`}
        >
          <Typography id={headingId} variant="subtitle2" fontWeight={600} gutterBottom>
            {title}
          </Typography>
          <Box
            sx={{
              typography: 'body2',
              color: 'text.secondary',
              '& p': { mt: 0, mb: 1 },
              '& p:last-child': { mb: 0 },
              '& ul': { mt: 0, mb: 1, pl: 2.5 },
              '& ul:last-child': { mb: 0 },
            }}
          >
            {children}
          </Box>
        </Box>
      </Popover>
    </>
  )
}

export default HelpPopover
