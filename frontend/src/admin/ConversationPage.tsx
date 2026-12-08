import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router'
import { useConversation, useOrgSettings, useSendMessage, useTeam, useUpdateConversation } from '../api/admin'
import { ApiError } from '../api/http'
import type { Channel, ConversationThread, ThreadItem } from '../api/types'
import { Banner } from '../components/Banner'
import { LoadError } from '../components/LoadError'
import { dayHeading } from '../lib/audit'
import { CHANNEL, CHANNELS, SEND_STATE, defaultChannel } from '../lib/inbox'
import { memberLabel } from '../lib/team'

const time = (iso: string) => new Date(iso).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })

/** Everything said with one client, on every channel, oldest at the top, with the reply box under it. */
export default function ConversationPage() {
  const { clientId = '' } = useParams()
  const thread = useConversation(clientId)
  const settings = useOrgSettings()
  const update = useUpdateConversation(clientId)
  const canWrite = settings.data?.role !== 'viewer'
  const marked = useRef(false)

  // opening an unread conversation reads it (once; "Mark unread" stays as you left it)
  useEffect(() => {
    if (!marked.current && canWrite && thread.data?.conversation.unread) {
      marked.current = true
      update.mutate({ read: true })
    }
  }, [thread.data?.conversation.unread, canWrite, update])

  if (thread.isError) return <LoadError error={thread.error} what="this conversation" />
  if (!thread.data) return <p>Loading…</p>
  const t = thread.data
  return (
    <div className="stack conversation">
      <p><Link to="/inbox">← Inbox</Link></p>
      <div className="row between wrap">
        <h1><Link to={`/clients/${t.client.id}`}>{t.client.name}</Link></h1>
        {canWrite && <Controls thread={t} clientId={clientId} />}
      </div>
      <Timeline items={t.items} more={t.more} />
      {canWrite ? <Composer thread={t} clientId={clientId} /> : <p className="help">You can read this conversation but not answer it.</p>}
    </div>
  )
}

function Controls({ thread, clientId }: { thread: ConversationThread; clientId: string }) {
  const update = useUpdateConversation(clientId)
  const team = useTeam()
  const c = thread.conversation
  return (
    <div className="row wrap conversation-controls">
      <span className="badge">{c.status === 'done' ? <><span aria-hidden="true">✓</span> Done</> : <><span aria-hidden="true">○</span> Open</>}</span>
      <button type="button" className="btn btn-small" disabled={update.isPending} onClick={() => update.mutate({ status: c.status === 'done' ? 'open' : 'done' })}>
        {c.status === 'done' ? 'Reopen' : 'Mark done'}
      </button>
      <button type="button" className="btn btn-small" disabled={update.isPending || c.unread} onClick={() => update.mutate({ read: false })}>Mark unread</button>
      <label className="field-group inline">
        <span>Looked after by</span>
        <select value={c.assignee?.id ?? ''} disabled={update.isPending || !team.data}
          onChange={(e) => update.mutate({ assignee_id: e.target.value || null })}>
          <option value="">Nobody</option>
          {team.data?.members.map((m) => <option key={m.id} value={m.id}>{memberLabel(m)}</option>)}
        </select>
      </label>
      {update.isError && <Banner kind="error">{update.error.message}</Banner>}
    </div>
  )
}

function Timeline({ items, more }: { items: ThreadItem[]; more: boolean }) {
  if (!items.length) return <p className="help">Nothing said yet. Write the first message below.</p>
  const days: [string, ThreadItem[]][] = []
  for (const i of [...items].reverse()) {
    const d = dayHeading(i.created_at)
    if (days.at(-1)?.[0] === d) days.at(-1)![1].push(i)
    else days.push([d, [i]])
  }
  return (
    <section aria-label="Messages" className="timeline">
      {more && <p className="help">Showing the latest {items.length}.</p>}
      {days.map(([day, rows]) => (
        <div key={day}>
          <h2 className="day-heading">{day}</h2>
          <ul className="messages">
            {rows.map((i) => <Item key={`${i.kind}-${i.id}`} item={i} />)}
          </ul>
        </div>
      ))}
    </section>
  )
}

