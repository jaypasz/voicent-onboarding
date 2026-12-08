import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, test, vi } from 'vitest'
import type { ConversationThread, InboxItem, PortalMessage, ThreadItem } from '../api/types'
import Messages from '../portal/Messages'
import { mockFetch, renderRoute } from '../test/helpers'
import ConversationPage from './ConversationPage'
import InboxPage from './InboxPage'
import NotificationsPage from './NotificationsPage'

const item = (over: Partial<InboxItem> = {}): InboxItem => ({
  client_id: 'c1', client_name: 'Acme Plumbing', status: 'open', unread: true, last_message_at: '2026-11-20T15:00:00Z', assignee: null,
  last: { direction: 'in', channel: 'sms', author_label: 'Pat Owner', preview: 'Running late, will finish tonight', status: 'received' }, ...over,
})

const msg = (over: Partial<Extract<ThreadItem, { kind: 'message' }>> = {}): ThreadItem => ({
  kind: 'message', id: Math.random().toString(36).slice(2), direction: 'in', channel: 'sms', author_label: 'Pat Owner',
  contact: { id: 'k1', name: 'Pat Owner' }, subject: '', body: 'Running late', status: 'received', reason: '',
  created_at: '2026-11-20T15:00:00Z', sent_at: null, onboarding: { id: 'o1', title: 'Kick-off' }, ...over,
})

const thread = (over: Partial<ConversationThread> = {}): ConversationThread => ({
  client: { id: 'c1', name: 'Acme Plumbing', timezone: 'America/New_York' },
  conversation: { status: 'open', unread: false, last_message_at: '2026-11-20T15:00:00Z', assignee: null },
  reply_address: 'reply+abc@reply.test',
  contacts: [
    { id: 'k1', name: 'Pat Owner', role: 'owner', email: 'pat@acme.test', phone: '555', reach: { portal: null, email: null, sms: null } },
    { id: 'k2', name: 'Ivy IT', role: 'it', email: 'ivy@acme.test', phone: '', reach: { portal: null, email: null, sms: 'No phone number for them.' } },
  ],
  items: [msg()],
  more: false,
  ...over,
})

const team = { body: { linked: false, in_sync: true, can_manage: true, me: 'm1', invites: [], members: [{ id: 'm1', name: 'Morgan', email: 'm@t.test', role: 'admin' }] } }

