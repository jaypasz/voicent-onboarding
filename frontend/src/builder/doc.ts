// The template document the builder edits. Same shape as backend/app/templates/schema.json; the server validates it again.
import type { Condition } from '../api/types'
import { UPLOAD_TYPES } from '../lib/uploads'

export type { Condition }

export type Layout = 'focus' | 'checklist'
export type FieldType = 'text' | 'textarea' | 'select' | 'multiselect' | 'phone' | 'email' | 'url' | 'date' | 'checkbox'

/** Builder-only bookkeeping, stripped before anything is sent: a stable id for React, and whether the key may still follow the wording. */
export interface Meta {
  _uid?: string
  _fresh?: boolean
}

export interface FieldDoc extends Meta {
  key: string
  label: string
  type: FieldType
  required?: boolean
  help?: string
  options?: string[]
}

/** A section is a stage. Unless `signoff` is false, our team signs it off before the next stage opens to the client. */
export interface SectionDoc {
  key: string
  title: string
  signoff?: boolean
  /** Only for clients whose earlier answer includes one of these options. */
  show_if?: Condition | null
}

export const needsSignoff = (s: SectionDoc): boolean => s.signoff !== false

/** Steps regrouped so each stage's steps sit together, in stage order; steps outside a stage go last. Order inside a stage is kept. */
export function byStage(sections: SectionDoc[], steps: StepDoc[]): StepDoc[] {
  const rank = new Map(sections.map((s, i) => [s.key, i]))
  const r = (s: StepDoc) => rank.get(s.section ?? '') ?? sections.length
  return steps.map((s, i) => ({ s, i })).sort((a, b) => r(a.s) - r(b.s) || a.i - b.i).map((x) => x.s)
}

export interface StepDoc extends Meta {
  key: string
  type: string
  title: string
  description?: string
  section?: string
  visibility?: 'client' | 'internal'
  assignee_role?: string
  due_offset_days?: number | null
  config: Record<string, any>
  /** Only for clients whose earlier answer includes one of these options. */
  show_if?: Condition | null
  /** Links shown with the step (a Loom, a Figma file, a Drive folder). */
  resources?: ResourceDoc[]
}

export interface ResourceDoc extends Meta {
  label?: string
  url: string
}

export const MAX_RESOURCES = 10

export interface TemplateDoc {
  name: string
  slug: string
  version?: number
  description?: string
  layout: Layout
  nudge_after_days?: number
  on_complete?: 'none' | 'provision_voicent_workspace'
  sections: SectionDoc[]
  steps: StepDoc[]
}

export interface StepKind {
  type: string
  label: string
  help: string
  make: () => Record<string, any>
}

/** What can be dragged in. Declared-but-unbuilt types (credential_share, payment_link) are left out, as the server refuses them. */
export const STEP_KINDS: StepKind[] = [
  { type: 'form', label: 'Form', help: 'Questions the client answers', make: () => ({ fields: [{ _fresh: true, key: 'your_answer', label: 'Your answer', type: 'text', required: true }] }) },
  { type: 'upload', label: 'File upload', help: 'Documents, logos, photos', make: () => ({ accept: ['pdf', 'png', 'jpg'], max_files: 5 }) },
  { type: 'approval', label: 'Approval', help: 'The client signs off on something', make: () => ({ deliverable: { kind: 'text', text: '' } }) },
  { type: 'book_call', label: 'Book a call', help: 'A link to your booking page', make: () => ({ url: '', duration_minutes: 30 }) },
  { type: 'connect', label: 'Connect an account', help: 'Record that access was given', make: () => ({ provider: 'account', label: 'Your account', access_mode: 'delegated' }) },
  { type: 'task', label: 'Task', help: 'Something to do, for the client or for you', make: () => ({ audience: 'client', checklist: [] }) },
  { type: 'info_video', label: 'Watch or read', help: 'A Loom, video, Figma file or doc', make: () => ({ url: '' }) },
]

export const kindOf = (type: string): StepKind | undefined => STEP_KINDS.find((k) => k.type === type)

