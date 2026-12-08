import { screen, within } from '@testing-library/react'
import { render } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, test, vi } from 'vitest'
import type { AdminStage, AdminStep, OnboardingDetail } from '../api/types'
import OnboardingDetailPage from '../admin/OnboardingDetail'
import { PortalScreen } from '../portal/PortalPage'
import { mockFetch, renderRoute, step as portalStep, view } from '../test/helpers'
import StepsBuilder, { type BuilderValue } from './StepsBuilder'
import { describeCondition, followRenames, prepare, sourcesForStage, sourcesForStep, type SectionDoc, type StepDoc } from './doc'

const PICK: StepDoc = {
  key: 'pick', type: 'form', title: 'Pick agents', section: 'setup',
  config: { fields: [{ key: 'agents', label: 'Which agents?', type: 'multiselect', options: ['Outbound', 'Inbound'] }, { key: 'note', label: 'Note', type: 'text' }] },
}
const OUT: StepDoc = { key: 'out_flow', type: 'form', title: 'Outbound flow', section: 'outbound', config: { fields: [{ key: 'name', label: 'Name', type: 'text' }] } }
const SECTIONS: SectionDoc[] = [{ key: 'setup', title: 'Setup', signoff: false }, { key: 'outbound', title: 'Outbound agent', signoff: false }]

const card = (title: string) => screen.getAllByRole('button').find((b) => b.classList.contains('step-item-title') && b.textContent?.startsWith(title))!

function Harness({ spy }: { spy: (v: BuilderValue) => void }) {
  const [value, setValue] = useState<BuilderValue>({ sections: SECTIONS, steps: prepare([PICK, OUT]) })
  return <StepsBuilder value={value} onChange={(v) => { setValue(v); spy(v) }} />
}

describe('branching helpers', () => {
  test('a step may branch only on pick questions before it, and a stage only on earlier stages', () => {
    expect(sourcesForStep(SECTIONS, [PICK, OUT], OUT).map((q) => `${q.step}.${q.field}`)).toEqual(['pick.agents'])  // not the text question
    expect(sourcesForStep(SECTIONS, [PICK, OUT], PICK)).toEqual([])
    expect(sourcesForStage(SECTIONS, [PICK, OUT], SECTIONS[1]).map((q) => q.label)).toEqual(['Which agents?'])
    expect(sourcesForStage(SECTIONS, [PICK, OUT], SECTIONS[0])).toEqual([])
    expect(describeCondition({ step: 'pick', field: 'agents', any_of: ['Outbound', 'Inbound'] }, [PICK])).toBe('“Which agents?” is “Outbound” or “Inbound”')
  })

  test('conditions follow a renamed question key and option', () => {
    const [pick, out] = prepare([PICK, { ...OUT, show_if: { step: 'pick', field: 'agents', any_of: ['Inbound'] } }])
    const renamed: StepDoc = { ...pick, key: 'choose', config: { fields: pick.config.fields.map((f: any) => f.key === 'agents' ? { ...f, key: 'kinds', options: ['Outbound', 'Inbound calls'] } : f) } }
    const sections = [SECTIONS[0], { ...SECTIONS[1], show_if: { step: 'pick', field: 'agents', any_of: ['Outbound'] } }]
    const next = followRenames(pick, renamed, { sections, steps: [renamed, out] })
    expect(next.steps[1].show_if).toEqual({ step: 'choose', field: 'kinds', any_of: ['Inbound calls'] })
    expect(next.sections[1].show_if).toEqual({ step: 'choose', field: 'kinds', any_of: ['Outbound'] })
  })
})

