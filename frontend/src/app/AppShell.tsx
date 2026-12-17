import { useCallback, useEffect, useRef, useState } from 'react'
import { Outlet, useNavigate, useLocation } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { isAxiosError } from 'axios'
import {
  AppBar,
  Badge,
  Box,
  Collapse,
  CssBaseline,
  Divider,
  Drawer,
  Fab,
  IconButton,
  List,
  ListItem,
  ListItemButton,
  ListItemIcon,
  ListItemText,
  Menu,
  MenuItem,
  Toolbar,
  Typography,
  Avatar,
  Tooltip,
  CircularProgress,
} from '@mui/material'
import MenuIcon from '@mui/icons-material/Menu'
import DashboardIcon from '@mui/icons-material/Dashboard'
import HubIcon from '@mui/icons-material/Hub'
import ApiIcon from '@mui/icons-material/Api'
import BuildIcon from '@mui/icons-material/Build'
import AccountTreeIcon from '@mui/icons-material/AccountTree'
import SmartToyIcon from '@mui/icons-material/SmartToy'
import AssignmentIndIcon from '@mui/icons-material/AssignmentInd'
import BadgeIcon from '@mui/icons-material/Badge'
import TuneIcon from '@mui/icons-material/Tune'
import ScheduleIcon from '@mui/icons-material/Schedule'
import MonitorIcon from '@mui/icons-material/Monitor'
import PublicIcon from '@mui/icons-material/Public'
import LogoutIcon from '@mui/icons-material/Logout'
import SecurityIcon from '@mui/icons-material/Security'
import LockResetIcon from '@mui/icons-material/LockReset'
import SettingsIcon from '@mui/icons-material/Settings'
import StorageIcon from '@mui/icons-material/Storage'
import ListAltIcon from '@mui/icons-material/ListAlt'
import ExpandMoreIcon from '@mui/icons-material/ExpandMore'
import ExpandLessIcon from '@mui/icons-material/ExpandLess'
import TimelineIcon from '@mui/icons-material/Timeline'
import NotificationsIcon from '@mui/icons-material/Notifications'
import PanToolIcon from '@mui/icons-material/PanTool'
import SaveAltIcon from '@mui/icons-material/SaveAlt'
import BusinessIcon from '@mui/icons-material/Business'
import GroupIcon from '@mui/icons-material/Group'
import { useAuthStore } from '../stores/authStore'
import { usePlatformAccess } from '../hooks/usePlatformAccess'
import { useAgentTypes } from '../hooks/useAgentTypes'
import { useAssistantModelConfig } from '../hooks/useAssistantModelConfig'
import { consumeForceNewSessionFlag } from '../utils/assistantSessionState'
import { PermissionErrorSnackbar } from '../components/permissions/PermissionErrorSnackbar'
import { TenantSessionGate } from '../components/auth/TenantSessionGate'
import { ConversationDialog } from '../components/agents/ConversationDialog'
import apiClient from '../api/apiClient'
import type { ConversationSession, InterveneMetrics } from '../types'

const DRAWER_WIDTH = 256

// Sidebar tokens — modern, minimal aesthetic.
const SIDEBAR_ACCENT = '#2563EB'
const SIDEBAR_ACTIVE_BG = 'rgba(0, 0, 0, 0.03)'
const SIDEBAR_HOVER_BG = 'rgba(0, 0, 0, 0.02)'
const SIDEBAR_FONT_SIZE = '15px'
const SIDEBAR_CHILD_FONT_SIZE = '13px'
const SIDEBAR_CHILD_ICON_SIZE = '16px'
const SIDEBAR_ICON_SIZE = '18px'
const SIDEBAR_ITEM_RADIUS = '8px'

/**
 * A single sidebar entry — either a top-level standalone item or a child of a {@link NavGroup}.
 * `labelKey` resolves through i18next (t(labelKey)); the resolved value is what the user sees.
 * `path` is the React Router 7 route the entry navigates to; it is also the value used to
 * detect the active route and to force-expand the parent group on a deep link.
 */
