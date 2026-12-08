/**
 * Outcome threshold selector for decision tools.
 *
 * Confidence runs 0%–100%. The two handles are the CONFIRM and ACT
 * thresholds; the space between them is painted as the outcome the engine
 * will report:
 *
 *   [0 .. confirm)      → escalate
 *   [confirm .. act]    → confirm
 *   [act .. 100]        → act
 *
 * Handles are clamped so confirm ≤ act. Each moving handle keeps its meaning:
 * dragging the confirm handle past the act handle stops at it (and vice
 * versa via the sorted value clamp).
 */
import { Box, Slider, Stack, Typography } from '@mui/material'
import { useTranslation } from 'react-i18next'

export interface OutcomeThresholdSliderProps {
  /** 0..1 — below this the outcome is `escalate`. */
  confirmThreshold: number
  /** 0..1 — at or above this the outcome is `act`. */
  actThreshold: number
  onChange: (confirmThreshold: number, actThreshold: number) => void
  disabled?: boolean
}

const pct = (value: number) => `${Math.round(value * 100)}%`

const BAND_ESCALATE = '#e57373' // error.light
const BAND_CONFIRM = '#ffb74d' // warning.light
const BAND_ACT = '#81c784' // success.light
const THUMB_CONFIRM = '#ef6c00' // warning.dark
const THUMB_ACT = '#2e7d32' // success.dark

export function OutcomeThresholdSlider({
  confirmThreshold,
  actThreshold,
  onChange,
  disabled = false,
}: OutcomeThresholdSliderProps) {
  const { t } = useTranslation()
  const confirm = Math.min(confirmThreshold, actThreshold)
  const act = Math.max(confirmThreshold, actThreshold)
  const confirmPct = confirm * 100
  const actPct = act * 100

  const handleChange = (_event: Event, value: number | number[]) => {
    const [rawConfirm, rawAct] = Array.isArray(value)
      ? value
      : [value, value]
    // Never let the handles cross: confirm ≤ act always.
    const nextConfirm = Math.min(rawConfirm, rawAct)
    const nextAct = Math.max(rawConfirm, rawAct)
    if (nextConfirm === confirmThreshold && nextAct === actThreshold) return
    onChange(nextConfirm, nextAct)
  }

  return (
    <Box>
      <Typography variant="caption" color="text.secondary" display="block">
        {t('decisionTools.confidenceAxis')}
      </Typography>
      <Slider
        value={[confirm, act]}
        min={0}
        max={1}
        step={0.01}
        track={false}
        disabled={disabled}
        onChange={handleChange}
        valueLabelDisplay="auto"
        valueLabelFormat={pct}
        getAriaLabel={(index) =>
          t(
            index === 0
              ? 'decisionTools.confirmThreshold'
              : 'decisionTools.actThreshold',
          )
        }
        getAriaValueText={(value) => pct(value)}
        marks={[
          { value: 0, label: '0%' },
          { value: 1, label: '100%' },
        ]}
        sx={{
          mt: 1,
          '& .MuiSlider-rail': {
            opacity: 1,
            height: 10,
            borderRadius: 1,
            // Three outcome bands painted on the rail itself, so they always
            // line up with the thumbs at any width.
            background: `linear-gradient(to right,
              ${BAND_ESCALATE} 0%,
              ${BAND_ESCALATE} ${confirmPct}%,
              ${BAND_CONFIRM} ${confirmPct}%,
              ${BAND_CONFIRM} ${actPct}%,
              ${BAND_ACT} ${actPct}%,
              ${BAND_ACT} 100%)`,
          },
          '& .MuiSlider-thumb': {
            width: 20,
            height: 20,
            border: '2px solid #fff',
            boxShadow: 2,
          },
          '& .MuiSlider-thumb[data-index="0"]': {
            backgroundColor: THUMB_CONFIRM,
          },
          '& .MuiSlider-thumb[data-index="1"]': {
            backgroundColor: THUMB_ACT,
          },
          '& .MuiSlider-markLabel': { fontSize: '0.75rem' },
        }}
      />

      <Stack
        direction={{ xs: 'column', sm: 'row' }}
        spacing={{ xs: 0.5, sm: 2 }}
        mt={0.5}
        flexWrap="wrap"
      >
        <OutcomeLegend
          color={BAND_ESCALATE}
          label={t('decisionTools.outcomeEscalate')}
          detail={t('decisionTools.outcomeBelow', { value: pct(confirm) })}
        />
        <OutcomeLegend
          color={BAND_CONFIRM}
          label={t('decisionTools.outcomeConfirm')}
          detail={t('decisionTools.outcomeBand', {
            from: pct(confirm),
            to: pct(act),
          })}
        />
        <OutcomeLegend
          color={BAND_ACT}
          label={t('decisionTools.outcomeAct')}
          detail={t('decisionTools.outcomeAtOrAbove', { value: pct(act) })}
        />
      </Stack>
    </Box>
  )
}

function OutcomeLegend({
  color,
  label,
  detail,
}: {
  color: string
  label: string
  detail: string
}) {
  return (
    <Stack direction="row" alignItems="center" spacing={0.75}>
      <Box
        sx={{
          width: 10,
          height: 10,
          borderRadius: '50%',
          backgroundColor: color,
          flexShrink: 0,
        }}
      />
      <Typography variant="caption" color="text.secondary">
        <strong>{label}</strong> · {detail}
      </Typography>
    </Stack>
  )
}
