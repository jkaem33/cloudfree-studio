// @vitest-environment jsdom
/** The pages behind "Help and overview": self-check, overview and packages. The tour has its own file. */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { setLang } from '../i18n'
import { rememberTour } from '../lib/tour'
import { MODELS_PAGE_EVENT } from '../state/models'
import { openMore, type MorePage } from '../state/more'
import { DrawingView } from './Diagram'
import { MoreDialogs } from './MoreDialogs'
import { checkReport, type CheckFinding, type CheckView } from './SelfCheck'

const { calls, answers, downloads } = vi.hoisted(() => ({
  calls: [] as { path: string; body: unknown }[],
  answers: {} as Record<string, unknown>,
  downloads: [] as string[],
}))
vi.mock('../state/studio', async original => ({ ...await original<object>(), useStudio: () => ({ status: { version: '9.9' }, jobs: [], connection: 'online' }) }))
vi.mock('../lib/chatExport', async original => ({ ...await original<object>(), downloadText: (name: string) => downloads.push(name) }))
vi.mock('../api/client', async original => {
  const real = await original<{ api: object }>()
  const json = async (path: string, init?: RequestInit) => {
    calls.push({ path, body: typeof init?.body === 'string' ? JSON.parse(init.body) : init?.body })
    const answer = answers[path]
    if (answer instanceof Error) throw answer
    return typeof answer === 'function' ? answer(calls.at(-1)!.body) : answer
  }
  const request = async (path: string, init?: RequestInit) => {
    await json(path, init)
    return { headers: new Headers({ 'content-disposition': "attachment; filename=x; filename*=UTF-8''B%C3%BCro.cfspack" }), text: async () => '{}' }
  }
  return { ...real, json, request }
})
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let root: Root
const settle = () => act(async () => { for (let i = 0; i < 6; i++) await new Promise((ok) => setTimeout(ok, 0)) })
const frame = () => act(async () => { await new Promise((ok) => requestAnimationFrame(() => setTimeout(ok, 0))) })

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
  calls.length = downloads.length = 0
  for (const key of Object.keys(answers)) delete answers[key]
  setLang('en', { persist: false })
  rememberTour() // the offer is not the subject here
  vi.stubGlobal('matchMedia', (media: string) => ({ media, matches: false, addEventListener() {}, removeEventListener() {} }))
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  root = createRoot(document.body.appendChild(document.createElement('div')))
})
afterEach(() => {
  act(() => root.unmount())
  document.body.innerHTML = ''
  vi.unstubAllGlobals()
})

async function open(page?: MorePage) {
  await act(async () => root.render(<MoreDialogs />))
  if (page) act(() => openMore(page))
  await frame()
  await settle()
}
const dialog = () => document.querySelector<HTMLDialogElement>('dialog.bt-dialog')
const text = () => dialog()?.textContent ?? ''
const buttons = () => [...document.querySelectorAll<HTMLButtonElement>('dialog button')]
const button = (name: string | RegExp) => buttons().find((b) => (typeof name === 'string' ? b.textContent!.trim() === name : name.test(b.textContent!)))!
const click = async (el: HTMLElement) => { act(() => el.click()); await settle() }

// ---- self-check ----

const finding = (over: Partial<CheckFinding> = {}): CheckFinding => ({ id: 'a', check: 'memory', level: 'problem', title: 'Something is off', detail: null, steps: null, fixes: [], ...over })
const view = (...findings: CheckFinding[]): CheckView => ({
  at: '2026-12-30T10:00:00Z',
  checks: [{ id: 'memory', name: 'Memory', state: findings.length ? 'problem' : 'ok' }, { id: 'speech', name: 'Speech', state: 'ok' }],
  findings,
  models_check: { state: 'leer', files: 0 } as never,
})
const fix = (id: string, over = {}) => ({ id, label: `Fix ${id}`, ask: null, open: null, harmless: true, ...over })