interface NavItem {
  labelKey: string
  path: string
  icon: React.ReactNode
}

/**
 * A collapsible sidebar group. `groupKey` is unique across the sidebar and is used as the
 * key in the component's `expandedGroups` state object. `labelKey` resolves to the group
 * header text. `children` are rendered in declaration order inside the `Collapse` body.
 */
interface NavGroup {
  groupKey: string
  labelKey: string
  icon: React.ReactNode
  children: NavItem[]
  lockedOpen?: boolean
}

/**
 * Standalone top-level entries that are not in any collapsible group. Currently just
 * the Dashboard entry — the new top-level layout has exactly one standalone item.
 */
const STANDALONE_ITEMS: NavItem[] = [
  { labelKey: 'nav.dashboard', path: '/dashboard', icon: <DashboardIcon /> },
]

/**
 * Declarative definition of the three sidebar groups. Conversation history, agent
 * executions, and results are consolidated under a single "Agent Trails" entry
 * (tabs inside the page). Notification sub-items (channels, groups, logs) are also
 * consolidated under a single "Notifications" entry. Gateway is hidden.
 * All groups auto-collapse — only the group containing the active route stays expanded.
 */
const NAV_GROUPS: NavGroup[] = [
  {
    groupKey: 'agents',
    labelKey: 'nav.groupAgents',
    icon: <SmartToyIcon />,
    children: [
      { labelKey: 'nav.agentRoles', path: '/agents/roles', icon: <AssignmentIndIcon /> },
      { labelKey: 'nav.agentIdentities', path: '/agents/identities', icon: <BadgeIcon /> },
      { labelKey: 'nav.agentTypes', path: '/agents', icon: <SmartToyIcon /> },
      { labelKey: 'nav.agentManagementPanel', path: '/agents/panel', icon: <DashboardIcon /> },
      { labelKey: 'nav.runtimeControl', path: '/agents/runtime-control', icon: <AccountTreeIcon /> },
      { labelKey: 'nav.skills', path: '/skills', icon: <BuildIcon /> },
      { labelKey: 'nav.decisionTools', path: '/agents/decision-tools', icon: <TuneIcon /> },
      { labelKey: 'nav.sops', path: '/sops', icon: <AccountTreeIcon /> },
      { labelKey: 'nav.schedules', path: '/schedules', icon: <ScheduleIcon /> },
      { labelKey: 'nav.agentTrails', path: '/agent-trails', icon: <TimelineIcon /> },
      { labelKey: 'nav.humanIntervene', path: '/agents/intervene', icon: <PanToolIcon /> },
      { labelKey: 'nav.dataTypes', path: '/admin/data-types', icon: <StorageIcon /> },
      { labelKey: 'nav.agentData', path: '/admin/agent-data', icon: <SaveAltIcon /> },
      { labelKey: 'nav.agentOutputs', path: '/admin/agent-outputs', icon: <ListAltIcon /> },
    ],
  },
  {
    groupKey: 'integrations',
    labelKey: 'nav.groupIntegrations',
    icon: <HubIcon />,
    children: [
      { labelKey: 'nav.mcpHub', path: '/mcp', icon: <HubIcon /> },
      { labelKey: 'nav.apiIntegrations', path: '/api-integrations', icon: <ApiIcon /> },
      { labelKey: 'nav.apiKeys', path: '/api-keys', icon: <SecurityIcon /> },
      { labelKey: 'nav.agentClients', path: '/clients', icon: <SecurityIcon /> },
      { labelKey: 'nav.notifications', path: '/notifications', icon: <NotificationsIcon /> },
    ],
  },
  {
    groupKey: 'system',
    labelKey: 'nav.groupSystem',
    icon: <SettingsIcon />,
    children: [
      { labelKey: 'nav.observability', path: '/observability', icon: <MonitorIcon /> },
      { labelKey: 'nav.permissions', path: '/user-permissions', icon: <SecurityIcon /> },
      { labelKey: 'nav.modelConfigs', path: '/agents/model-configs', icon: <TuneIcon /> },
      { labelKey: 'nav.systemConfig', path: '/system-config', icon: <SettingsIcon /> },
      { labelKey: 'nav.systemOneProviders', path: '/system/system-one', icon: <SettingsIcon /> },
      // Decision Tools moved to the Agent module group (round 2).
      // FIX-20261001-235247 (Defect 2): the legacy `nav.identityProviders`
      // entry was REMOVED — it duplicated the Tenant Admin group's
      // `nav.tenantIdentityProviders` entry (same /system/identity-providers
      // route), rendering two "sign-in providers" menu items.  The route
      // itself stays (the Tenant Admin entry and platform flows use it).
    ],
  },
]

