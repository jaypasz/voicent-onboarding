import type { Channel, ThreadItem } from '../api/types'

/** Every channel is a glyph plus a word, never a colour alone. */
export const CHANNEL: Record<Channel | 'comment', { glyph: string; word: string }> = {
  portal: { glyph: '▣', word: 'Portal' },
  sms: { glyph: '✆', word: 'Text' },
  email: { glyph: '✉', word: 'Email' },
  comment: { glyph: '❝', word: 'Step comment' },
}

/** What happened to a message our team sent. */
export const SEND_STATE: Record<string, { glyph: string; word: string }> = {
  sent: { glyph: '✓', word: 'Sent' },
  queued: { glyph: '◷', word: 'Waiting for daytime where they are' },
  sending: { glyph: '…', word: 'Sending' },
  failed: { glyph: '✕', word: "Didn't send" },
}

export const CHANNELS: Channel[] = ['email', 'sms', 'portal']

/** The channel to answer a contact on: the one they last wrote to us on, if we can still reach them there; else email, a text,
 * then the portal. */
export function defaultChannel(contactId: string, items: ThreadItem[], reach: Record<Channel, string | null>): Channel {
  const last = items.find((i) => i.kind === 'message' && i.direction === 'in' && i.contact?.id === contactId)
  if (last && last.kind === 'message' && !reach[last.channel]) return last.channel
  return CHANNELS.find((c) => !reach[c]) ?? 'portal'
}
