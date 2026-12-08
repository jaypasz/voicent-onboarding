import type { TemplateDoc } from '../builder/doc'
export type StepStatus = 'pending' | 'in_progress' | 'done' | 'skipped'
export type OnboardingStatus = 'draft' | 'active' | 'paused' | 'completed' | 'archived'
export type Layout = 'focus' | 'checklist'
export type StepType = 'form' | 'upload' | 'connect' | 'book_call' | 'approval' | 'task' | string

export interface Progress {
  done: number
  total: number
}

export interface Comment {
  id: string
  author_kind: 'client' | 'admin'
  author_label: string
  body: string
  client_visible?: boolean
  created_at: string
}

export interface FileRef {
  id: string
  name: string
  size: number
  content_type?: string
}

export interface FormField {
  key: string
  label: string
  type: 'text' | 'textarea' | 'select' | 'multiselect' | 'phone' | 'email' | 'url' | 'date' | 'checkbox'
  required?: boolean
  help?: string
  options?: string[]
}

// ------------------------------------------------------------------ client portal

/** A link from another tool, as the server describes it. `embed_url` is built by the server from the ids it parsed, never the
 * address the template gave; null when the provider can't be shown inside a page (it is then a link). */
export interface ExternalLink {
  provider: 'loom' | 'youtube' | 'vimeo' | 'figma' | 'google_doc' | 'google_sheet' | 'google_slides' | 'google_drive' | 'notion' | 'link' | string
  kind: string
  href: string
  embed_url: string | null
}

export interface Resource extends ExternalLink {
  label: string
}

export interface PortalStep {
  key: string
  type: StepType
  title: string
  description: string
  section: string
  position: number
  status: StepStatus
  due_at: string | null
  /** The day work on it is planned to start (YYYY-MM-DD). */
  start_on?: string | null
  /** The due day where the client is (YYYY-MM-DD). */
  due_on?: string | null
  /** In a stage that opens once the one before it is signed off: readable, not answerable. */
  locked?: boolean
  config: Record<string, any>
  /** Links shown with the step. */
  resources?: Resource[]
  /** What a "Watch or read" step shows. */
  media?: ExternalLink | null
  assignee: { id: string; name: string; is_you: boolean } | null
  can_write: boolean
  response: Record<string, any> | null
  files: FileRef[]
  comments: Comment[]
}

export interface PortalView {
  title: string
  layout: Layout
  status: OnboardingStatus
  client_name: string
  contact: { id: string; name: string }
  sections: { key: string; title: string }[]
  /** The sections as stages, with where each stands for this client. Worked out from their own steps only. */
  stages?: PortalStage[]
  progress: Progress
  steps: PortalStep[]
  /** Titles of the client's own steps whose answer brings in more steps for them ("more steps appear after you answer this"). */
  more_steps_after?: string[]
  /** Whose portal this is. A reseller's clients see the reseller, never Voicent. */
  brand?: Brand
}

/** waiting: everything of theirs is finished and it waits on our sign-off. */
export type PortalStageState = 'locked' | 'open' | 'waiting' | 'signed_off' | 'done'

export interface PortalStage {
  key: string
  title: string
  signoff: boolean
  state: PortalStageState
}

/** ready: every step is finished and it waits for a sign-off. */
export type StageState = 'locked' | 'open' | 'ready' | 'signed_off' | 'done'

export interface AdminStage {
  key: string
  title: string
  signoff: boolean
  state: StageState
  signed_by: string | null
  signed_at: string | null
  progress: Progress
  /** The earliest start and the latest due day of its steps. */
  start_on: string | null
  due_on: string | null
}

export interface Brand {
  name: string
  logo_url: string | null
  primary_color: string | null
  accent_color: string | null
}

/** The admin's read-only view of what a client sees. */
export interface PreviewView extends PortalView {
  preview: true
  contacts: { id: string; name: string; role: string }[]
}

// ------------------------------------------------------------------ admin

export interface Contact {
  id: string
  client_id: string
  name: string
  email: string
  phone: string
  role: string
  sms_consent: boolean
  sms_consent_source: string
}

export interface Client {
  id: string
  name: string
  kind: 'trades' | 'agency' | 'msp' | 'other'
  status: 'active' | 'archived'
  notes: string
  timezone: string
  created_at: string
  /** Set when marked as a paying customer. Only paying clients get a Voicent workspace. */
  paying_since: string | null
  /** Jay's call that a prospect is lost or has gone quiet. Every other stage is worked out by the server. */
  outcome: 'lost' | 'stalled' | null
  stage: Stage
  contacts: Contact[]
}

export type Stage = 'lead' | 'onboarding' | 'won' | 'lost' | 'stalled'