/**
 * Tenant Admin navigation (Phase 11 task 11.5) — the tenant
 * self-management surfaces (alias/settings, members, identity-provider
 * config) grouped for ALL tenants, root included.  Rendered whenever the
 * session is tenant-bound (multi-tenancy on).
 */
const TENANT_ADMIN_NAV_GROUP: NavGroup = {
  groupKey: 'tenantAdmin',
  labelKey: 'nav.groupTenantAdmin',
  icon: <BusinessIcon />,
  children: [
    { labelKey: 'nav.tenantSettings', path: '/tenant/settings', icon: <BusinessIcon /> },
    { labelKey: 'nav.tenantMembers', path: '/tenant/members', icon: <GroupIcon /> },
    { labelKey: 'nav.tenantIdentityProviders', path: '/system/identity-providers', icon: <SecurityIcon /> },
  ],
}

/**
 * Platform console navigation (Phase 11 task 11.5) — rendered ONLY when
 * the backend permission evaluation grants `platform::settings` read
 * (usePlatformAccess), NEVER merely because multi-tenancy is on.
 */
const PLATFORM_NAV_GROUP: NavGroup = {
  groupKey: 'platform',
  labelKey: 'nav.groupPlatform',
  icon: <PublicIcon />,
  children: [
    { labelKey: 'nav.platformTenants', path: '/platform/tenants', icon: <PublicIcon /> },
    { labelKey: 'nav.platformSettings', path: '/platform/settings', icon: <SettingsIcon /> },
    { labelKey: 'nav.platformAudit', path: '/platform/audit', icon: <MonitorIcon /> },
  ],
}

/**
 * Default expansion state for the groups on initial render.
 * All groups start collapsed to save space.
 * Groups expand automatically when they contain the active route.
 */
const DEFAULT_EXPANDED_GROUPS: Record<string, boolean> = {
  agents: false,
  integrations: false,
  system: false,
}

/**
 * A nav child is active on an exact path match, plus nested sub-routes for
 * entries that own a route subtree (e.g. /api-integrations/new, /edit, /upgrade).
 */
function isNavPathActive(navPath: string, pathname: string): boolean {
  if (pathname === navPath) return true
  if (navPath === '/api-integrations') return pathname.startsWith('/api-integrations/')
  return false
}

// Shared sx for standalone and child items — subtle grey active state with 8px radius.
const itemButtonSx = {
  fontSize: SIDEBAR_FONT_SIZE,
  whiteSpace: 'nowrap',
  mx: '4px',
  borderRadius: SIDEBAR_ITEM_RADIUS,
  '&:hover': { backgroundColor: SIDEBAR_HOVER_BG },
  '&.Mui-selected': {
    backgroundColor: SIDEBAR_ACTIVE_BG,
    fontWeight: 500,
    '&:hover': { backgroundColor: SIDEBAR_ACTIVE_BG },
  },
} as const

// Child items — indented, smaller, grey text to visually subordinate under the group header.
const childItemButtonSx = {
  ...itemButtonSx,
  pl: 4,
  py: '3px',
  fontSize: SIDEBAR_CHILD_FONT_SIZE,
  color: 'text.secondary',
} as const

