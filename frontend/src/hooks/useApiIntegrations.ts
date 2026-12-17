import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import apiClient from '../api/apiClient'
import type {
  ApiActivationResponse,
  ApiInitialSpecImportResult,
  ApiIntegrationCreatePayload,
  ApiIntegrationDetail,
  ApiIntegrationSummary,
  ApiIntegrationUpdatePayload,
  ApiIntegrationVersionDetail,
  ApiIntegrationVersionSummary,
  ApiOperation,
  ApiSession,
  ApiSessionCreatePayload,
  ApiSessionUpdatePayload,
  ApiVersionActivationResponse,
  ApiVersionCompareResult,
  ApiVersionOperationUpdateItem,
  ApiVersionOperationsResult,
  ApiVersionSaveRequest,
  ApiVersionSaveResponse,
  ApiSpecSourceFormat,
  ApiSpecFetchResult,
} from '../types'

const BASE = '/api-integrations'
const LIST_PAGE_SIZE = 200
const LIST_MAX_PAGES = 50

export const apiIntegrationKeys = {
  all: ['api-integrations'] as const,
  list: () => [...apiIntegrationKeys.all, 'list'] as const,
  detail: (integrationId: string) => [...apiIntegrationKeys.all, 'detail', integrationId] as const,
  versions: (integrationId: string) =>
    [...apiIntegrationKeys.all, integrationId, 'versions'] as const,
  version: (integrationId: string, versionId: string) =>
    [...apiIntegrationKeys.all, integrationId, 'versions', versionId] as const,
  operations: (integrationId: string, versionId?: string | null) =>
    [...apiIntegrationKeys.all, integrationId, 'operations', versionId ?? 'active'] as const,
  sessions: (integrationId: string) =>
    [...apiIntegrationKeys.all, integrationId, 'sessions'] as const,
}

async function fetchAllIntegrations(): Promise<ApiIntegrationSummary[]> {
  const collected: ApiIntegrationSummary[] = []
  let offset = 0
  for (let page = 0; page < LIST_MAX_PAGES; page += 1) {
    const { data } = await apiClient.get<ApiIntegrationSummary[]>(BASE, {
      params: { limit: LIST_PAGE_SIZE, offset },
    })
    const rows = Array.isArray(data) ? data : []
    collected.push(...rows)
    if (rows.length < LIST_PAGE_SIZE) break
    offset += rows.length
  }
  return collected
}

function invalidateIntegration(queryClient: ReturnType<typeof useQueryClient>, integrationId?: string) {
  void queryClient.invalidateQueries({ queryKey: apiIntegrationKeys.all })
  if (integrationId) {
    void queryClient.invalidateQueries({ queryKey: apiIntegrationKeys.detail(integrationId) })
    void queryClient.invalidateQueries({ queryKey: apiIntegrationKeys.versions(integrationId) })
    void queryClient.invalidateQueries({ queryKey: apiIntegrationKeys.sessions(integrationId) })
  }
}

function invalidateSharedCatalogue(queryClient: ReturnType<typeof useQueryClient>) {
  void queryClient.invalidateQueries({ queryKey: ['mcp', 'tools'] })
  void queryClient.invalidateQueries({ queryKey: ['mcp', 'servers'] })
}

function normalizeFormat(content: string, format?: ApiSpecSourceFormat): ApiSpecSourceFormat {
  if (format) return format
  const trimmed = content.trimStart()
  return trimmed.startsWith('{') || trimmed.startsWith('[') ? 'json' : 'yaml'
}

/** Sends only fields declared by the backend curation update item schema. */
function toCurationItems(operations: ApiVersionOperationUpdateItem[]): ApiVersionOperationUpdateItem[] {
  return operations.map((item) => {
    const payload: ApiVersionOperationUpdateItem = { operation_key: item.operation_key }
    if (item.is_selected !== undefined) payload.is_selected = item.is_selected
    if (item.curated_description !== undefined) {
      payload.curated_description = item.curated_description
    }
    return payload
  })
}