it('names what is wrong and repairs it on a click, one or all harmless ones', async () => {
  answers['/api/self-check'] = view(finding({ fixes: [fix('one')] }), finding({ id: 'b', title: 'Another thing', level: 'hint', steps: 'Do this.', fixes: [fix('two')] }))
  answers['/api/self-check/fix'] = (body: { id: string }) => view(...(body.id === 'one' ? [finding({ id: 'b', title: 'Another thing', level: 'hint', fixes: [fix('two')] })] : []))
  await open('check')
  expect(text()).toContain('Something is off')
  expect(text()).toContain('Do this.')
  expect(calls.map((c) => c.path)).toEqual(['/api/self-check'])
  await click(button('Fix one'))
  expect(calls.at(-1)).toEqual({ path: '/api/self-check/fix', body: { id: 'one' } })
  expect(text()).not.toContain('Something is off')
  answers['/api/self-check'] = view(finding({ fixes: [fix('one')] }), finding({ id: 'b', fixes: [fix('two')] }), finding({ id: 'c', fixes: [fix('three', { harmless: false, ask: 'Really?' })] }))
  await click(button(/Check again/))
  calls.length = 0
  await click(button('Repair 2 without risk'))
  expect(calls.map((c) => (c.body as { id: string }).id)).toEqual(['one', 'two'])
})

it('asks before a repair that takes something away, and opens the page where a person decides', async () => {
  answers['/api/self-check'] = view(finding({ fixes: [fix('trash', { harmless: false, ask: 'This empties the bin.' })] }), finding({ id: 'b', fixes: [fix('go', { open: 'models', harmless: false })] }))
  answers['/api/self-check/fix'] = view()
  await open('check')
  await click(button('Fix trash'))
  expect(calls).toHaveLength(1)
  expect(document.body.textContent).toContain('This empties the bin.')
  await click(buttons().filter((b) => b.textContent!.trim() === 'Fix trash').at(-1)!)
  expect(calls.at(-1)!.body).toEqual({ id: 'trash' })
  await click(button(/Check again/))
  const models = vi.fn()
  window.addEventListener(MODELS_PAGE_EVENT, models)
  calls.length = 0
  await click(button('Fix go'))
  expect(calls).toEqual([])
  expect(dialog()).toBeNull()
  expect(models).toHaveBeenCalledTimes(1)
  window.removeEventListener(MODELS_PAGE_EVENT, models)
})

it('says when the browser forbids the microphone', async () => {
  // only this one property: the rest of the browser stays readable for the wording of the hint
  Object.defineProperty(navigator, 'permissions', { value: { query: async () => ({ state: 'denied' }) }, configurable: true })
  try {
    answers['/api/self-check'] = view()
    await open('check')
    expect(text()).toContain('microphone')
  } finally { Reflect.deleteProperty(navigator, 'permissions') }
})

it('copies a report without a private path or address', () => {
  const report = checkReport(view(finding({ detail: 'Wrote to anna@example.com', title: 'Mail' })), '9.9')
  expect(report).toContain('9.9')
  expect(report).toContain('Memory')
  expect(report).not.toContain('anna@example.com')
})

// ---- overview ----

const usage = {
  from: '2026-12-01', to: '2026-12-30',
  totals: { chats: 3, questions: 1200, answers: 1100, images: 0, videos: 4, words_asked: 9000, words_answered: 80000, answer_seconds: 4000, thinking_seconds: 60 },
  unit: 'week', spans: [{ start: '2026-12-21', chats: 1, questions: 2, answers: 2, images: 0, videos: 1 }, { start: '2026-12-28', chats: 2, questions: 3, answers: 3, images: 0, videos: 3 }],
  hours: Array.from({ length: 24 }, (_, h) => (h === 14 ? 9 : 0)), weekdays: [0, 0, 5, 0, 0, 0, 0],
  models: [{ name: 'Qwen', answers: 1000, thinking_seconds: 0, tokens_per_second: 21.5 }], models_unknown: 2,
  skills: [{ name: 'Minutes', count: 4 }], personas: [], projects: [], longest: [{ id: 'x1', title: 'Garden plan', messages: 40, words: 900 }],
}

it('counts when it opens, draws or lists, and opens a long chat', async () => {
  answers['/api/usage?period=weeks12'] = answers['/api/usage?period=year'] = usage
  await open('usage')
  for (const part of ['1,200', 'Wednesday', 'Qwen', '13 words per second', 'Minutes', 'Nothing is sent']) expect(text()).toContain(part)
  expect(document.querySelectorAll('dialog .chart').length).toBe(4) // no images, so no chart about them, but one about videos
  await click(document.querySelector<HTMLInputElement>('.us-bar input[type=checkbox]')!)
  expect(document.querySelectorAll('dialog .chart').length).toBe(0)
  expect(document.querySelectorAll('.us-chart table').length).toBe(4)
  expect(text()).toContain('Videos per week')
  expect(text()).not.toContain('does not keep')
  await click(document.querySelectorAll<HTMLElement>('.us-bar [role=radio]')[2])
  expect(calls.at(-1)!.path).toBe('/api/usage?period=year')
  await click(button('Garden plan'))
  expect([window.location.pathname, dialog()]).toEqual(['/chat/x1', null])
})

