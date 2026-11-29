import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import apiClient from '../api/apiClient'
import type {
  AgentDataType,
  CanonicalSchema,
  DataTypeCreate,
  DataTypeUpdate,
  DataTypeListResponse,
  DataTypeUsageInfo,
  DataTypeValidateSourceRequest,
  DataTypeValidateSourceResponse,
} from '../types'

const DATA_TYPES_KEY = ['data-types'] as const
/** Agent types embed data-type identity/name — must refresh on data-type saves. */
const AGENT_TYPES_KEY = ['agents', 'types'] as const
/** Decision tools resolve schemas from the registry. */
const DECISION_TOOLS_KEY = ['decision-tools'] as const

export interface DataTypeQueryParams {
  page?: number
  page_size?: number
  search?: string
}

function invalidateContractConsumers(queryClient: ReturnType<typeof useQueryClient>) {
  void queryClient.invalidateQueries({ queryKey: DATA_TYPES_KEY })
  void queryClient.invalidateQueries({ queryKey: AGENT_TYPES_KEY })
  void queryClient.invalidateQueries({ queryKey: DECISION_TOOLS_KEY })
}

/**
 * React Query hook: paginated data type list.
 * Calls GET /api/v1/data-types with pagination and optional search params.
 */
export function useDataTypes(params?: DataTypeQueryParams) {
  return useQuery<DataTypeListResponse>({
    queryKey: [...DATA_TYPES_KEY, params ?? {}],
    queryFn: async () => {
      const queryParams: Record<string, string | number> = {}
      if (params?.page !== undefined) queryParams.page = params.page
      if (params?.page_size !== undefined) queryParams.page_size = params.page_size
      if (params?.search) queryParams.search = params.search
      const { data } = await apiClient.get<DataTypeListResponse>('/data-types', {
        params: queryParams,
      })
      return data
    },
  })
}

/**
 * React Query hook: data types with expanded usage info.
 * Calls GET /api/v1/data-types?usage=true.
 * Used by the delete dialog and edit warnings to name every consumer.
 */
export function useDataTypesWithUsage() {
  return useQuery<DataTypeListResponse>({
    queryKey: [...DATA_TYPES_KEY, 'usage'],
    queryFn: async () => {
      const { data } = await apiClient.get<DataTypeListResponse>('/data-types', {
        params: { usage: true },
      })
      return data
    },
  })
}

/**
 * React Query hook: fetch a single data type by ID.
 * The detail response carries the canonical definition, child references and
 * dependents — enough to render both editor views.
 */
export function useDataType(id: string) {
  return useQuery<AgentDataType>({
    queryKey: [...DATA_TYPES_KEY, id],
    queryFn: async () => {
      const { data } = await apiClient.get<AgentDataType>(`/data-types/${id}`)
      return data
    },
    enabled: !!id,
  })
}

/**
 * React Query mutation: create a new data type.
 * Accepts guided ``fields`` or the canonical ``schema`` (source mode); the
 * canonical definition wins server-side when both are supplied.
 * Invalidates data-type, agent-type and decision-tool queries on success.
 */
export function useCreateDataType() {
  const queryClient = useQueryClient()
  return useMutation<AgentDataType, Error, DataTypeCreate>({
    mutationFn: async (payload) => {
      const { data } = await apiClient.post<AgentDataType>('/data-types', payload)
      return data
    },
    onSuccess: () => {
      invalidateContractConsumers(queryClient)
    },
  })
}

/**
 * React Query mutation: update an existing data type.
 * The response carries ``dependent_parents`` for the child-edit warning.
 * Invalidates data-type, agent-type and decision-tool queries on success.
 */
export function useUpdateDataType() {
  const queryClient = useQueryClient()
  return useMutation<AgentDataType, Error, { id: string; payload: DataTypeUpdate }>({
    mutationFn: async ({ id, payload }) => {
      const { data } = await apiClient.put<AgentDataType>(`/data-types/${id}`, payload)
      return data
    },
    onSuccess: () => {
      invalidateContractConsumers(queryClient)
    },
  })
}

/**
 * React Query mutation: delete a data type.
 * The server answers 409 with the named dependents when the type is referenced.
 * Invalidates data-type, agent-type and decision-tool queries on success.
 */
export function useDeleteDataType() {
  const queryClient = useQueryClient()
  return useMutation<void, Error, string>({
    mutationFn: async (id) => {
      await apiClient.delete(`/data-types/${id}`)
    },
    onSuccess: () => {
      invalidateContractConsumers(queryClient)
    },
  })
}

/**
 * Validate-only source definition: POST /data-types/validate-source.
 * Parses and validates a canonical definition without persisting it.
 */
export function useValidateDataTypeSource() {
  return useMutation<DataTypeValidateSourceResponse, Error, DataTypeValidateSourceRequest>({
    mutationFn: async (payload) => {
      const { data } = await apiClient.post<DataTypeValidateSourceResponse>(
        '/data-types/validate-source',
        payload,
      )
      return data
    },
  })
}

/**
 * Fetches the expanded usage info for a single data type (parents, agent types
 * split by input/output, decision tools). Used by the delete confirmation flow.
 */
export async function fetchDataTypeUsage(id: string): Promise<DataTypeUsageInfo> {
  const { data } = await apiClient.get<DataTypeListResponse>('/data-types', {
    params: { usage: true },
  })
  return (
    data.usage?.[id] ?? {
      referencing_agent_types: [],
      output_agent_types: [],
      input_agent_types: [],
      parent_data_types: [],
      decision_tools: [],
      child_references: [],
      total_dependents: 0,
    }
  )
}

/** Convenience export for callers that build a source-mode payload. */
export type { CanonicalSchema }