// ── Queries ───────────────────────────────────────────────────────────────────

export function useApiIntegrations(limit?: number, offset?: number) {
  const paged = limit !== undefined || offset !== undefined
  return useQuery<ApiIntegrationSummary[]>({
    queryKey: [...apiIntegrationKeys.list(), paged ? (limit ?? 0) : 'all', offset ?? 0],
    queryFn: async () => {
      if (!paged) return fetchAllIntegrations()
      const params: Record<string, number> = {}
      if (limit !== undefined) params.limit = limit
      if (offset !== undefined) params.offset = offset
      const { data } = await apiClient.get<ApiIntegrationSummary[]>(BASE, { params })
      return Array.isArray(data) ? data : []
    },
  })
}

export function useApiIntegration(integrationId?: string | null) {
  return useQuery<ApiIntegrationDetail>({
    queryKey: apiIntegrationKeys.detail(integrationId ?? ''),
    queryFn: async () => {
      const { data } = await apiClient.get<ApiIntegrationDetail>(`${BASE}/${integrationId}`)
      return data
    },
    enabled: !!integrationId,
  })
}

export function useApiIntegrationOperations(integrationId?: string | null, versionId?: string | null) {
  return useQuery<ApiOperation[]>({
    queryKey: apiIntegrationKeys.operations(integrationId ?? '', versionId),
    queryFn: async () => {
      if (versionId) {
        const { data } = await apiClient.get<ApiIntegrationVersionDetail>(
          `${BASE}/${integrationId}/versions/${versionId}`,
        )
        return data.operations ?? []
      }
      const { data } = await apiClient.get<ApiIntegrationDetail>(`${BASE}/${integrationId}`)
      return (
        data.catalogue ??
        data.operations ??
        data.active_version?.operations ??
        []
      )
    },
    enabled: !!integrationId,
  })
}

export function useApiIntegrationVersions(integrationId?: string | null) {
  return useQuery<ApiIntegrationVersionSummary[]>({
    queryKey: apiIntegrationKeys.versions(integrationId ?? ''),
    queryFn: async () => {
      const { data } = await apiClient.get<ApiIntegrationVersionSummary[]>(
        `${BASE}/${integrationId}/versions`,
      )
      return Array.isArray(data) ? data : []
    },
    enabled: !!integrationId,
  })
}

export function useApiIntegrationVersion(
  integrationId?: string | null,
  versionId?: string | null,
) {
  return useQuery<ApiIntegrationVersionDetail>({
    queryKey: apiIntegrationKeys.version(integrationId ?? '', versionId ?? ''),
    queryFn: async () => {
      const { data } = await apiClient.get<ApiIntegrationVersionDetail>(
        `${BASE}/${integrationId}/versions/${versionId}`,
      )
      return data
    },
    enabled: !!integrationId && !!versionId,
  })
}

export function useApiIntegrationSessions(integrationId?: string | null) {
  return useQuery<ApiSession[]>({
    queryKey: apiIntegrationKeys.sessions(integrationId ?? ''),
    queryFn: async () => {
      const { data } = await apiClient.get<ApiSession[]>(`${BASE}/${integrationId}/sessions`)
      return Array.isArray(data) ? data : []
    },
    enabled: !!integrationId,
  })
}

// ── Integration mutations ────────────────────────────────────────────────────

export function useCreateApiIntegration() {
  const queryClient = useQueryClient()
  return useMutation<ApiIntegrationDetail, Error, ApiIntegrationCreatePayload>({
    mutationFn: async (payload) => {
      const { data } = await apiClient.post<ApiIntegrationDetail>(BASE, payload)
      return data
    },
    onSuccess: () => {
      invalidateIntegration(queryClient)
    },
  })
}

