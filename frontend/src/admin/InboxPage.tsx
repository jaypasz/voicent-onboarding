import { Link, useSearchParams } from 'react-router'
import { useInbox, type InboxView } from '../api/admin'
import { LoadError } from '../components/LoadError'
import { timeAgo } from '../lib/format'
import { CHANNEL } from '../lib/inbox'

const VIEWS: { value: InboxView; label: string }[] = [
  { value: 'open', label: 'Open' },
  { value: 'done', label: 'Done' },
  { value: 'all', label: 'All' },
]

/** One conversation per client, on every channel: newest first. Filters live in the address so a view can be shared. */
export default function InboxPage() {
  const [params, setParams] = useSearchParams()
  const view = (VIEWS.find((v) => v.value === params.get('view'))?.value ?? 'open') as InboxView
  const mine = params.get('mine') === '1'
  const unread = params.get('unread') === '1'
  const list = useInbox(view, mine, unread)
  const set = (key: string, value: string | null) => {
    const next = new URLSearchParams(params)
    if (value === null) next.delete(key)
    else next.set(key, value)
    setParams(next, { replace: true })
  }
  const filtered = view !== 'open' || mine || unread

  return (
    <div className="stack">
      <h1>Inbox</h1>
      <div className="row wrap inbox-filters" role="group" aria-label="Show">
        <div className="segmented" role="radiogroup" aria-label="Which conversations">
          {VIEWS.map((v) => (
            <button key={v.value} type="button" role="radio" aria-checked={view === v.value} className={`btn btn-small${view === v.value ? ' is-active' : ''}`}
              onClick={() => set('view', v.value === 'open' ? null : v.value)}>{v.label}</button>
          ))}
        </div>
        <label className="check"><input type="checkbox" checked={mine} onChange={(e) => set('mine', e.target.checked ? '1' : null)} /> Only mine</label>
        <label className="check"><input type="checkbox" checked={unread} onChange={(e) => set('unread', e.target.checked ? '1' : null)} /> Only unread</label>
      </div>
      {list.isError && <LoadError error={list.error} what="the inbox" />}
      {list.isPending && <p>Loading…</p>}
      {list.data && list.data.items.length === 0 && (
        <p className="help">{filtered
          ? 'Nothing here with these filters.'
          : 'No messages yet. When a client writes in their portal, texts back or replies to one of our emails, it shows up here.'}</p>
      )}
      {list.data && list.data.items.length > 0 && (
        <ul className="cards inbox-list" aria-label="Conversations">
          {list.data.items.map((c) => (
            <li key={c.client_id} className={`card conversation-card${c.unread ? ' is-unread' : ''}`}>
              <Link to={`/inbox/${c.client_id}`} className="conversation-link">
                <span className="row between wrap">
                  <strong>{c.client_name}</strong>
                  <span className="help">{c.last_message_at ? timeAgo(c.last_message_at) : ''}</span>
                </span>
                {c.last && (
                  <span className="conversation-preview">
                    <span className="badge"><span aria-hidden="true">{CHANNEL[c.last.channel].glyph}</span> {CHANNEL[c.last.channel].word}</span>{' '}
                    <span>{c.last.direction === 'out' ? 'You' : c.last.author_label}: {c.last.preview}</span>
                  </span>
                )}
                <span className="row wrap help">
                  {c.unread && <span className="badge badge-new"><span aria-hidden="true">●</span> New</span>}
                  {c.status === 'done' && <span className="badge"><span aria-hidden="true">✓</span> Done</span>}
                  <span>{c.assignee ? `With ${c.assignee.name}` : 'Nobody looks after it yet'}</span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