export const FIELD_TYPES: { type: FieldType; label: string }[] = [
  { type: 'text', label: 'Short text' }, { type: 'textarea', label: 'Long text' }, { type: 'email', label: 'Email' }, { type: 'phone', label: 'Phone' },
  { type: 'url', label: 'Web address' }, { type: 'date', label: 'Date' }, { type: 'select', label: 'Pick one' }, { type: 'multiselect', label: 'Pick several' },
  { type: 'checkbox', label: 'Tick box' },
]

export const UPLOAD_EXTENSIONS = Object.keys(UPLOAD_TYPES).sort()

/** A key the server accepts (^[a-z][a-z0-9_]{0,63}$), made from a title. */
export function toKey(text: string, fallback = 'step'): string {
  let k = text.toLowerCase().normalize('NFKD').replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '')
  if (!/^[a-z]/.test(k)) k = `${fallback}_${k}`.replace(/_+$/, '')
  return k.slice(0, 64).replace(/_+$/, '') || fallback
}

/** A slug the server accepts (^[a-z0-9][a-z0-9-]{0,79}$). */
export function toSlug(text: string): string {
  return text.toLowerCase().normalize('NFKD').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 80).replace(/-+$/, '')
}

export function uniqueKey(base: string, taken: Iterable<string>): string {
  const used = new Set(taken)
  if (!used.has(base)) return base
  for (let n = 2; ; n++) {
    const k = `${base.slice(0, 60)}_${n}`
    if (!used.has(k)) return k
  }
}

let counter = 0
export const uid = (): string => `u${++counter}`

const withFieldUids = (s: StepDoc): StepDoc =>
  s.type === 'form' && Array.isArray(s.config?.fields) ? { ...s, config: { ...s.config, fields: s.config.fields.map((f: FieldDoc) => ({ ...f, _uid: f._uid ?? uid() })) } } : s

/** Ready for the builder: every step and question gets an id. Nothing loaded from the server is fresh. */
export const prepare = (steps: StepDoc[]): StepDoc[] => steps.map((s) => withFieldUids({ ...s, _uid: s._uid ?? uid() }))

function strip<T extends Meta>(x: T): Omit<T, keyof Meta> {
  const { _uid: _a, _fresh: _b, ...rest } = x
  return rest
}

/** Exactly what the server expects: no builder bookkeeping. */
export function clean(steps: StepDoc[]): StepDoc[] {
  return steps.map((s) => {
    const out = strip(s) as StepDoc
    if (s.type === 'form' && Array.isArray(s.config?.fields)) out.config = { ...s.config, fields: s.config.fields.map((f: FieldDoc) => strip(f)) }
    if (s.resources) {
      // A row left blank is dropped; an empty label is left out, so the server names the link by what it is.
      out.resources = s.resources.filter((r) => r.url.trim() || r.label?.trim()).map((r) => {
        const { label, url } = strip(r) as ResourceDoc
        return label?.trim() ? { label: label.trim(), url: url.trim() } : { url: url.trim() }
      })
    }
    return out
  })
}

export function newStep(type: string, taken: Iterable<string>): StepDoc {
  const kind = kindOf(type)
  const title = kind ? kind.label : 'New step'
  return withFieldUids({
    _uid: uid(), _fresh: true,
    key: uniqueKey(toKey(title), taken), type, title, description: '', section: '', visibility: isInternal({ type, config: kind ? kind.make() : {} }) ? 'internal' : 'client',
    assignee_role: '', due_offset_days: null, config: kind ? kind.make() : {},
  })
}

/** Only a task for the team is hidden from the client; every other step is theirs. */
export const isInternal = (s: { type: string; config?: Record<string, any> }): boolean => s.type === 'task' && s.config?.audience === 'team'

/** A step's visibility follows its type and, for a task, who it is for, as the server enforces. */
export function withVisibility(s: StepDoc): StepDoc {
  return { ...s, visibility: isInternal(s) ? 'internal' : 'client' }
}