export interface Task {
  id: string
  client_id: string
  title: string
  assignee_id: string | null
  due_on: string | null
  done_at: string | null
  created_at: string
}

/** A team task that sits in an onboarding's flow. */
export interface TeamStepTask {
  onboarding_id: string
  key: string
  title: string
  client_id: string
  status: StepStatus
  team_assignee_id: string | null
  due_at: string | null
}

export interface TemplateSummary {
  id: string
  name: string
  slug: string
  current_version: number
  archived: boolean
}

export interface TemplateDetail extends TemplateSummary {
  document: TemplateDoc
  versions: number[]
  new_version?: boolean
}

export type Attention = 'nudges_exhausted' | 'unreachable' | null
export type ProvisionState = 'pending' | 'delivered' | 'failed' | null

export interface OnboardingSummary {
  id: string
  client_id: string
  title: string
  layout: Layout
  status: OnboardingStatus
  started_at: string | null
  completed_at: string | null
  last_activity_at: string
  nudges_paused: boolean
  attention: Attention
  provision_state: ProvisionState
  /** The team member who looks after it. */
  owner_member_id?: string | null
  progress: Progress
}

/** Show a step or a stage only when the latest answer to an earlier pick-one or pick-several question includes one of these options. */
export interface Condition {
  step: string
  field: string
  any_of: string[]
}

export interface AdminStep {
  id: string
  key: string
  type: StepType
  title: string
  section: string
  position: number
  visibility: 'client' | 'internal'
  /** Who on our side follows this step up. Never shown to the client. */
  team_assignee_id?: string | null
  status: StepStatus
  assignee_contact_id: string | null
  due_at: string | null
  /** The due day where the client is (YYYY-MM-DD): what the calendar shows. */
  due_on?: string | null
  start_on?: string | null
  /** The client can't work on it until an earlier stage is signed off. Our team still can. */
  locked?: boolean
  /** False when an earlier answer leaves this step out (it branches). It then counts like a skipped step and the client never sees it. */
  applies?: boolean
  /** Why it doesn't apply: still waiting for the deciding answer, or that answer leaves it out. Our own words, for the team. */
  not_applicable?: { kind: 'waiting' | 'not_needed'; reason: string } | null
  /** Its stage's condition and its own, if it branches. */
  conditions?: Condition[]
  completed_at: string | null
  config: Record<string, any>
  resources?: Resource[]
  media?: ExternalLink | null
  response: { revision: number; data: Record<string, any>; submitted_by: string; submitted_at: string } | null
  revisions: number
  files: FileRef[]
  comments: Comment[]
}

export interface OnboardingDetail extends OnboardingSummary {
  stages?: AdminStage[]
  /** A sign-off opened a stage and the client is about to be told (by text or email, never at night). */
  stage_notice_pending?: boolean
  steps: AdminStep[]
}

export interface LinkInfo {
  id: string
  contact_id: string
  contact_name: string
  expires_at: string
  revoked_at: string | null
  last_used_at: string | null
  usable: boolean
  url?: string
}

export interface SentOnboarding extends OnboardingDetail {
  links: LinkInfo[]
}

export interface YamlImportResult {
  ok: boolean
  problems: string[]
  id?: string
  new_version?: boolean
  document?: unknown
}

export interface Features {
  sms: boolean
  email: boolean
  reminders: boolean
  aios_sync: boolean
  uploads: boolean
  jobs: boolean
  provisioning: boolean
}

export interface NudgeResult {
  contact: string
  status: 'sent' | 'failed' | 'skipped' | 'later' | 'would_send'
  channel: 'sms' | 'email' | null
  reason: string
}

export interface NudgeRow {
  id: string
  contact: string
  channel: 'sms' | 'email'
  status: 'queued' | 'sent' | 'failed'
  round: number
  kind: 'stalled' | 'manual'
  at: string
  error: string
}

export interface SyncState {
  enabled: boolean
  state: 'off' | 'not_sent' | 'synced' | 'failing' | 'pending'
  project_id: string | null
  log: { at: string; status: string; detail: string }[]
  result?: { ok: boolean; state: string; message: string; changes: number }
}

export interface ProvisionStatus {
  enabled: boolean
  wanted: boolean
  /** unpaid: finished, but a workspace is only asked for once the client is marked as paying. */
  state: 'not_wanted' | 'off' | 'waiting' | 'unpaid' | 'pending' | 'delivered' | 'failed'
  workspace_id: string | null
  client_id: string
  paying: boolean
  attempts: number
  next_attempt_at: string | null
  delivered_at: string | null
  error: string
  log: { at: string; status: string; detail: string }[]
  result?: { ok: boolean; state: string; message: string }
}