describe('the builder', () => {
  test('a stage can be given only to clients who picked an option, and it says so', async () => {
    const spy = vi.fn()
    render(<Harness spy={spy} />)
    const stage = screen.getByRole('region', { name: 'Stage 2: Outbound agent' })
    expect(within(stage).getByText('Every client gets this stage')).toBeInTheDocument()
    await userEvent.click(within(stage).getByText('Every client gets this stage'))
    await userEvent.click(within(stage).getByLabelText('Only some clients, depending on an earlier answer'))
    expect(within(stage).getByLabelText('When the answer to')).toHaveDisplayValue('Pick agents: Which agents?')
    await userEvent.click(within(stage).getByLabelText('Inbound'))
    await userEvent.click(within(stage).getByLabelText('Outbound'))
    const last = spy.mock.calls.at(-1)![0] as BuilderValue
    expect(last.sections[1].show_if).toEqual({ step: 'pick', field: 'agents', any_of: ['Inbound'] })
    expect(within(stage).getByText('⑂ Only when “Which agents?” is “Inbound”')).toBeInTheDocument()
  })

  test('with nothing earlier to branch on, it says how to make a branch', async () => {
    render(<Harness spy={() => {}} />)
    await userEvent.click(card('Pick agents'))
    expect(screen.getByText(/Every client gets this step. To give it only to some, add a pick-one or pick-several question to an earlier step./)).toBeInTheDocument()
  })

  test('a step condition shows on its card, and unticking every answer is flagged', async () => {
    const spy = vi.fn()
    render(<Harness spy={spy} />)
    await userEvent.click(card('Outbound flow'))
    const item = within(card('Outbound flow').closest('li')!)
    await userEvent.click(item.getByLabelText('Only some clients, depending on an earlier answer'))
    expect(card('Outbound flow')).toHaveTextContent('⑂ only when “Which agents?” is “Outbound”')
    await userEvent.click(item.getByLabelText('Outbound'))
    expect(item.getByRole('alert')).toHaveTextContent('Tick at least one answer.')
  })
})

const adminStep = (over: Partial<AdminStep> = {}): AdminStep => ({
  id: 's1', key: 'pick', type: 'form', title: 'Pick agents', section: 'setup', position: 0, visibility: 'client', status: 'done', assignee_contact_id: null,
  team_assignee_id: null, due_at: null, completed_at: null, config: { fields: [] }, response: null, revisions: 0, files: [], comments: [], applies: true, ...over,
})
const stage = (over: Partial<AdminStage> = {}): AdminStage => ({
  key: 'setup', title: 'Setup', signoff: false, state: 'done', signed_by: null, signed_at: null, progress: { done: 1, total: 1 }, start_on: null, due_on: null, ...over,
})

describe('the overview', () => {
  test('steps an answer leaves out sit apart, say why, and are not in the tracker', async () => {
    const d: OnboardingDetail = {
      id: 'o1', client_id: 'cl1', title: 'Kickoff', layout: 'checklist', status: 'active', started_at: null, completed_at: null,
      last_activity_at: '2026-11-07T00:00:00Z', nudges_paused: false, attention: null, provision_state: null, owner_member_id: null,
      progress: { done: 1, total: 1 }, stages: [stage()],
      steps: [adminStep(), adminStep({ id: 's2', key: 'in_flow', title: 'Inbound flow', section: 'inbound', status: 'pending', applies: false,
        not_applicable: { kind: 'not_needed', reason: 'Shown only when “Which agents?” is “Inbound”.' } })],
    }
    mockFetch({ 'GET /clients': { body: [] }, 'GET /team': { body: { members: [], invites: [], linked: false, in_sync: true, can_manage: false } },
      'GET /org': { body: { role: 'admin' } }, 'GET /onboardings/o1': { body: d } })
    renderRoute(<OnboardingDetailPage />, '/onboardings/:id', '/onboardings/o1')
    const apart = await screen.findByRole('region', { name: /Not needed for this client/ })
    expect(within(apart).getByText('Inbound flow')).toBeInTheDocument()
    expect(within(apart).getByText('Not needed')).toBeInTheDocument()
    await userEvent.click(within(apart).getByRole('button', { name: /Inbound flow/ }))
    expect(within(apart).getByText(/Shown only when “Which agents\?” is “Inbound”\./)).toBeInTheDocument()
    expect(within(screen.getByRole('region', { name: /Setup/ })).queryByText('Inbound flow')).not.toBeInTheDocument()
  })
})

describe('the portal', () => {
  test('the client is told more steps come after their answer', () => {
    const v = view({ steps: [portalStep({ key: 'pick', title: 'Pick agents' })], more_steps_after: ['Pick agents'] })
    renderRoute(<PortalScreen view={v} onChanged={async () => {}} />, '/', '/')
    expect(screen.getByText('A few more steps will appear here after you answer “Pick agents”.')).toBeInTheDocument()
  })

  test('nothing is said when nothing waits on an answer', () => {
    renderRoute(<PortalScreen view={view({})} onChanged={async () => {}} />, '/', '/')
    expect(screen.queryByText(/more steps will appear/)).not.toBeInTheDocument()
  })
})