export function useUpdateApiIntegration() {
  const queryClient = useQueryClient()
  return useMutation<
    ApiIntegrationDetail,
    Error,
    { integrationId: string; payload: ApiIntegrationUpdatePayload }
  >({
    mutationFn: async ({ integrationId, payload }) => {
      const { data } = await apiClient.put<ApiIntegrationDetail>(
        `${BASE}/${integrationId}`,
        payload,
      )
      return data
    },
    onSuccess: (_data, { integrationId }) => {
      invalidateIntegration(queryClient, integrationId)
    },
  })
}

export function useDeleteApiIntegration() {
  const queryClient = useQueryClient()
  return useMutation<void, Error, { integrationId: string }>({
    mutationFn: async ({ integrationId }) => {
      await apiClient.delete(`${BASE}/${integrationId}`)
    },
    onSuccess: (_data, { integrationId }) => {
      invalidateIntegration(queryClient, integrationId)
      invalidateSharedCatalogue(queryClient)
    },
  })
}

export function useFetchSpecFromUrl() {
  return useMutation<ApiSpecFetchResult, Error, { url: string }>({
    mutationFn: async ({ url }) => {
      const { data } = await apiClient.post<ApiSpecFetchResult>(`${BASE}/spec-fetch`, {
        url,
      })
      return data
    },
  })
}

export function useImportApiSpec() {
  const queryClient = useQueryClient()
  return useMutation<
    ApiInitialSpecImportResult,
    Error,
    { integrationId: string; content: string; format?: ApiSpecSourceFormat; sourceUrl?: string }
  >({
    mutationFn: async ({ integrationId, content, format, sourceUrl }) => {
      const trimmedContent = (content ?? '').trim()
      const trimmedUrl = (sourceUrl ?? '').trim()
      const body: Record<string, unknown> = {}
      if (trimmedContent) {
        body.content = content
        body.source_format = normalizeFormat(content, format)
      } else if (format) {
        body.source_format = format
      }
      if (trimmedUrl) body.source_url = trimmedUrl
      const { data } = await apiClient.post<ApiInitialSpecImportResult>(
        `${BASE}/${integrationId}/spec-imports`,
        body,
      )
      return data
    },
    onSuccess: (_data, { integrationId }) => {
      invalidateIntegration(queryClient, integrationId)
      invalidateSharedCatalogue(queryClient)
    },
  })
}

export function useActivateApiIntegration() {
  const queryClient = useQueryClient()
  return useMutation<ApiActivationResponse, Error, { integrationId: string }>({
    mutationFn: async ({ integrationId }) => {
      const { data } = await apiClient.post<ApiActivationResponse>(
        `${BASE}/${integrationId}/activate`,
      )
      return data
    },
    onSuccess: (_data, { integrationId }) => {
      invalidateIntegration(queryClient, integrationId)
      invalidateSharedCatalogue(queryClient)
    },
  })
}

export function useDeactivateApiIntegration() {
  const queryClient = useQueryClient()
  return useMutation<ApiActivationResponse, Error, { integrationId: string }>({
    mutationFn: async ({ integrationId }) => {
      const { data } = await apiClient.post<ApiActivationResponse>(
        `${BASE}/${integrationId}/deactivate`,
      )
      return data
    },
    onSuccess: (_data, { integrationId }) => {
      invalidateIntegration(queryClient, integrationId)
      invalidateSharedCatalogue(queryClient)
    },
  })
}

// ── Session mutations ────────────────────────────────────────────────────────

export function useCreateApiSession() {
  const queryClient = useQueryClient()
  return useMutation<
    ApiSession,
    Error,
    { integrationId: string; payload: ApiSessionCreatePayload }
  >({
    mutationFn: async ({ integrationId, payload }) => {
      const { data } = await apiClient.post<ApiSession>(
        `${BASE}/${integrationId}/sessions`,
        payload,
      )
      return data
    },
    onSuccess: (_data, { integrationId }) => {
      void queryClient.invalidateQueries({ queryKey: apiIntegrationKeys.sessions(integrationId) })
      void queryClient.invalidateQueries({ queryKey: apiIntegrationKeys.detail(integrationId) })
      void queryClient.invalidateQueries({ queryKey: apiIntegrationKeys.list() })
    },
  })
}