export function move<T>(list: T[], from: number, to: number): T[] {
  const out = list.slice()
  const [item] = out.splice(from, 1)
  out.splice(to, 0, item)
  return out
}

// ---------------------------------------------------------------- branching (show_if)

/** A question a condition can branch on: a pick-one or pick-several question of a form. */
export interface PickQuestion {
  step: string
  stepTitle: string
  field: string
  label: string
  options: string[]
}

/** The pick questions in these steps, in order. */
export function pickQuestions(steps: StepDoc[]): PickQuestion[] {
  return steps.flatMap((s) => s.type === 'form' && Array.isArray(s.config?.fields)
    ? (s.config.fields as FieldDoc[]).filter((f) => (f.type === 'select' || f.type === 'multiselect') && f.options?.length)
      .map((f) => ({ step: s.key, stepTitle: s.title, field: f.key, label: f.label, options: f.options ?? [] }))
    : [])
}

/** What a step may branch on: pick questions of the steps before it (the server checks the same rule). */
export function sourcesForStep(sections: SectionDoc[], steps: StepDoc[], step: StepDoc): PickQuestion[] {
  const ordered = byStage(sections, steps)
  return pickQuestions(ordered.slice(0, ordered.indexOf(step)))
}

/** What a stage may branch on: pick questions in the stages before it. */
export function sourcesForStage(sections: SectionDoc[], steps: StepDoc[], stage: SectionDoc): PickQuestion[] {
  const earlier = new Set(sections.slice(0, sections.indexOf(stage)).map((s) => s.key))
  return pickQuestions(byStage(sections, steps).filter((s) => earlier.has(s.section ?? '')))
}

/** The condition in words: “Which agents?” is “Outbound” or “Inbound”. */
export function describeCondition(c: Condition, steps: StepDoc[]): string {
  const q = pickQuestions(steps).find((x) => x.step === c.step && x.field === c.field)
  const said = c.any_of.map((o) => `“${o}”`)
  const either = said.length > 1 ? `${said.slice(0, -1).join(', ')} or ${said[said.length - 1]}` : said[0] ?? ''
  return `“${q?.label ?? c.field}” is ${either}`
}

/** Is this condition still pointing at a real question and options? */
export function conditionOk(c: Condition, sources: PickQuestion[]): boolean {
  const q = sources.find((x) => x.step === c.step && x.field === c.field)
  return !!q && c.any_of.length > 0 && c.any_of.every((o) => q.options.includes(o))
}

/** A new step or question takes its key from its wording, and options can be renamed: keep every condition pointing at the same
 * question and option after an edit of `before` into `after`. Option renames are matched by position. */
export function followRenames(before: StepDoc, after: StepDoc, value: { sections: SectionDoc[]; steps: StepDoc[] }): { sections: SectionDoc[]; steps: StepDoc[] } {
  const fieldsOf = (s: StepDoc): FieldDoc[] => (s.type === 'form' && Array.isArray(s.config?.fields) ? s.config.fields : [])
  const oldFields = new Map(fieldsOf(before).map((f) => [f._uid, f]))
  const fix = (c: Condition | null | undefined): Condition | null | undefined => {
    if (!c || c.step !== before.key) return c
    const old = [...oldFields.values()].find((f) => f.key === c.field)
    const now = old && fieldsOf(after).find((f) => f._uid === old._uid)
    if (!now) return { ...c, step: after.key }
    const renamed = (o: string) => {
      const i = (old.options ?? []).indexOf(o)
      return i >= 0 && (old.options ?? []).length === (now.options ?? []).length ? (now.options ?? [])[i] : o
    }
    return { step: after.key, field: now.key, any_of: c.any_of.map(renamed) }
  }
  const same = (a: Condition | null | undefined, b: Condition | null | undefined) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
  const steps = value.steps.map((s) => { const c = fix(s.show_if); return same(c, s.show_if) ? s : { ...s, show_if: c } })
  const sections = value.sections.map((s) => { const c = fix(s.show_if); return same(c, s.show_if) ? s : { ...s, show_if: c } })
  return { sections, steps }
}