/** An onboarding's own copy of its template, for the step builder. */
export interface OnboardingDocument {
  document: TemplateDoc
  /** False only for an archived onboarding. */
  editable: boolean
  /** Already sent to the client: saved changes are live at once. */
  sent: boolean
  locked: string[]
  /** Which version of the steps this screen is looking at; sent back so a stale save is refused. */
  etag: string
  /** The client will be told about earlier edits once the batch has been quiet for a few minutes. */
  client_notice_pending: boolean
}

export interface TemplateCheck {
  ok: boolean
  problems: string[]
}

export type Role = 'admin' | 'manager' | 'member' | 'viewer'

export interface OrgChoice {
  id: string
  name: string
  account_type: 'direct' | 'reseller'
  role: Role
}

export interface Me {
  id: string
  email: string
  kind: 'user' | 'service' | 'local'
  superuser: boolean
  orgs: OrgChoice[]
}

export interface OrgSettings {
  id: string
  name: string
  slug: string
  account_type: 'direct' | 'reseller'
  /** Linked to a Voicent tenant: logo and colours are set in Voicent-App, not here. */
  linked: boolean
  role: Role
  brand: Brand
  logo_url: string | null
  brand_name: string
  email_from_name: string
  reply_to_email: string
  sms_from: string
  email_from_preview: string | null
}

export interface TeamMember {
  id: string
  email: string
  name: string
  role: Role
  source: 'voicent' | 'local'
  is_you: boolean
  notify_email: boolean | null
}

export interface Team {
  /** Linked to a Voicent tenant: people and roles come from Voicent-App. */
  linked: boolean
  in_sync: boolean
  can_manage: boolean
  me: string | null
  members: TeamMember[]
  invites: { id: string; email: string; role: Role; invited_by: string; created_at: string }[]
}

export interface AppNotification {
  id: string
  kind: string
  text: string
  onboarding_id: string | null
  /** Set for news about a client's conversation: the inbox page it opens. */
  client_id?: string | null
  step_key: string
  read: boolean
  created_at: string
}

/** One entry of an onboarding's audit trail: who changed what, and when. Our own wording; never what a client typed. */
export interface AuditEntry {
  id: string
  at: string
  actor_kind: 'team' | 'client' | 'system'
  actor_label: string
  action: string
  step_key: string
  summary: string
  /** A change to the client (a contact, being marked paying) rather than to this onboarding. */
  about_client: boolean
}

/** An entry of the org-wide audit log: an AuditEntry plus where it happened. */
export interface OrgAuditEntry extends Omit<AuditEntry, 'about_client'> {
  actor_id: string | null
  category: string
  onboarding_id: string | null
  onboarding_title: string | null
  client_id: string | null
  client_name: string | null
}

export interface AuditFilters {
  actors: { kind: AuditEntry['actor_kind']; id: string | null; label: string }[]
  categories: { key: string; label: string }[]
}

// ------------------------------------------------------------------ the inbox

export type Channel = 'portal' | 'sms' | 'email'

/** For each channel: null if we can write to this contact on it, else why not (the server's own words). */
export type Reach = Record<Channel, string | null>

export interface ConversationState {
  status: 'open' | 'done'
  unread: boolean
  last_message_at: string | null
  assignee: { id: string; name: string } | null
}

export interface InboxItem extends ConversationState {
  client_id: string
  client_name: string
  last: { direction: 'in' | 'out'; channel: Channel; author_label: string; preview: string; status: string } | null
}

export interface ThreadMessage {
  kind: 'message'
  id: string
  direction: 'in' | 'out'
  channel: Channel
  author_label: string
  contact: { id: string; name: string } | null
  subject: string
  body: string
  /** received | queued (a text waiting for daytime) | sending | sent | failed */
  status: string
  reason: string
  created_at: string
  sent_at: string | null
  onboarding: { id: string; title: string } | null
}

export interface ThreadComment {
  kind: 'comment'
  id: string
  direction: 'in' | 'out'
  channel: 'comment'
  author_label: string
  body: string
  created_at: string
  onboarding: { id: string; title: string }
  step: { key: string; title: string }
}

export type ThreadItem = ThreadMessage | ThreadComment

export interface ConversationThread {
  client: { id: string; name: string; timezone: string }
  conversation: ConversationState
  reply_address: string | null
  contacts: { id: string; name: string; role: string; email: string; phone: string; reach: Reach }[]
  /** Newest first. */
  items: ThreadItem[]
  more: boolean
}

/** One message in the portal, between our team and this contact. */
export interface PortalMessage {
  id: string
  from: 'you' | 'team'
  channel: Channel
  author_label: string
  body: string
  created_at: string
}