export function useUpdateApiSession() {
  const queryClient = useQueryClient()
  return useMutation<
    ApiSession,
    Error,
    { integrationId: string; sessionId: string; payload: ApiSessionUpdatePayload }
  >({
    mutationFn: async ({ integrationId, sessionId, payload }) => {
      const { data } = await apiClient.put<ApiSession>(
        `${BASE}/${integrationId}/sessions/${sessionId}`,
        payload,
      )
      return data
    },
    onSuccess: (_data, { integrationId }) => {
      void queryClient.invalidateQueries({ queryKey: apiIntegrationKeys.sessions(integrationId) })
      void queryClient.invalidateQueries({ queryKey: apiIntegrationKeys.detail(integrationId) })
      void queryClient.invalidateQueries({ queryKey: apiIntegrationKeys.list() })
    },
  })
}

export function useDeleteApiSession() {
  const queryClient = useQueryClient()
  return useMutation<void, Error, { integrationId: string; sessionId: string }>({
    mutationFn: async ({ integrationId, sessionId }) => {
      await apiClient.delete(`${BASE}/${integrationId}/sessions/${sessionId}`)
    },
    onSuccess: (_data, { integrationId }) => {
      void queryClient.invalidateQueries({ queryKey: apiIntegrationKeys.sessions(integrationId) })
      void queryClient.invalidateQueries({ queryKey: apiIntegrationKeys.detail(integrationId) })
      void queryClient.invalidateQueries({ queryKey: apiIntegrationKeys.list() })
    },
  })
}

// ── Version lifecycle mutations ──────────────────────────────────────────────

export function useCompareApiVersion() {
  return useMutation<
    ApiVersionCompareResult,
    Error,
    { integrationId: string; content: string; format?: ApiSpecSourceFormat; sourceUrl?: string }
  >({
    mutationFn: async ({ integrationId, content, format, sourceUrl }) => {
      const trimmedContent = (content ?? '').trim()
      const trimmedUrl = (sourceUrl ?? '').trim()
      const body: Record<string, unknown> = {}
      if (trimmedContent) {
        body.content = content
        body.source_format = normalizeFormat(content, format)
      } else if (format) {
        body.source_format = format
      }
      if (trimmedUrl) body.source_url = trimmedUrl
      const { data } = await apiClient.post<ApiVersionCompareResult>(
        `${BASE}/${integrationId}/versions/compare`,
        body,
      )
      return data
    },
  })
}

export interface SaveApiVersionVariables {
  integrationId: string
  content: string
  format?: ApiSpecSourceFormat
  sourceUrl?: string
  operations?: ApiVersionOperationUpdateItem[]
}

export function useSaveApiVersion() {
  const queryClient = useQueryClient()
  return useMutation<ApiVersionSaveResponse, Error, SaveApiVersionVariables>({
    mutationFn: async ({ integrationId, content, format, sourceUrl, operations }) => {
      const trimmedContent = (content ?? '').trim()
      const trimmedUrl = (sourceUrl ?? '').trim()
      const body: Record<string, unknown> = {
        operations: operations ? toCurationItems(operations) : [],
      }
      if (trimmedContent) {
        body.content = content
        body.source_format = normalizeFormat(content, format)
      } else if (format) {
        body.source_format = format
      }
      if (trimmedUrl) body.source_url = trimmedUrl
      const { data } = await apiClient.post<ApiVersionSaveResponse>(
        `${BASE}/${integrationId}/versions`,
        body as unknown as ApiVersionSaveRequest,
      )
      return data
    },
    onSuccess: (_data, { integrationId }) => {
      invalidateIntegration(queryClient, integrationId)
    },
  })
}

