/**
 * SkillEditor — tool descriptions are hidden by default and available from a
 * per-tool help icon. The checkbox must not toggle when the help icon is used.
 */
import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}))

const { TOOLS, SERVERS, ROLES } = vi.hoisted(() => {
  const tool = {
    id: 't1',
    name: 'supabase____run_sql',
    original_name: 'run_sql',
    description: 'Run a SQL query against the tenant database',
    server_id: 's1',
    server_slug: 'supabase',
    server_name: 'Supabase',
    input_schema: null,
  }
  return {
    TOOLS: [tool] as unknown[],
    SERVERS: [{ id: 's1', slug: 'supabase', name: 'Supabase' }] as unknown[],
    ROLES: [] as unknown[],
  }
})

vi.mock('../hooks/useMcpServers', () => ({
  useAllTools: () => ({ data: TOOLS, isLoading: false }),
  useMcpServers: () => ({ data: SERVERS, isLoading: false }),
}))

vi.mock('../hooks/useSkills', () => ({
  useSkillRoles: () => ({ data: ROLES, isLoading: false }),
}))

vi.mock('../api/apiClient', () => ({
  default: { get: vi.fn().mockResolvedValue({ data: [] }) },
}))

import { SkillEditor } from '../components/agents/SkillEditor'

function renderEditor() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <SkillEditor
        open
        skill={null}
        mode="create"
        onClose={vi.fn()}
        onSaved={vi.fn()}
      />
    </QueryClientProvider>,
  )
}

describe('SkillEditor — tool help', () => {
  it('shows only the tool name until the help icon is opened', async () => {
    renderEditor()

    // Tool selection lives in its own dialog opened from the editor.
    fireEvent.click(screen.getByText('skills.editor.selectTools'))
    await waitFor(() => {
      expect(screen.getByText('supabase____run_sql')).toBeDefined()
    })
    // The description is not rendered inline by default.
    expect(
      screen.queryByText('Run a SQL query against the tenant database'),
    ).toBeNull()

    fireEvent.click(screen.getByTestId('skill-tool-help-t1'))
    await waitFor(() => {
      expect(
        screen.getByText('Run a SQL query against the tenant database'),
      ).toBeDefined()
    })
  })

  it('does not toggle the tool checkbox when the help icon is clicked', async () => {
    renderEditor()
    fireEvent.click(screen.getByText('skills.editor.selectTools'))
    await waitFor(() => {
      expect(screen.getByTestId('skill-tool-help-t1')).toBeDefined()
    })
    const checkbox = screen
      .getByText('supabase____run_sql')
      .closest('label')
      ?.querySelector('input') as HTMLInputElement
    expect(checkbox.checked).toBe(false)
    fireEvent.click(screen.getByTestId('skill-tool-help-t1'))
    expect(checkbox.checked).toBe(false)
  })
})