// Group header — text-only hover/active (no background), matches the MUI Dashboard template.
const groupHeaderSx = {
  fontSize: SIDEBAR_FONT_SIZE,
  mx: '4px',
  borderRadius: SIDEBAR_ITEM_RADIUS,
  '&:hover': { color: SIDEBAR_ACCENT, backgroundColor: 'transparent' },
  '&.Mui-selected': {
    backgroundColor: 'transparent',
    color: SIDEBAR_ACCENT,
    fontWeight: 500,
    '& .MuiListItemText-primary': { color: SIDEBAR_ACCENT },
    '&:hover': { color: SIDEBAR_ACCENT, backgroundColor: 'transparent' },
  },
} as const

// Icon slot — 14px icon in a compact flex slot.
const iconSx = { minWidth: 28,  color: 'inherit',
  '& .MuiSvgIcon-root': { fontSize: SIDEBAR_ICON_SIZE }, } as const

// Child icon slot — smaller than parent group to reinforce visual hierarchy.
const childIconSx = {
  minWidth: 20,
  mr: '6px',
  color: 'inherit',
  '& .MuiSvgIcon-root': { fontSize: SIDEBAR_CHILD_ICON_SIZE },
} as const

// Group label typography — clean modern style, normal case.
const groupLabelTypographyProps = {
  fontSize: SIDEBAR_FONT_SIZE,
  fontWeight: 600,
  color: 'text.secondary',
}

/**
 * Top-level layout: navigation drawer, header, and outlet for page content.
 */