describe('the inbox list', () => {
  test('shows each client once with the last message as a glyph and a word, and what is new', async () => {
    mockFetch({ 'GET /inbox?view=open': { body: { unread: 1, items: [item(), item({ client_id: 'c2', client_name: 'Beta', unread: false, assignee: { id: 'm1', name: 'Morgan' },
      last: { direction: 'out', channel: 'email', author_label: 'Morgan', preview: 'Friday works', status: 'sent' } })] } } })
    renderRoute(<InboxPage />, '/inbox', '/inbox')
    const acme = (await screen.findByRole('link', { name: /Acme Plumbing/ }))
    expect(acme).toHaveAttribute('href', '/inbox/c1')
    expect(within(acme).getByText('Text')).toBeInTheDocument()
    expect(within(acme).getByText('Pat Owner: Running late, will finish tonight')).toBeInTheDocument()
    expect(within(acme).getByText('New')).toBeInTheDocument()
    const beta = screen.getByRole('link', { name: /Beta/ })
    expect(within(beta).getByText('You: Friday works')).toBeInTheDocument()
    expect(within(beta).getByText('With Morgan')).toBeInTheDocument()
    expect(within(beta).queryByText('New')).toBeNull()
  })

  test('filters ask the server and an empty filtered list says so', async () => {
    const { calls } = mockFetch({
      'GET /inbox?view=open': { body: { unread: 0, items: [] } },
      'GET /inbox?view=done': { body: { unread: 0, items: [] } },
      'GET /inbox?view=done&mine=true': { body: { unread: 0, items: [] } },
    })
    renderRoute(<InboxPage />, '/inbox', '/inbox')
    expect(await screen.findByText(/No messages yet/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('radio', { name: 'Done' }))
    await userEvent.click(screen.getByLabelText('Only mine'))
    expect(await screen.findByText('Nothing here with these filters.')).toBeInTheDocument()
    expect(calls.map((c) => c.path)).toContain('/inbox?view=done&mine=true')
  })
})

describe('a conversation', () => {
  test('reads oldest first, links a step comment to its onboarding, and opening it marks it read once', async () => {
    const { calls } = mockFetch({
      'GET /clients/c1/conversation': { body: thread({ conversation: { status: 'open', unread: true, last_message_at: null, assignee: null }, items: [
        msg({ body: 'Second', created_at: '2026-11-20T16:00:00Z' }),
        { kind: 'comment', id: 'cm', direction: 'in', channel: 'comment', author_label: 'Pat Owner', body: 'First', created_at: '2026-11-20T15:00:00Z',
          onboarding: { id: 'o1', title: 'Kick-off' }, step: { key: 'basics', title: 'Company basics' } },
      ] }) },
      'GET /org': { body: { role: 'admin' } },
      'GET /team': team,
      'PATCH /clients/c1/conversation': { body: { status: 'open', unread: false, last_message_at: null, assignee: null } },
    })
    renderRoute(<ConversationPage />, '/inbox/:clientId', '/inbox/c1')
    const list = await screen.findByRole('region', { name: 'Messages' })
    const bodies = within(list).getAllByText(/^(First|Second)$/).map((e) => e.textContent)
    expect(bodies).toEqual(['First', 'Second'])
    expect(within(list).getByText('Step comment')).toBeInTheDocument()
    expect(within(list).getByRole('link', { name: 'Kick-off' })).toHaveAttribute('href', '/onboardings/o1')
    await waitFor(() => expect(calls.filter((c) => c.method === 'PATCH')).toHaveLength(1))
    expect(calls.find((c) => c.method === 'PATCH')!.body).toEqual({ read: true })
  })

  test('answers on the channel they wrote on, says why a channel is off, and says when a text waits for morning', async () => {
    const { calls } = mockFetch({
      'GET /clients/c1/conversation': { body: thread() },
      'GET /org': { body: { role: 'admin' } },
      'GET /team': team,
      'POST /clients/c1/conversation/messages': { status: 201, body: { id: 'x', status: 'queued', channel: 'sms', reason: "It's night where they are, so this text goes in the morning." } },
    })
    renderRoute(<ConversationPage />, '/inbox/:clientId', '/inbox/c1')
    const form = await screen.findByRole('form', { name: 'Write a message' })
    expect(within(form).getByRole('radio', { name: /Text/ })).toBeChecked()  // Pat last wrote by text
    await userEvent.selectOptions(within(form).getByLabelText('To'), 'k2')
    expect(within(form).getByRole('radio', { name: /Text/ })).toBeDisabled()
    expect(within(form).getByText('Text: No phone number for them.')).toBeInTheDocument()
    expect(within(form).getByRole('radio', { name: /Email/ })).toBeChecked()
    await userEvent.selectOptions(within(form).getByLabelText('To'), 'k1')
    await userEvent.type(within(form).getByLabelText('Message'), 'See you at 9')
    await userEvent.click(within(form).getByRole('button', { name: 'Send' }))
    expect(await within(form).findByText("It's night where they are, so this text goes in the morning.")).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'POST')!.body).toEqual({ contact_id: 'k1', channel: 'sms', body: 'See you at 9' })
  })

  test("a send the server refuses shows the server's reason", async () => {
    mockFetch({
      'GET /clients/c1/conversation': { body: thread() },
      'GET /org': { body: { role: 'admin' } },
      'GET /team': team,
      'POST /clients/c1/conversation/messages': { status: 409, body: { detail: "They haven't agreed to texts." } },
    })
    renderRoute(<ConversationPage />, '/inbox/:clientId', '/inbox/c1')
    const form = await screen.findByRole('form', { name: 'Write a message' })
    await userEvent.type(within(form).getByLabelText('Message'), 'Hi')
    await userEvent.click(within(form).getByRole('button', { name: 'Send' }))
    expect(await within(form).findByText("They haven't agreed to texts.")).toBeInTheDocument()
  })

  test('our failed and waiting messages say so in words', async () => {
    mockFetch({
      'GET /clients/c1/conversation': { body: thread({ items: [
        msg({ direction: 'out', channel: 'email', author_label: 'Morgan', body: 'Hello', status: 'failed', reason: 'The email service refused it (status 422).' }),
      ] }) },
      'GET /org': { body: { role: 'admin' } },
      'GET /team': team,
    })
    renderRoute(<ConversationPage />, '/inbox/:clientId', '/inbox/c1')
    expect(await screen.findByText(/Didn't send: The email service refused it \(status 422\)\./)).toBeInTheDocument()
  })

  test('a viewer reads it but has no reply box and marks nothing read', async () => {
    const { calls } = mockFetch({
      'GET /clients/c1/conversation': { body: thread({ conversation: { status: 'open', unread: true, last_message_at: null, assignee: null } }) },
      'GET /org': { body: { role: 'viewer' } },
    })
    renderRoute(<ConversationPage />, '/inbox/:clientId', '/inbox/c1')
    expect(await screen.findByText('You can read this conversation but not answer it.')).toBeInTheDocument()
    expect(screen.queryByRole('form', { name: 'Write a message' })).toBeNull()
    expect(calls.some((c) => c.method !== 'GET')).toBe(false)
  })
})

describe('around the app', () => {
  test('a notification about a message opens the conversation', async () => {
    mockFetch({ 'GET /notifications': { body: { unread: 1, items: [
      { id: 'n1', kind: 'message', text: 'Pat Owner at Acme Plumbing sent a message by text.', onboarding_id: null, client_id: 'c1', step_key: '', read: false, created_at: '2026-11-20T15:00:00Z' },
    ] } } })
    renderRoute(<NotificationsPage />, '/notifications', '/notifications')
    expect(await screen.findByRole('link', { name: 'Pat Owner at Acme Plumbing sent a message by text.' })).toHaveAttribute('href', '/inbox/c1')
  })
})

describe('messages in the portal', () => {
  const mine: PortalMessage[] = [
    { id: '1', from: 'you', channel: 'portal', author_label: 'Pat Owner', body: 'Can we talk Friday?', created_at: '2026-11-20T15:00:00Z' },
    { id: '2', from: 'team', channel: 'email', author_label: 'Morgan', body: 'Friday works.', created_at: '2026-11-20T16:00:00Z' },
  ]

  test('shows their own conversation and sends a new message', async () => {
    const call = vi.fn(async (path: string, opts?: { body?: unknown }) => {
      if (path === '/portal/messages' && !opts) return { messages: mine }
      return { messages: [...mine, { id: '3', from: 'you', channel: 'portal', author_label: 'Pat Owner', body: 'Great', created_at: '2026-11-20T17:00:00Z' }] }
    })
    renderRoute(<Messages />, '/c/:token', '/c/t', { call: call as never })
    expect(await screen.findByText('Can we talk Friday?')).toBeInTheDocument()
    expect(screen.getByText('Friday works.')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Your message'), 'Great')
    await userEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByText('Great')).toBeInTheDocument()
    expect(call).toHaveBeenCalledWith('/portal/messages', { body: { body: 'Great' } })
  })

  test('in the preview nothing is loaded or sent', async () => {
    const call = vi.fn()
    renderRoute(<Messages preview />, '/c/:token', '/c/t', { call: call as never })
    expect(screen.getByText(/messages can't be sent from here/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
    expect(call).not.toHaveBeenCalled()
  })
})
