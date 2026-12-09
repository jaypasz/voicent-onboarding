import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Link, MemoryRouter, Route, Routes } from 'react-router'
import { expect, test, vi } from 'vitest'
import { mockFetch, view } from '../test/helpers'
import Messages from './Messages'
import PortalPage from './PortalPage'
import { PortalContext, type PortalApi } from './session'

const message = (body: string) => ({
  id: 'fixture', from: 'team', channel: 'portal', author_label: 'Team',
  body, created_at: '2026-11-20T15:00:00Z',
})

test('switching portal links uses a fresh session and its own message cache', async () => {
  const qc = new QueryClient()
  const { calls } = mockFetch({
    'POST /portal/exchange': (_path, init) => ({
      body: { session: JSON.parse(String(init.body)).token === 'first' ? 'fixture-one' : 'fixture-two', expires_in: 1800 },
    }),
    'GET /portal/onboarding': { body: view() },
    'GET /portal/messages': (_path, init) => ({
      body: { messages: [message((init.headers as Record<string, string>).Authorization === 'Bearer fixture-one' ? 'First contact reply' : 'Second contact reply')] },
    }),
  })
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/c/first']}>
        <Link to="/c/second">Next portal</Link>
        <Routes><Route path="/c/:token" element={<PortalPage />} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  expect(await screen.findByText('First contact reply')).toBeVisible()
  await userEvent.click(screen.getByRole('link', { name: 'Next portal' }))
  expect(screen.queryByText('First contact reply')).not.toBeInTheDocument()
  expect(await screen.findByText('Second contact reply')).toBeVisible()
  expect(calls.filter((c) => c.path === '/portal/messages').map((c) => c.headers.Authorization))
    .toEqual(['Bearer fixture-one', 'Bearer fixture-two'])
})

test('preview and inactive states keep the message pane blank without making requests', async () => {
  const qc = new QueryClient()
  const call = vi.fn(async () => ({ messages: [message('Dummy reply')] }))
  const pane = (status: PortalApi['status'], preview = false) => (
    <QueryClientProvider client={qc}>
      <PortalContext.Provider value={{ status, call: call as PortalApi['call'] }}>
        <Messages preview={preview} />
      </PortalContext.Provider>
    </QueryClientProvider>
  )

  const { rerender } = render(pane('ready'))
  expect(await screen.findByText('Dummy reply')).toBeVisible()
  const count = call.mock.calls.length
  rerender(pane('ready', true))
  expect(screen.queryByText('Dummy reply')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
  rerender(pane('unavailable'))
  expect(screen.queryByText('Dummy reply')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
  expect(call).toHaveBeenCalledTimes(count)
})
