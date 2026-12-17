import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { HelpPopover } from '../common/HelpPopover'
import {
  Alert,
  Box,
  Button,
  Checkbox,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  IconButton,
  InputLabel,
  MenuItem,
  Select,
  Stack,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material'
import Autocomplete from '@mui/material/Autocomplete'
import CloseIcon from '@mui/icons-material/Close'
import ExpandMoreIcon from '@mui/icons-material/ExpandMore'
import ExpandLessIcon from '@mui/icons-material/ExpandLess'
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined'
import LockIcon from '@mui/icons-material/Lock'
import {
  TOOL_PICKER_PAGE_SIZE,
  buildToolPickerGroups,
  filterToolPickerGroups,
  paginateToolPickerRows,
  toggleGroupSelection,
  type ToolPickerGroup,
  type ToolPickerTool,
} from './skillToolPickerModel'

function kindLabel(t: (key: string) => string, kind: ToolPickerGroup['kind']): string {
  if (kind === 'api') return t('skills.editor.picker.kindApi')
  if (kind === 'system') return t('skills.editor.picker.kindSystem')
  return t('skills.editor.picker.kindMcp')
}

function kindColor(kind: ToolPickerGroup['kind']): 'primary' | 'info' | 'default' {
  if (kind === 'api') return 'primary'
  if (kind === 'system') return 'info'
  return 'default'
}

export interface ToolPickerGroupHeaderProps {
  group: ToolPickerGroup
  selectedIds: ReadonlySet<string>
  collapsed: boolean
  continued: boolean
  onToggleCollapse: () => void
  onSelectAll: () => void
  onClear: () => void
}

export function ToolPickerGroupHeader({
  group,
  selectedIds,
  collapsed,
  continued,
  onToggleCollapse,
  onSelectAll,
  onClear,
}: ToolPickerGroupHeaderProps) {
  const { t } = useTranslation()
  const totalCount = group.tools.length
  const selectedCount = group.tools.filter((tool) => selectedIds.has(tool.id)).length
  const selectableTools = group.tools.filter((tool) => tool.available && !tool.readOnly)
  const allSelected =
    selectableTools.length > 0 && selectableTools.every((tool) => selectedIds.has(tool.id))
  const anySelectableSelected = selectableTools.some((tool) => selectedIds.has(tool.id))

  return (
    <Box
      display="flex"
      alignItems="center"
      gap={1}
      flexWrap="wrap"
      px={1}
      py={0.75}
      bgcolor="action.hover"
      borderBottom="1px solid"
      borderColor="divider"
    >
      <IconButton
        size="small"
        aria-label={collapsed ? t('skills.editor.picker.expand') : t('skills.editor.picker.collapse')}
        onClick={onToggleCollapse}
      >
        {collapsed ? <ExpandMoreIcon fontSize="small" /> : <ExpandLessIcon fontSize="small" />}
      </IconButton>
      <Chip
        label={kindLabel(t, group.kind)}
        color={kindColor(group.kind)}
        size="small"
        variant="outlined"
      />
      <Typography variant="body2" fontWeight={600}>
        {group.name}
      </Typography>
      <Typography variant="caption" color="text.secondary" component="code">
        {group.slug}
      </Typography>
      {continued && (
        <Typography variant="caption" color="text.secondary">
          {t('skills.editor.picker.continued')}
        </Typography>
      )}
      <Chip
        label={
          group.active
            ? t('skills.editor.picker.active')
            : t('skills.editor.picker.inactive')
        }
        color={group.active ? 'success' : 'default'}
        size="small"
      />
      <Typography variant="caption" color="text.secondary">
        {t('skills.editor.picker.groupCount', {
          selected: selectedCount,
          total: totalCount,
        })}
      </Typography>
      <Box ml="auto" display="flex" alignItems="center" gap={0.5}>
        <Button
          size="small"
          disabled={allSelected || selectableTools.length === 0}
          onClick={onSelectAll}
        >
          {t('skills.editor.picker.selectAll', { count: totalCount })}
        </Button>
        <Button size="small" disabled={!anySelectableSelected} onClick={onClear}>
          {t('skills.editor.picker.clear')}
        </Button>
      </Box>
    </Box>
  )
}

export interface ToolPickerToolRowProps {
  tool: ToolPickerTool
  selected: boolean
  descriptionOpen: boolean
  onToggle: () => void
  onToggleDescription: () => void
}

export function ToolPickerToolRow({
  tool,
  selected,
  descriptionOpen,
  onToggle,
  onToggleDescription,
}: ToolPickerToolRowProps) {
  const { t } = useTranslation()
  const description = tool.description?.trim() ?? ''
  const hasDescription = description.length > 0
  const showUnavailable = !tool.available && !tool.readOnlyCc
  const disabled = tool.readOnly || !tool.available

  return (
    <Box
      display="flex"
      alignItems="flex-start"
      gap={1}
      px={1}
      py={0.5}
      borderBottom="1px solid"
      borderColor="divider"
      data-tool-id={tool.id}
    >
      <Checkbox
        size="small"
        checked={selected}
        disabled={disabled}
        onChange={onToggle}
        slotProps={{ input: { 'aria-label': tool.name } }}
      />
      <Box flex={1} minWidth={0} py={0.25}>
        <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
          <Typography variant="body2" component="code" sx={{ wordBreak: 'break-all' }}>
            {tool.name}
          </Typography>
          {showUnavailable && (
            <Chip
              label={t('skills.editor.picker.unavailable')}
              size="small"
              color="warning"
              variant="outlined"
            />
          )}
          {tool.readOnlyCc && (
            <Tooltip title={t('skills.editor.referencedToolReadOnlyNote')}>
              <LockIcon fontSize="small" color="disabled" aria-label={t('skills.editor.picker.readOnly')} />
            </Tooltip>
          )}
          {tool.readOnly && !tool.readOnlyCc && (
            <Tooltip title={t('skills.editor.picker.unavailableNote')}>
              <LockIcon fontSize="small" color="disabled" aria-label={t('skills.editor.picker.readOnly')} />
            </Tooltip>
          )}
          {hasDescription && (
            <Tooltip
              title={
                descriptionOpen
                  ? t('skills.editor.picker.hideDescription')
                  : t('skills.editor.picker.showDescription')
              }
            >
              <IconButton
                size="small"
                data-testid={`skill-tool-help-${tool.id}`}
                aria-label={
                  descriptionOpen
                    ? t('skills.editor.picker.hideDescription')
                    : t('skills.editor.picker.showDescription')
                }
                onClick={onToggleDescription}
              >
                <InfoOutlinedIcon fontSize="small" />
              </IconButton>
            </Tooltip>
          )}
        </Stack>
        {descriptionOpen && hasDescription && (
          <Typography
            variant="body2"
            color="text.secondary"
            sx={{ mt: 0.5, whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}
          >
            {description}
          </Typography>
        )}
      </Box>
    </Box>
  )
}

export interface SkillToolPickerDialogProps {
  open: boolean
  tools: ToolPickerTool[]
  selectedIds: string[]
  onSelectedIdsChange: (ids: string[]) => void
  onConfirm: () => void
  onCancel: () => void
  loading?: boolean
  generateAfterSelect?: boolean
  hasReferencedCcTool?: boolean
}

export function SkillToolPickerDialog({
  open,
  tools,
  selectedIds,
  onSelectedIdsChange,
  onConfirm,
  onCancel,
  loading = false,
  generateAfterSelect = false,
  hasReferencedCcTool = false,
}: SkillToolPickerDialogProps) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [ownerFilter, setOwnerFilter] = useState<string[]>([])
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set())
  const [openDescriptions, setOpenDescriptions] = useState<Set<string>>(new Set())
  const [page, setPage] = useState(0)
  const [pageSize, setPageSize] = useState(TOOL_PICKER_PAGE_SIZE)

  useEffect(() => {
    if (open) {
      setSearch('')
      setOwnerFilter([])
      setCollapsed(new Set())
      setOpenDescriptions(new Set())
      setPage(0)
    }
  }, [open])

  const selectedSet = useMemo(() => new Set(selectedIds), [selectedIds])
  const groups = useMemo(() => buildToolPickerGroups(tools), [tools])
  const filteredGroups = useMemo(
    () => filterToolPickerGroups(groups, search, ownerFilter),
    [groups, search, ownerFilter],
  )
  const paginated = useMemo(
    () => paginateToolPickerRows(filteredGroups, page, pageSize),
    [filteredGroups, page, pageSize],
  )

  useEffect(() => {
    if (paginated.page !== page) setPage(paginated.page)
  }, [paginated.page, page])

  const groupById = useMemo(() => {
    const map = new Map<string, ToolPickerGroup>()
    for (const group of groups) map.set(group.id, group)
    return map
  }, [groups])
  const ownerOptions = useMemo(() => groups.map((group) => group.id), [groups])

  const toggleTool = (toolId: string) => {
    const tool = tools.find((item) => item.id === toolId)
    if (!tool || tool.readOnly || !tool.available) return
    const next = selectedSet.has(toolId)
      ? selectedIds.filter((id) => id !== toolId)
      : [...selectedIds, toolId]
    onSelectedIdsChange(next)
  }

  const toggleDescription = (toolId: string) => {
    setOpenDescriptions((prev) => {
      const next = new Set(prev)
      if (next.has(toolId)) next.delete(toolId)
      else next.add(toolId)
      return next
    })
  }

  const toggleCollapse = (groupId: string) => {
    setCollapsed((prev) => {
      const next = new Set(prev)
      if (next.has(groupId)) next.delete(groupId)
      else next.add(groupId)
      return next
    })
  }

  const bulkGroup = (group: ToolPickerGroup, select: boolean) => {
    const next = toggleGroupSelection(group.tools, selectedIds, select)
    onSelectedIdsChange(Array.from(next))
  }

  const clearFilters = () => {
    setSearch('')
    setOwnerFilter([])
    setPage(0)
  }

  const hasFilters = search.trim().length > 0 || ownerFilter.length > 0
  const hasUnavailableBound = tools.some(
    (tool) => tool.readOnly && !tool.readOnlyCc && !tool.available,
  )
  const showToolbar = !loading && tools.length > 0
  const hasResults = filteredGroups.length > 0
  const showFooter = !loading && tools.length > 0 && hasResults

  return (
    <Dialog open={open} onClose={onCancel} maxWidth="lg" fullWidth>
      <DialogTitle>
        <Box display="flex" justifyContent="space-between" alignItems="flex-start" gap={2}>
          <Box display="flex" alignItems="center" gap={0.5}>
            <Typography variant="h6">
              {t('skills.editor.selectToolsDialogTitle')}
            </Typography>
            <HelpPopover
              ariaLabel={t('skills.editor.picker.help.open')}
              title={t('skills.editor.picker.help.title')}
              testId="skill-tool-picker-help"
            >
              <p>{t('skills.editor.picker.dialogSubtitle')}</p>
              <p>{t('skills.editor.picker.descriptionsHint')}</p>
              {generateAfterSelect && <p>{t('skills.editor.selectToolsHintForGenerate')}</p>}
              {hasReferencedCcTool && <p>{t('skills.editor.referencedToolReadOnlyNote')}</p>}
              <p>{t('skills.editor.picker.noMatchHint')}</p>
            </HelpPopover>
          </Box>
          <IconButton size="small" aria-label={t('app.close')} onClick={onCancel}>
            <CloseIcon />
          </IconButton>
        </Box>
      </DialogTitle>
      <DialogContent dividers>
        {loading ? (
          <CircularProgress size={24} />
        ) : tools.length === 0 ? (
          <Typography variant="body2" color="text.secondary">
            {t('skills.editor.noToolsAvailable')}
          </Typography>
        ) : (
          <>
            {showToolbar && (
              <Stack spacing={1} sx={{ mb: 1.5 }}>
                <Stack
                  direction={{ xs: 'column', sm: 'row' }}
                  spacing={1}
                  alignItems={{ sm: 'center' }}
                  flexWrap="wrap"
                  useFlexGap
                >
                  <TextField
                    size="small"
                    type="search"
                    value={search}
                    onChange={(event) => {
                      setSearch(event.target.value)
                      setPage(0)
                    }}
                    placeholder={t('skills.editor.picker.searchPlaceholder')}
                    sx={{ flex: 1, minWidth: 240 }}
                    autoComplete="off"
                  />
                  <Autocomplete
                    multiple
                    size="small"
                    options={ownerOptions}
                    value={ownerFilter}
                    onChange={(_event, value) => {
                      setOwnerFilter(value)
                      setPage(0)
                    }}
                    getOptionLabel={(id) => groupById.get(id)?.name ?? id}
                    renderInput={(params) => (
                      <TextField
                        {...params}
                        label={t('skills.editor.picker.filterLabel')}
                      />
                    )}
                    renderTags={(value, getTagProps) =>
                      value.map((id, index) => (
                        <Chip
                          {...getTagProps({ index })}
                          key={id}
                          size="small"
                          label={groupById.get(id)?.name ?? id}
                        />
                      ))
                    }
                    sx={{ minWidth: 240, maxWidth: 380 }}
                  />
                  <Chip
                    label={t('skills.editor.picker.selectedPill', {
                      count: selectedIds.length,
                    })}
                    color={selectedIds.length > 0 ? 'primary' : 'default'}
                    variant="outlined"
                    size="small"
                  />
                  {hasFilters && (
                    <Button size="small" onClick={clearFilters}>
                      {t('skills.editor.picker.clearFilters')}
                    </Button>
                  )}
                </Stack>
              </Stack>
            )}

            {hasUnavailableBound && (
              <Alert severity="warning" sx={{ mb: 1.5 }}>
                {t('skills.editor.picker.unavailableNote')}
              </Alert>
            )}

            {!hasResults ? (
              <Box py={3} textAlign="center">
                <Typography variant="subtitle2">
                  {t('skills.editor.picker.noMatchTitle')}
                </Typography>
              </Box>
            ) : (
              <Box
                sx={{
                  border: '1px solid',
                  borderColor: 'divider',
                  borderRadius: 1,
                  maxHeight: 440,
                  overflowY: 'auto',
                }}
              >
                {paginated.rows.map((row, index) => {
                  if (row.type === 'group') {
                    return (
                      <ToolPickerGroupHeader
                        key={`group:${row.group.id}:${row.continued ? 'cont' : 'start'}:${index}`}
                        group={row.group}
                        selectedIds={selectedSet}
                        collapsed={collapsed.has(row.group.id)}
                        continued={row.continued}
                        onToggleCollapse={() => toggleCollapse(row.group.id)}
                        onSelectAll={() => bulkGroup(row.group, true)}
                        onClear={() => bulkGroup(row.group, false)}
                      />
                    )
                  }
                  if (collapsed.has(row.group.id)) return null
                  return (
                    <ToolPickerToolRow
                      key={`tool:${row.tool.id}`}
                      tool={row.tool}
                      selected={selectedSet.has(row.tool.id)}
                      descriptionOpen={openDescriptions.has(row.tool.id)}
                      onToggle={() => toggleTool(row.tool.id)}
                      onToggleDescription={() => toggleDescription(row.tool.id)}
                    />
                  )
                })}
              </Box>
            )}

            {showFooter && (
              <>
                <Box mt={1.5}>
                  <Typography variant="caption" color="text.secondary" display="block">
                    {t('skills.editor.picker.showingRange', {
                      start: paginated.totalTools > 0 ? paginated.startIndex + 1 : 0,
                      end: paginated.endIndex,
                      total: paginated.totalTools,
                      shownSources: filteredGroups.length,
                      totalSources: groups.length,
                    })}
                  </Typography>
                </Box>
                <Stack
                  direction="row"
                  justifyContent="space-between"
                  alignItems="center"
                  mt={1}
                  gap={1}
                  flexWrap="wrap"
                >
                  <FormControl size="small" sx={{ minWidth: 96 }}>
                    <InputLabel id="tool-picker-page-size-label">
                      {t('skills.editor.picker.rows')}
                    </InputLabel>
                    <Select
                      labelId="tool-picker-page-size-label"
                      label={t('skills.editor.picker.rows')}
                      value={pageSize}
                      onChange={(event) => {
                        setPageSize(Number(event.target.value))
                        setPage(0)
                      }}
                    >
                      <MenuItem value={TOOL_PICKER_PAGE_SIZE}>{TOOL_PICKER_PAGE_SIZE}</MenuItem>
                      <MenuItem value={50}>50</MenuItem>
                    </Select>
                  </FormControl>
                  <Stack direction="row" spacing={1} alignItems="center">
                    <Button
                      size="small"
                      variant="outlined"
                      disabled={paginated.page <= 0}
                      onClick={() => setPage((prev) => Math.max(0, prev - 1))}
                    >
                      {t('skills.editor.picker.prev')}
                    </Button>
                    <Typography variant="caption" color="text.secondary">
                      {t('skills.editor.picker.page', {
                        page: paginated.page + 1,
                        totalPages: paginated.totalPages,
                      })}
                    </Typography>
                    <Button
                      size="small"
                      variant="outlined"
                      disabled={paginated.page >= paginated.totalPages - 1}
                      onClick={() => setPage((prev) => prev + 1)}
                    >
                      {t('skills.editor.picker.next')}
                    </Button>
                  </Stack>
                </Stack>
              </>
            )}
          </>
        )}
      </DialogContent>
      <DialogActions>
        <Typography variant="caption" color="text.secondary" sx={{ mr: 'auto', pl: 1 }}>
          {t('skills.editor.picker.selectedCount', { count: selectedIds.length })}
        </Typography>
        <Button onClick={onCancel}>{t('app.cancel')}</Button>
        <Button variant="contained" onClick={onConfirm}>
          {t('skills.editor.confirmSelection')}
        </Button>
      </DialogActions>
    </Dialog>
  )
}

export default SkillToolPickerDialog