function Item({ item }: { item: ThreadItem }) {
  const ch = CHANNEL[item.channel]
  const who = item.direction === 'in' ? (item.kind === 'message' ? item.contact?.name ?? item.author_label : item.author_label) : item.author_label || 'Our team'
  return (
    <li className={`message message-${item.direction}`}>
      <div className="message-meta">
        <strong>{who}</strong>
        {item.kind === 'message' && item.direction === 'out' && item.contact && <> to {item.contact.name}</>}
        {' · '}<span className="badge"><span aria-hidden="true">{ch.glyph}</span> {ch.word}</span>
        {' · '}{time(item.created_at)}
      </div>
      {item.kind === 'message' && item.subject && <div className="help">Subject: {item.subject}</div>}
      <div className="message-body">{item.body}</div>
      {item.kind === 'comment' && (
        <div className="help">On “{item.step.title}” in <Link to={`/onboardings/${item.onboarding.id}`}>{item.onboarding.title}</Link>. Answer it there.</div>
      )}
      {item.kind === 'message' && item.direction === 'out' && SEND_STATE[item.status] && (
        <div className={`help send-state send-${item.status}`}>
          <span aria-hidden="true">{SEND_STATE[item.status].glyph}</span> {SEND_STATE[item.status].word}
          {item.status === 'failed' && item.reason ? `: ${item.reason}` : ''}
        </div>
      )}
    </li>
  )
}

function Composer({ thread, clientId }: { thread: ConversationThread; clientId: string }) {
  const send = useSendMessage(clientId)
  const contacts = thread.contacts
  const [contactId, setContactId] = useState(contacts[0]?.id ?? '')
  const contact = contacts.find((c) => c.id === contactId)
  const [picked, setPicked] = useState<Channel | null>(null)
  const channel: Channel = picked && contact && !contact.reach[picked] ? picked : contact ? defaultChannel(contact.id, thread.items, contact.reach) : 'portal'
  const [body, setBody] = useState('')
  const [notice, setNotice] = useState<{ kind: 'ok' | 'warn' | 'error'; text: string } | null>(null)

  if (!contacts.length) return <p className="help">This client has no contacts yet. <Link to={`/clients/${clientId}`}>Add one</Link> to write to them.</p>

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!body.trim() || !contact) return
    setNotice(null)
    try {
      const r = await send.mutateAsync({ contact_id: contact.id, channel, body: body.trim() })
      setBody('')
      if (r.status === 'queued') setNotice({ kind: 'warn', text: r.reason })
      else if (r.status === 'failed') setNotice({ kind: 'error', text: `It didn't send: ${r.reason}` })
      else if (channel === 'portal') setNotice({ kind: 'ok', text: `${contact.name} will see it next time they open their link.` })
    } catch (err) {
      setNotice({ kind: 'error', text: err instanceof ApiError ? err.message : "The message didn't send." })
    }
  }

  return (
    <form className="card stack composer" onSubmit={submit} aria-label="Write a message">
      <div className="row wrap">
        <label className="field-group">
          <span>To</span>
          <select value={contactId} onChange={(e) => { setContactId(e.target.value); setPicked(null) }}>
            {contacts.map((c) => <option key={c.id} value={c.id}>{c.name}{c.role ? ` (${c.role})` : ''}</option>)}
          </select>
        </label>
        <fieldset className="channel-pick">
          <legend>By</legend>
          {CHANNELS.map((c) => (
            <label key={c} className={`check${contact?.reach[c] ? ' is-disabled' : ''}`}>
              <input type="radio" name="channel" value={c} checked={channel === c} disabled={!!contact?.reach[c]} onChange={() => setPicked(c)} />
              <span aria-hidden="true">{CHANNEL[c].glyph}</span> {CHANNEL[c].word}
            </label>
          ))}
        </fieldset>
      </div>
      {contact && CHANNELS.filter((c) => contact.reach[c]).map((c) => (
        <p key={c} className="help">{CHANNEL[c].word}: {contact.reach[c]}</p>
      ))}
      <label className="field-group">
        <span>Message</span>
        <textarea rows={4} value={body} maxLength={2000} onChange={(e) => setBody(e.target.value)} />
      </label>
      {notice && <Banner kind={notice.kind}>{notice.text}</Banner>}
      <div className="row wrap between">
        <span className="help">
          {channel === 'sms' && 'Texts never go out at night where they are; one written then waits for the morning.'}
          {channel === 'email' && (thread.reply_address ? 'Their reply comes back to this conversation.' : 'Their reply goes to your own email address.')}
          {channel === 'portal' && 'They see it in their portal, under Messages.'}
        </span>
        <button className="btn btn-primary" disabled={send.isPending || !body.trim()}>{send.isPending ? 'Sending…' : 'Send'}</button>
      </div>
    </form>
  )
}