export function AppShell() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const location = useLocation()
  const { claims, logout, multiTenancyEnabled, activeTenant } = useAuthStore()
  const platformAccess = usePlatformAccess()
  const [mobileOpen, setMobileOpen] = useState(false)
  const [expandedGroups, setExpandedGroups] =
    useState<Record<string, boolean>>(DEFAULT_EXPANDED_GROUPS)
  const [interveneMetrics, setInterveneMetrics] = useState<InterveneMetrics | null>(null)
  // Account menu anchor (avatar). The "Account settings" entry is shown only
  // for platform-issued account tokens (`platform_account` claim); there is
  // deliberately NO verification banner anywhere in the shell.
  const [accountMenuAnchor, setAccountMenuAnchor] = useState<HTMLElement | null>(null)
  // Control Center Assistant: resolve the seeded system agent type (is_system)
  // once via the existing agent-types query; the assistant surfaces as a
  // floating action button opening the reused ConversationDialog.
  const { data: agentTypes } = useAgentTypes()
  const [assistantOpen, setAssistantOpen] = useState(false)
  const assistantType = (Array.isArray(agentTypes) ? agentTypes : []).find((at) => at.is_system) ?? null
  // Workspace assistant model: an unconfigured (or catalogue-empty) workspace
  // cannot converse, so the launch entry routes to System Config instead of
  // opening an unusable chat.
  const { data: assistantModelConfig } = useAssistantModelConfig(assistantType != null)
  const assistantModelConfigured =
    assistantModelConfig != null &&
    assistantModelConfig.selected_model_id != null &&
    (assistantModelConfig.options?.length ?? 0) > 0
  // Session persistence: while `assistantResolving` is true we are fetching the
  // user's most recent ACTIVE conversation session for the assistant agent type
  // so the dialog can resume it instead of always starting a new session.
  // `assistantSessionId === null` after resolution means "no active session →
  // start a fresh one". Closing the dialog only disconnects the WebSocket —
  // the session stays active on the backend and is resolved again on reopen.
  const [assistantSessionId, setAssistantSessionId] = useState<string | null>(null)
  const [assistantResolving, setAssistantResolving] = useState(false)

  const openAssistant = useCallback(async () => {
    if (!assistantType) return
    setAssistantOpen(true)
    setAssistantResolving(true)
    setAssistantSessionId(null)
    // FIX-20261031-091657 (Defect B): after an explicit END the user expects a
    // NEW session on next open for this agent type — skip resume-latest-active.
    if (consumeForceNewSessionFlag(assistantType.id)) {
      setAssistantResolving(false)
      return
    }
    try {
      const { data } = await apiClient.get<ConversationSession[]>(
        `/conversations?agent_type_id=${assistantType.id}`,
      )
      const activeSessions = (Array.isArray(data) ? data : []).filter(
        (session) => session.status === 'active',
      )
      const latest = activeSessions
        .slice()
        .sort(
          (a, b) =>
            Date.parse(b.updated_at || b.created_at) - Date.parse(a.updated_at || a.created_at),
        )[0]
      setAssistantSessionId(latest?.id ?? null)
    } catch {
      // Best-effort resume: fall back to a new session on any failure.
      setAssistantSessionId(null)
    } finally {
      setAssistantResolving(false)
    }
  }, [assistantType])

  /**
   * Assistant launch: with a usable model configured (or while the check is
   * still loading) open the conversation; when the workspace has no model
   * configured, send the operator to System Config and close any open chat.
   */
  const handleAssistantLaunch = useCallback(() => {
    if (assistantModelConfig != null && !assistantModelConfigured) {
      setAssistantOpen(false)
      setAssistantSessionId(null)
      navigate('/system-config')
      return
    }
    void openAssistant()
  }, [assistantModelConfig, assistantModelConfigured, navigate, openAssistant])
  // Phase 11 (task 11.5): the Tenant Admin group renders for ALL tenants
  // (root included) whenever the session is tenant-bound; the Platform
  // console group renders ONLY on a granted backend permission probe
  // (platform::settings read) — never on the tenancy flag alone, so a
  // customer-tenant admin can no longer see platform items.
  const navGroups = [
    ...NAV_GROUPS,
    ...(multiTenancyEnabled === true ? [TENANT_ADMIN_NAV_GROUP] : []),
    ...(platformAccess === 'allowed' ? [PLATFORM_NAV_GROUP] : []),
  ]
  const metricsStoppedRef = useRef(false)

  useEffect(() => {
    let interval: ReturnType<typeof setInterval> | null = null
    const fetchMetrics = async () => {
      if (metricsStoppedRef.current) return
      try {
        const { data } = await apiClient.get<InterveneMetrics>('/intervene/metrics')
        setInterveneMetrics(data)
      } catch (err) {
        if (isAxiosError(err) && err.response?.status === 403) {
          metricsStoppedRef.current = true
          if (interval) clearInterval(interval)
        }
      }
    }
    
    // Skip polling in tests to prevent hangs from persistent intervals
    if ((typeof window !== 'undefined' && (window as any).__VITEST__)) {
      return
    }
    
    void fetchMetrics()
    interval = setInterval(fetchMetrics, 15_000)
    return () => { if (interval) clearInterval(interval) }
  }, [])

  useEffect(() => {
    const activeGroup = navGroups.find((group) =>
      group.children.some((child) => isNavPathActive(child.path, location.pathname)),
    )
    setExpandedGroups(() => {
      const next: Record<string, boolean> = {}
      for (const group of navGroups) {
        next[group.groupKey] = group.groupKey === activeGroup?.groupKey
      }
      return next
    })
  }, [location.pathname])

  const handleDrawerToggle = () => setMobileOpen(!mobileOpen)

  const toggleGroup = (groupKey: string) => {
    setExpandedGroups((prev) => ({ ...prev, [groupKey]: !prev[groupKey] }))
  }

  const drawerContent = (
    <Box>
      <Toolbar>
        <Typography variant="h6" noWrap component="div" fontWeight={700}>
          {t('app.title')}
        </Typography>
      </Toolbar>
      <Divider />
      <List>
        {/* Standalone top-level items (Dashboard) — flat, above any group. */}
        {STANDALONE_ITEMS.map((item) => (
          <ListItem key={item.path} disablePadding>
            <ListItemButton
              selected={location.pathname === item.path}
              onClick={() => { navigate(item.path); setMobileOpen(false) }}
              sx={itemButtonSx}
            >
              <ListItemIcon sx={iconSx}>{item.icon}</ListItemIcon>
              <ListItemText
                primary={t(item.labelKey)}
                primaryTypographyProps={{ fontSize: SIDEBAR_FONT_SIZE }}
              />
            </ListItemButton>
          </ListItem>
        ))}

        {/* Sidebar groups (Agents, Integrations, System). Single data-driven render. */}
        {navGroups.map((group) => {
          // A group is "active" when any of its children matches the current pathname.
          // Active state propagates to the header (visually indicated) and force-expands
          // the body, regardless of the user's prior collapsed preference — supports
          // deep-link / direct-URL navigation per PRD AC #14 and test plan §4.1.
          const isGroupActive = group.children.some(
            (child) => isNavPathActive(child.path, location.pathname),
          )
          const isExpanded = expandedGroups[group.groupKey] ?? true
          const showChildren = isExpanded || isGroupActive

          return (
            <Box key={group.groupKey}>
              <ListItem disablePadding>
                <ListItemButton
                  selected={isGroupActive}
                  onClick={() => toggleGroup(group.groupKey)}
                  sx={groupHeaderSx}
                  aria-expanded={showChildren}
                >
                  <ListItemIcon sx={iconSx}>{group.icon}</ListItemIcon>
                  <ListItemText
                    primary={t(group.labelKey)}
                    primaryTypographyProps={groupLabelTypographyProps}
                  />
                  {isExpanded ? <ExpandLessIcon fontSize="small" /> : <ExpandMoreIcon fontSize="small" />}
                </ListItemButton>
              </ListItem>
              <Collapse in={showChildren} timeout="auto" unmountOnExit>
                <List component="div" disablePadding>
                  {group.children.map((child) => (
                    <ListItem key={child.path} disablePadding>
                      <ListItemButton
                        selected={isNavPathActive(child.path, location.pathname)}
                        onClick={() => { navigate(child.path); setMobileOpen(false) }}
                        sx={childItemButtonSx}
                      >
                        <ListItemIcon sx={childIconSx}>
                          {child.path === '/agents/intervene' && (interveneMetrics?.pending_count ?? 0) > 0 ? (
                            <Badge badgeContent={interveneMetrics!.pending_count} color="error" overlap="circular">
                              {child.icon}
                            </Badge>
                          ) : (
                            child.icon
                          )}
                        </ListItemIcon>
                        <ListItemText
                          primary={t(child.labelKey)}
                          primaryTypographyProps={{
                            fontSize: SIDEBAR_CHILD_FONT_SIZE,
                            color: 'text.secondary',
                          }}
                        />
                      </ListItemButton>
                    </ListItem>
                  ))}
                </List>
              </Collapse>
            </Box>
          )
        })}
      </List>
    </Box>
  )

  return (
    <Box sx={{ display: 'flex', height: '100vh' }}>
      <CssBaseline />

      {/* App Bar */}
      <AppBar
        position="fixed"
        sx={{ zIndex: (theme) => theme.zIndex.drawer + 1 }}
        elevation={1}
      >
        <Toolbar>
          <IconButton
            color="inherit"
            edge="start"
            onClick={handleDrawerToggle}
            sx={{ mr: 2, display: { sm: 'none' } }}
          >
            <MenuIcon />
          </IconButton>
          <Typography variant="h6" noWrap sx={{ flexGrow: 1 }}>
            {t('app.title')}
            {/* Multi-tenancy: signed-in organization branding (inert when
                the tenancy switch is off — activeTenant is null). */}
            {activeTenant && (
              <Typography variant="caption" component="span" sx={{ ml: 1.5, opacity: 0.85 }}>
                {t('nav.tenantPrefix', { name: activeTenant.name })}
              </Typography>
            )}
          </Typography>
          <Tooltip title={claims?.email ?? claims?.sub ?? ''}>
            <IconButton
              size="small"
              edge="end"
              aria-label={t('account.menuLabel')}
              aria-haspopup="menu"
              aria-expanded={accountMenuAnchor ? 'true' : undefined}
              onClick={(event) => setAccountMenuAnchor(event.currentTarget)}
              data-testid="account-menu-button"
            >
              <Avatar sx={{ width: 32, height: 32, fontSize: 14 }}>
                {(claims?.name ?? claims?.preferred_username ?? 'U')[0].toUpperCase()}
              </Avatar>
            </IconButton>
          </Tooltip>
          <Menu
            anchorEl={accountMenuAnchor}
            open={accountMenuAnchor !== null}
            onClose={() => setAccountMenuAnchor(null)}
            anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
            transformOrigin={{ vertical: 'top', horizontal: 'right' }}
          >
            {/* Verified-only account view: only a platform-issued account
                token carries the typed marker; federated/super-admin tokens
                have no platform account surface here. */}
            {claims?.platform_account === true && (
              <MenuItem
                onClick={() => {
                  setAccountMenuAnchor(null)
                  navigate('/account')
                }}
                data-testid="account-menu-settings"
              >
                {t('account.menuEntry')}
              </MenuItem>
            )}
            {/* Credential change is only meaningful for platform-issued
                accounts — provider-owned sessions change it with their IdP. */}
            {claims?.platform_account === true && (
              <MenuItem
                onClick={() => {
                  setAccountMenuAnchor(null)
                  navigate('/settings/security')
                }}
                data-testid="account-menu-change-password"
              >
                <ListItemIcon>
                  <LockResetIcon fontSize="small" />
                </ListItemIcon>
                <ListItemText>{t('changePassword.menuEntry')}</ListItemText>
              </MenuItem>
            )}
            <MenuItem
              onClick={() => {
                setAccountMenuAnchor(null)
                logout()
              }}
              data-testid="account-menu-logout"
            >
              <ListItemIcon>
                <LogoutIcon fontSize="small" />
              </ListItemIcon>
              <ListItemText>{t('nav.logout')}</ListItemText>
            </MenuItem>
          </Menu>
        </Toolbar>
      </AppBar>

      {/* Sidebar drawer (permanent on desktop, temporary on mobile) */}
      <Box
        component="nav"
        sx={{ width: { sm: DRAWER_WIDTH }, flexShrink: { sm: 0 } }}
      >
        <Drawer
          variant="temporary"
          open={mobileOpen}
          onClose={handleDrawerToggle}
          ModalProps={{ keepMounted: true }}
          sx={{
            display: { xs: 'block', sm: 'none' },
            '& .MuiDrawer-paper': { width: DRAWER_WIDTH, scrollbarGutter: 'stable' },
          }}
        >
          {drawerContent}
        </Drawer>
        <Drawer
          variant="permanent"
          sx={{
            display: { xs: 'none', sm: 'block' },
            '& .MuiDrawer-paper': { width: DRAWER_WIDTH, boxSizing: 'border-box', scrollbarGutter: 'stable' },
          }}
          open
        >
          {drawerContent}
        </Drawer>
      </Box>

      {/* Page content */}
      <Box
        component="main"
        sx={{
          flexGrow: 1,
          p: 3,
          width: { sm: `calc(100% - ${DRAWER_WIDTH}px)` },
          mt: '64px',
          overflow: 'auto',
        }}
      >
        <Outlet />
      </Box>
      <PermissionErrorSnackbar />
      {/* Multi-tenancy: org picker for multi-organization sessions (inert
          when the tenancy switch is off or the user has a single org). */}
      <TenantSessionGate />

      {/* Control Center Assistant — floating launch entry point. Resolves the
          seeded system agent type and opens the conversational surface. */}
      {assistantType && (
        <Fab
          color="primary"
          aria-label={t('assistant.launch')}
          data-testid="assistant-fab"
          onClick={handleAssistantLaunch}
          sx={{ position: 'fixed', right: 24, bottom: 24, zIndex: (theme) => theme.zIndex.fab }}
        >
          {assistantResolving ? <CircularProgress size={24} color="inherit" /> : <SmartToyIcon />}
        </Fab>
      )}
      {/* Render the dialog only after the latest active session has been
          resolved so a resume never flashes an empty conversation. */}
      {assistantType && assistantOpen && !assistantResolving && (
        <ConversationDialog
          open={true}
          sessionId={assistantSessionId}
          agentTypeId={assistantType.id}
          agentTypeName={assistantType.name}
          testIdPrefix="assistant-conversation"
          assistantModelConfigCheck
          onClose={() => setAssistantOpen(false)}
        />
      )}
    </Box>
  )
}
