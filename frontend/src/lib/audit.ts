import type { AuditEntry } from '../api/types'

/** How each kind of actor is shown: a glyph and a word, never colour alone. */
export const WHO: Record<AuditEntry['actor_kind'], { glyph: string; word: string }> = {
  team: { glyph: '●', word: 'Team' },
  client: { glyph: '◆', word: 'Client' },
  system: { glyph: '⚙', word: 'System' },
}

export const dayHeading = (iso: string) => new Date(iso).toLocaleDateString(undefined, { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' })
export const clockTime = (iso: string) => new Date(iso).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit', second: '2-digit' })

/** Entries (newest first) in runs of one day each. */
export function byDay<T extends { at: string }>(rows: T[]): [string, T[]][] {
  const out: [string, T[]][] = []
  for (const r of rows) {
    const d = dayHeading(r.at)
    if (out.at(-1)?.[0] === d) out.at(-1)![1].push(r)
    else out.push([d, [r]])
  }
  return out
}

/** A calendar day picked in the browser (YYYY-MM-DD) as the instant it starts where the browser is; `after` gives the next day's start. */
export function dayStart(day: string, after = false): string {
  const [y, mo, d] = day.split('-').map(Number)
  return new Date(y, mo - 1, d + (after ? 1 : 0)).toISOString()
}
