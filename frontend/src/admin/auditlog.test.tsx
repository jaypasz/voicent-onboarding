import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { describe, expect, test, vi } from 'vitest'
import { ACTIVITY_PAGE } from '../api/admin'
import type { OrgAuditEntry } from '../api/types'
import { dayStart } from '../lib/audit'
import { mockFetch, renderRoute } from '../test/helpers'
import AdminLayout from './AdminLayout'
import AuditLogPage from './AuditLogPage'

vi.mock('../auth/AuthContext', () => ({ useAuth: () => ({ email: 'jay@x.test', signOut: vi.fn() }) }))

const entry = (over: Partial<OrgAuditEntry> = {}): OrgAuditEntry => ({
  id: Math.random().toString(36).slice(2), at: '2026-11-20T15:00:00Z', actor_kind: 'team', actor_id: 'm1', actor_label: 'Morgan', action: 'step.completed',
  category: 'Steps', step_key: 'basics', summary: 'Marked “Company basics” done.', onboarding_id: 'o1', onboarding_title: 'Mini: Acme Plumbing',
  client_id: 'c1', client_name: 'Acme Plumbing', ...over,
})
const base = `GET /audit?limit=${ACTIVITY_PAGE}`
const filters = {
  'GET /audit/filters': { body: {
    actors: [{ kind: 'team', id: 'm1', label: 'Morgan' }, { kind: 'client', id: 'k1', label: 'Pat Owner' }, { kind: 'system', id: null, label: 'Reminders' }],
    categories: [{ key: 'step', label: 'Steps' }, { key: 'team', label: 'Team' }],
  } },
  'GET /clients': { body: [{ id: 'c1', name: 'Acme Plumbing' }] },
}

describe('the audit log page', () => {
  test('lists every change with who, what kind, and links to the client and the onboarding', async () => {
    mockFetch({
      'GET /org': { body: { role: 'admin' } }, ...filters,
      [base]: { body: [
        entry(),
        entry({ id: 'x', actor_kind: 'team', actor_label: 'Morgan', action: 'team.role_changed', category: 'Team', summary: "Changed Sam's role from member to manager.",
          onboarding_id: null, onboarding_title: null, client_id: null, client_name: null }),
      ] },
    })
    renderRoute(<AuditLogPage />, '/audit', '/audit')
    expect(await screen.findByText('Marked “Company basics” done.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Mini: Acme Plumbing' })).toHaveAttribute('href', '/onboardings/o1/activity')
    expect(screen.getByRole('link', { name: 'Acme Plumbing' })).toHaveAttribute('href', '/clients/c1')
    expect(screen.getByText("Changed Sam's role from member to manager.")).toBeInTheDocument()
    expect(screen.getAllByText('(team)')).toHaveLength(2)
  })

  test('filters ask the server and stay in the address', async () => {
    const { calls } = mockFetch({
      'GET /org': { body: { role: 'admin' } }, ...filters,
      [base]: { body: [entry()] },
      [`${base}&actor_kind=client`]: { body: [] },
      [`${base}&actor_kind=client&category=step`]: { body: [] },
      [`${base}&actor_id=m1&category=step`]: { body: [entry()] },
    })
    renderRoute(<AuditLogPage />, '/audit', '/audit')
    await screen.findByText('Marked “Company basics” done.')
    const who = screen.getByLabelText('Who')
    await waitFor(() => expect(within(who).getByRole('option', { name: 'Morgan (team)' })).toBeInTheDocument())
    expect(within(who).queryByRole('option', { name: /Reminders/ })).toBeNull()  // system actors are picked as "The system"
    await userEvent.selectOptions(who, 'kind:client')
    expect(await screen.findByText('Nothing matches these filters.')).toBeInTheDocument()
    await userEvent.selectOptions(screen.getByLabelText('Kind of change'), 'step')
    await userEvent.selectOptions(who, 'id:m1')
    expect(await screen.findByText('Marked “Company basics” done.')).toBeInTheDocument()
    expect(calls.some((c) => c.path === `/audit?limit=${ACTIVITY_PAGE}&actor_id=m1&category=step`)).toBe(true)
    await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Clear filters' })).toBeNull())
  })

  test('a date range is sent as the start of the From day to the start of the day after To', async () => {
    const since = encodeURIComponent(dayStart('2026-11-01'))
    const until = encodeURIComponent(dayStart('2026-11-30', true))
    mockFetch({ 'GET /org': { body: { role: 'admin' } }, ...filters, [`${base}&since=${since}&until=${until}`]: { body: [entry()] } })
    renderRoute(<AuditLogPage />, '/audit', '/audit?from=2026-11-01&to=2026-11-30')
    expect(await screen.findByText('Marked “Company basics” done.')).toBeInTheDocument()
    expect(screen.getByLabelText('From')).toHaveValue('2026-11-01')
  })

  test('From after To says so', async () => {
    mockFetch({ 'GET /org': { body: { role: 'admin' } }, ...filters, [`${base}&since=${encodeURIComponent(dayStart('2026-11-30'))}&until=${encodeURIComponent(dayStart('2026-11-01', true))}`]: { body: [] } })
    renderRoute(<AuditLogPage />, '/audit', '/audit?from=2026-11-30&to=2026-11-01')
    expect(await screen.findByRole('alert')).toHaveTextContent('“From” is after “To”')
  })

  test('someone who is not an admin is told, and nothing is asked of the server', async () => {
    const { calls } = mockFetch({ 'GET /org': { body: { role: 'manager' } }, 'GET /clients': { body: [] } })
    renderRoute(<AuditLogPage />, '/audit', '/audit')
    expect(await screen.findByText(/Only an admin of this organization can see the audit log/)).toBeInTheDocument()
    expect(calls.some((c) => c.path.startsWith('/audit'))).toBe(false)
  })
})

describe('the menu', () => {
  const renderMenu = (role: string) => {
    mockFetch({
      'GET /me': { body: { id: 'u', email: 'jay@x.test', kind: 'user', superuser: false, orgs: [{ id: 'org-a', name: 'Acme', account_type: 'direct', role }] } },
      'GET /org': { body: { id: 'org-a', name: 'Acme', role, brand: { name: 'Acme', logo_url: null, primary_color: null, accent_color: null } } },
      'GET /notifications': { body: { unread: 0, items: [] } },
    })
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/']}><Routes><Route element={<AdminLayout />}><Route index element={<p>Home</p>} /></Route></Routes></MemoryRouter>
      </QueryClientProvider>,
    )
  }

  test('shows the audit log to an admin', async () => {
    renderMenu('admin')
    expect(await screen.findByRole('link', { name: 'Audit log' })).toHaveAttribute('href', '/audit')
  })

  test('hides it from everyone else', async () => {
    renderMenu('member')
    await screen.findByRole('link', { name: 'Settings' })
    await waitFor(() => expect(screen.queryByRole('link', { name: 'Audit log' })).toBeNull())
  })
})