it('says so when there is nothing to count, and why when it failed', async () => {
  answers['/api/usage?period=weeks12'] = Error('switched off')
  await open('usage')
  expect(text()).toContain('switched off')
  answers['/api/usage?period=weeks12'] = { ...usage, totals: { ...usage.totals, questions: 0, answers: 0, videos: 0 } }
  await click(button(/again/i))
  expect(document.querySelector('.us-empty')).toBeTruthy()
  expect(document.querySelector('.us-totals')).toBeNull()
})

// ---- packages ----

const contents = {
  sections: [
    { id: 'personas', name: 'Personas', items: [{ key: 'p1', name: 'Editor', text: 'Be brief.' }, { key: 'p2', name: 'Support', text: 'Write to anna@example.com' }] },
    { id: 'skills', name: 'Skills', items: [{ key: 's1', name: 'Minutes', text: 'Write minutes.' }] },
    { id: 'prompts', name: 'Saved prompts', items: [] },
  ],
  undo: null,
}

it('packs only what is ticked and warns of what looks private', async () => {
  answers['/api/pack'] = contents
  await open('pack')
  const boxes = document.querySelectorAll<HTMLInputElement>('.pk-sec input[type=checkbox]')
  expect([...boxes].map((b) => b.checked)).toEqual([false, false, false])
  expect(document.querySelectorAll('.pk-warn')).toHaveLength(1)
  expect(document.querySelector('.pk-warn')!.closest('li')!.textContent).toContain('Support')
  expect(document.querySelector<HTMLButtonElement>('dialog .btn--primary')!.disabled).toBe(true)
  await click(boxes[0])
  await click(boxes[2])
  await click(document.querySelector<HTMLButtonElement>('dialog .btn--primary')!)
  expect(calls.at(-1)).toMatchObject({ path: '/api/pack/export', body: { chosen: { personas: ['p1'], skills: ['s1'] } } })
  expect(downloads).toEqual(['Büro.cfspack'])
})

it('shows what an import would do and changes nothing before the click', async () => {
  answers['/api/pack'] = contents
  answers['/api/pack/read'] = {
    token: 't1', name: 'Office', note: 'For you', studio: '3.6.0', created_at: '2026-12-01T00:00:00Z',
    sections: [
      { id: 'personas', name: 'Personas', both: true, items: [{ name: 'Editor', text: 'Be long.', state: 'exists', here: 'Be brief.' }, { name: 'Cook', text: 'Cook.', state: 'new', here: null }] },
      { id: 'skills', name: 'Skills', both: true, items: [{ name: 'Minutes', text: 'x', state: 'same', here: null }] },
    ],
    left: [{ section: 'skills', name: 'Odd', reason: 'is too long' }],
  }
  answers['/api/pack/apply'] = Error('no memory left')
  await open('pack')
  await click(document.querySelectorAll<HTMLElement>('.us-bar [role=radio]')[1])
  const field = document.querySelector<HTMLInputElement>('dialog input[type=file]')!
  Object.defineProperty(field, 'files', { value: [new File(['{}'], 'a.cfspack')] })
  act(() => { field.dispatchEvent(new Event('change', { bubbles: true })) })
  await settle()
  for (const part of ['Office', 'For you', 'somebody else', 'Be long.', 'Be brief.', 'Odd: is too long']) expect(text()).toContain(part)
  expect(calls.some((c) => c.path === '/api/pack/apply')).toBe(false)
  const select = document.querySelector('dialog select') as HTMLSelectElement
  expect(select.value).toBe('keep')
  act(() => { select.value = 'both'; select.dispatchEvent(new Event('change', { bubbles: true })) })
  await click(document.querySelector<HTMLButtonElement>('dialog .btn--primary')!)
  expect(calls.at(-1)).toEqual({ path: '/api/pack/apply', body: { token: 't1', choices: { personas: ['both', 'add'], skills: ['keep'] }, skills_on: false } })
  // it failed: the choice is still there
  expect(text()).toContain('no memory left')
  expect(select.value).toBe('both')
})

