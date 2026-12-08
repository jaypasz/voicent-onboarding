import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { ApiError } from '../api/http'
import type { PortalMessage } from '../api/types'
import { Banner } from '../components/Banner'
import { timeAgo } from '../lib/format'
import { useTeamName } from './brand'
import { usePortal } from './session'

/** The client's own conversation with our team: anything they want to ask that isn't about one step. Only theirs: the server
 * never sends another contact's messages. In the admin's preview nothing is loaded or sent. */
export default function Messages({ preview = false }: { preview?: boolean }) {
  const { call, status } = usePortal()
  const team = useTeamName()
  const qc = useQueryClient()
  const list = useQuery({
    queryKey: ['portal-messages'],
    queryFn: () => call<{ messages: PortalMessage[] }>('/portal/messages'),
    enabled: !preview && status === 'ready',
    retry: false,
    refetchInterval: 60_000,
  })
  const [body, setBody] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [sent, setSent] = useState(false)

  async function send(e: FormEvent) {
    e.preventDefault()
    if (!body.trim() || preview) return
    setBusy(true)
    setError(null)
    try {
      const r = await call<{ messages: PortalMessage[] }>('/portal/messages', { body: { body: body.trim() } })
      qc.setQueryData(['portal-messages'], r)
      setBody('')
      setSent(true)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Your message did not send. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  const messages = list.data?.messages ?? []
  return (
    <section className="card portal-messages stack" aria-labelledby="portal-messages-title">
      <h2 id="portal-messages-title">Messages</h2>
      <p className="help">Questions about anything? Write to {team} here.</p>
      {list.isError && <Banner kind="error">Your messages couldn't be loaded. Please refresh the page.</Banner>}
      {messages.length > 0 && (
        <ul className="messages" aria-label="Your messages">
          {messages.map((m) => (
            <li key={m.id} className={`message message-${m.from === 'you' ? 'in' : 'out'}`}>
              <div className="message-meta">{m.from === 'you' ? 'You' : team} · {timeAgo(m.created_at)}</div>
              <div className="message-body">{m.body}</div>
            </li>
          ))}
        </ul>
      )}
      <form onSubmit={send} className="stack">
        <label className="field-group">
          <span>Your message</span>
          <textarea rows={3} value={body} maxLength={2000} disabled={preview} onChange={(e) => { setBody(e.target.value); setSent(false) }} />
        </label>
        {error && <Banner kind="error">{error}</Banner>}
        {sent && <Banner kind="ok">Sent. We'll get back to you here, or by email or text.</Banner>}
        <div className="row">
          <button className="btn btn-primary" disabled={preview || busy || !body.trim()}>{busy ? 'Sending…' : 'Send'}</button>
          {preview && <span className="help">This is a preview: messages can't be sent from here.</span>}
        </div>
      </form>
    </section>
  )
}