export function useUpdateApiVersionOperations() {
  const queryClient = useQueryClient()
  return useMutation<
    ApiVersionOperationsResult,
    Error,
    { integrationId: string; versionId: string; operations: ApiVersionOperationUpdateItem[] }
  >({
    mutationFn: async ({ integrationId, versionId, operations }) => {
      const { data } = await apiClient.put<ApiVersionOperationsResult>(
        `${BASE}/${integrationId}/versions/${versionId}/operations`,
        { operations: toCurationItems(operations) },
      )
      return data
    },
    onSuccess: (_data, { integrationId }) => {
      invalidateIntegration(queryClient, integrationId)
      invalidateSharedCatalogue(queryClient)
    },
  })
}

export function useSetApiOperationExposure() {
  const queryClient = useQueryClient()
  return useMutation<
    ApiVersionOperationsResult,
    Error,
    {
      integrationId: string
      versionId: string
      operationKey: string
      operationId?: string | null
      isSelected: boolean
      curatedDescription?: string | null
    }
  >({
    mutationFn: async ({
      integrationId,
      versionId,
      operationKey,
      operationId,
      isSelected,
      curatedDescription,
    }) => {
      void operationId
      const item: ApiVersionOperationUpdateItem = {
        operation_key: operationKey,
        is_selected: isSelected,
      }
      if (curatedDescription !== undefined) item.curated_description = curatedDescription
      const { data } = await apiClient.put<ApiVersionOperationsResult>(
        `${BASE}/${integrationId}/versions/${versionId}/operations`,
        { operations: [item] },
      )
      return data
    },
    onSuccess: (_data, { integrationId }) => {
      invalidateIntegration(queryClient, integrationId)
      invalidateSharedCatalogue(queryClient)
    },
  })
}

export function useActivateApiVersion() {
  const queryClient = useQueryClient()
  return useMutation<
    ApiVersionActivationResponse,
    Error,
    { integrationId: string; versionId: string }
  >({
    mutationFn: async ({ integrationId, versionId }) => {
      const { data } = await apiClient.post<ApiVersionActivationResponse>(
        `${BASE}/${integrationId}/versions/${versionId}/activate`,
      )
      return data
    },
    onSuccess: (_data, { integrationId }) => {
      invalidateIntegration(queryClient, integrationId)
      invalidateSharedCatalogue(queryClient)
    },
  })
}

export function useDiscardApiVersion() {
  const queryClient = useQueryClient()
  return useMutation<unknown, Error, { integrationId: string; versionId: string }>({
    mutationFn: async ({ integrationId, versionId }) => {
      const { data } = await apiClient.post(
        `${BASE}/${integrationId}/versions/${versionId}/discard`,
      )
      return data
    },
    onSuccess: (_data, { integrationId }) => {
      invalidateIntegration(queryClient, integrationId)
    },
  })
}

export interface ApiOperationTestResult {
  success: boolean
  result?: Record<string, unknown> | null
  error?: string | null
  raw_response?: Record<string, unknown> | null
}

export interface ApiOperationTestVariables {
  integrationId: string
  versionId: string
  operationKey: string
  sessionId?: string | null
  toolInput: Record<string, unknown>
}

/** Try one operation against the configured sessions (draft or active version). */
export function useTestApiOperation() {
  return useMutation<ApiOperationTestResult, Error, ApiOperationTestVariables>({
    mutationFn: async ({
      integrationId,
      versionId,
      operationKey,
      sessionId,
      toolInput,
    }) => {
      const { data } = await apiClient.post<ApiOperationTestResult>(
        `${BASE}/${integrationId}/versions/${versionId}/operations/test`,
        {
          operation_key: operationKey,
          session_id: sessionId ?? null,
          tool_input: toolInput,
        },
      )
      return data
    },
  })
}