it('settles a large package in one click, and names what stays out, what goes off and what was taken', async () => {
  answers['/api/pack'] = contents
  const skill = (n: number, more = {}) => ({ name: `Skill ${n}`, text: 'x', state: 'exists', here: 'y', on: n < 2, ...more })
  answers['/api/pack/read'] = {
    token: 't2', name: 'Second computer', note: '', studio: '4.0.1', created_at: null,
    sections: [{ id: 'skills', name: 'Skills', both: true, max: 30, room: 1, items: [skill(0), skill(1), skill(2), skill(3, { state: 'new', here: null }), skill(4, { state: 'new', here: null })] }],
    left: [{ section: 'skills', name: 'Skills', reason: 'at most 30', names: ['Offers', 'Travel'], more: 5 }],
  }
  answers['/api/pack/apply'] = {
    added: 1, replaced: 3, failed: [4, 5].map((n) => ({ section: 'skills', name: `Skill ${n}`, reason: 'No room.' })),
    done: [0, 1, 2, 3].map((n) => ({ section: 'Skills', name: `Skill ${n}`, do: n < 3 ? 'replaced' : 'added', off: true })),
  }
  await open('pack')
  await click(document.querySelectorAll<HTMLElement>('.us-bar [role=radio]')[1])
  const field = document.querySelector<HTMLInputElement>('dialog input[type=file]')!
  Object.defineProperty(field, 'files', { value: [new File(['{}'], 'a.cfspack')] })
  act(() => { field.dispatchEvent(new Event('change', { bubbles: true })) })
  await settle()
  expect(text()).toContain('at most 30Offers, Travel, 5 more')
  expect(text()).toContain('There is room for only one more here, at most 30 in all.')
  expect(text()).toContain('You have 3 of them already')
  expect(text()).not.toContain('Switched on now')
  const button = (label: string) => [...document.querySelectorAll<HTMLButtonElement>('dialog button')].find((b) => b.textContent === label)!
  await click(button('Replace all of mine'))
  expect([...document.querySelectorAll<HTMLSelectElement>('dialog select')].map((s) => s.value)).toEqual(['replace', 'replace', 'replace'])
  expect(text()).toContain('Switched on now, off after the import until you have read the new text: Skill 0, Skill 1')
  await click(button('Keep all of mine'))
  expect([...document.querySelectorAll<HTMLSelectElement>('dialog select')].map((s) => s.value)).toEqual(['keep', 'keep', 'keep'])
  await click(document.querySelector<HTMLButtonElement>('dialog .btn--primary')!)
  // for the page that loads next
  const result = JSON.parse(sessionStorage.getItem('studio.pack.result')!).imported
  expect(result.mine).toEqual([0, 1, 2].map((n) => ({ section: 'Skills', name: `Skill ${n}` })))
  expect(result.failed).toHaveLength(3)
  act(() => root.render(null))
  await open()
  for (const part of ['4 entries imported.', 'NewSkills: Skill 3', 'ReplacedSkills: Skill 0, Skill 1, Skill 2', 'Switched offRead them', 'Yours keptSkills: Skill 0', 'No room.Skill 4, Skill 5', 'Offers, Travel, 5 more']) expect(text()).toContain(part)
})

it('opens with the result after the page has loaded again, and offers to take it back', async () => {
  sessionStorage.setItem('studio.pack.result', JSON.stringify({ imported: { added: 2, replaced: 1, failed: [{ name: 'Odd', reason: 'full' }] } }))
  answers['/api/pack'] = { ...contents, undo: { at: '2026-12-30T10:00:00Z', name: 'Office', count: 3 } }
  await open()
  for (const part of ['3', 'Odd: full', 'Office']) expect(text()).toContain(part)
  expect(document.querySelector('.pk-undo button')).toBeTruthy()
  expect(sessionStorage.getItem('studio.pack.result')).toBeNull()
})

// ---- colours ----

it('gives the series of a chart a pattern and a dash with the colours for colour-blind people', () => {
  const series = [{ name: 'x', values: [1, 2] }, { name: 'y', values: [2, 3] }]
  const chart = (type: 'bar' | 'line' | 'pie') => ({ type, title: 'Rent', unit: '', labels: ['a', 'b'], series: type === 'pie' ? series.slice(1) : series })
  const draw = (type: 'bar' | 'line' | 'pie') => {
    act(() => root.render(<DrawingView drawing={{ kind: 'chart', chart: chart(type) }} />))
    return document.querySelector('figure')!.innerHTML
  }
  expect(draw('bar')).not.toContain('<pattern')
  localStorage.setItem('studio.colors', 'safe')
  act(() => { window.dispatchEvent(new Event('studio:theme')) })
  expect(draw('bar')).toMatch(/<pattern.*fill="url\(#/s)
  expect(draw('line')).toContain('stroke-dasharray')
  expect(draw('pie')).toMatch(/fill="url\(#/)
})
