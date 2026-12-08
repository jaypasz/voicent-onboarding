import { Link, useSearchParams } from 'react-router'
import { useAuditFilters, useAuditLog, useClients, useOrgSettings } from '../api/admin'
import { LoadError } from '../components/LoadError'
import { WHO, byDay, clockTime, dayStart } from '../lib/audit'

const KINDS = ['team', 'client', 'system'] as const

/** Every change in the organization, for its admins. Filters live in the address, so a filtered view can be shared. */
export default function AuditLogPage() {
  const org = useOrgSettings()
  const isAdmin = org.data?.role === 'admin'
  const [params, setParams] = useSearchParams()
  const who = params.get('who') ?? ''
  const client = params.get('client') ?? ''
  const kind = params.get('kind') ?? ''
  const from = params.get('from') ?? ''
  const to = params.get('to') ?? ''
  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    setParams(next, { replace: true })
  }
  const filters: Record<string, string> = {
    actor_kind: who.startsWith('kind:') ? who.slice(5) : '',
    actor_id: who.startsWith('id:') ? who.slice(3) : '',
    client_id: client,
    category: kind,
    since: from ? dayStart(from) : '',
    until: to ? dayStart(to, true) : '',
  }
  const q = useAuditLog(filters, isAdmin)
  const options = useAuditFilters(isAdmin)
  const clients = useClients()

  if (org.isPending) return <p>Loading…</p>
  if (org.isError) return <LoadError error={org.error} what="your organization" />
  if (!isAdmin) {
    return (
      <section className="stack">
        <h1>Audit log</h1>
        <p>Only an admin of this organization can see the audit log. Each onboarding's own history is on its Activity tab.</p>
      </section>
    )
  }
  const rows = q.data?.pages.flat() ?? []
  const filtered = Object.values(filters).some(Boolean)
  const badRange = from && to && from > to
  return (
    <section className="stack" aria-labelledby="audit-h">
      <div>
        <h1 id="audit-h">Audit log</h1>
        <p className="help">Every change in this organization, by whom and when: your team, clients, and what the system did by itself. Entries can't be edited or deleted. What a client wrote is never shown here.</p>
      </div>
      <fieldset className="audit-filters">
        <legend>Narrow it down</legend>
        <label className="field-group"><span>Who</span>
          <select value={who} onChange={(e) => set('who', e.target.value)}>
            <option value="">Everyone</option>
            {KINDS.map((k) => <option key={k} value={`kind:${k}`}>{k === 'team' ? 'Anyone on our team' : k === 'client' ? 'Any client' : 'The system'}</option>)}
            {(options.data?.actors ?? []).filter((a) => a.id).map((a) => (
              <option key={`${a.kind}:${a.id}`} value={`id:${a.id}`}>{a.label} ({WHO[a.kind].word.toLowerCase()})</option>
            ))}
          </select>
        </label>
        <label className="field-group"><span>Client</span>
          <select value={client} onChange={(e) => set('client', e.target.value)}>
            <option value="">All clients</option>
            {(clients.data ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        </label>
        <label className="field-group"><span>Kind of change</span>
          <select value={kind} onChange={(e) => set('kind', e.target.value)}>
            <option value="">Everything</option>
            {(options.data?.categories ?? []).map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
          </select>
        </label>
        <label className="field-group"><span>From</span>
          <input type="date" value={from} max={to || undefined} onChange={(e) => set('from', e.target.value)} />
        </label>
        <label className="field-group"><span>To</span>
          <input type="date" value={to} min={from || undefined} onChange={(e) => set('to', e.target.value)} />
        </label>
        {filtered && <button type="button" className="btn" onClick={() => setParams(new URLSearchParams(), { replace: true })}>Clear filters</button>}
      </fieldset>
      {badRange && <p className="field-error" role="alert">✕ “From” is after “To”, so nothing can match. Pick a From day on or before the To day.</p>}
      {q.isPending ? <p>Loading…</p> : q.isError ? <LoadError error={q.error} what="the audit log" /> : (
        <>
          {rows.length === 0 && <p className="help">{filtered ? 'Nothing matches these filters.' : 'Nothing recorded yet.'}</p>}
          {byDay(rows).map(([d, items]) => (
            <section key={d} className="activity-day" aria-label={d}>
              <h2>{d}</h2>
              <ol className="activity">
                {items.map((r) => (
                  <li key={r.id} className={`activity-item activity-${r.actor_kind}`}>
                    <time dateTime={r.at}>{clockTime(r.at)}</time>
                    <span className="activity-who"><span aria-hidden="true">{WHO[r.actor_kind].glyph}</span> {r.actor_label} <span className="help">({WHO[r.actor_kind].word.toLowerCase()})</span></span>
                    <span className="activity-what">{r.summary}</span>
                    <span className="activity-where help">
                      {r.category}
                      {r.client_id && r.client_name && <> · <Link to={`/clients/${r.client_id}`}>{r.client_name}</Link></>}
                      {r.onboarding_id && r.onboarding_title && <> · <Link to={`/onboardings/${r.onboarding_id}/activity`}>{r.onboarding_title}</Link></>}
                    </span>
                  </li>
                ))}
              </ol>
            </section>
          ))}
          {q.hasNextPage && (
            <button type="button" className="btn" disabled={q.isFetchingNextPage} onClick={() => void q.fetchNextPage()}>
              {q.isFetchingNextPage ? 'Loading…' : 'Show older'}
            </button>
          )}
        </>
      )}
    </section>
  )
}
