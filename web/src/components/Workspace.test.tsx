// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Model } from '../api/models'
import type { Status } from '../api/types'
import { ToastProvider } from './ui'
import { Workspace } from './Workspace'

const broken = vi.hoisted(() => ({ now: false }))
vi.mock('./CompareTexts', async original => {
  const real = await original<typeof import('./CompareTexts')>()
  return { ...real, CompareTexts: (props: Parameters<typeof real.CompareTexts>[0]) => {
    if (broken.now) throw new TypeError('no such field')
    return <real.CompareTexts {...props} />
  } }
})

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

/* The whole workspace window with a fake server: what a person clicks and what is sent. */

const studio = vi.hoisted(() => ({ status: {} as Partial<Status>, connection: 'online' }))
vi.mock('../state/studio', async original => ({ ...await original<object>(), useStudio: () => studio }))

type Sent = { path: string; method: string; body: Record<string, unknown>; signal?: AbortSignal | null }
let sent: Sent[]
let answer: (call: Sent) => unknown
let host: HTMLElement
let root: Root

const chat = (id: string, extra: Partial<Model> = {}) => ({
  id, name: id.toUpperCase(), variant: '4-bit', role: 'chat', roles: ['chat'], state: 'installed', verified: true, supported: true,
  retired: false, requires: [], license: { requires_acceptance: false, accepted: true, name: 'Apache' }, fit: { fit: 'good' },
  size_bytes: 1, recommended: false, active: id === 'alpha', ...extra,
}) as unknown as Model
let models: Model[]

beforeEach(async () => {
  sent = []
  models = [chat('alpha')]
  answer = () => ({ text: 'answer', model: 'alpha', stats: {} })
  studio.status = { diktat: undefined }
  localStorage.clear()
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('fetch', async (path: string, init: RequestInit = {}) => {
    const call = { path, method: init.method ?? 'GET', signal: init.signal,
      body: typeof init.body === 'string' ? JSON.parse(init.body) : {} } as Sent
    if (path === '/api/models') return Response.json({ models, active: { chat: 'alpha' }, jobs: [] })
    if (path === '/api/agent') return Response.json({ runs: [], rounds_max: 6, steps_max: 60, kept: 20 })
    if (path === '/api/agent/states') return Response.json({ states: [] })
    sent.push(call)
    const result = await answer(call)
    return result instanceof Response ? result : Response.json(result ?? [])
  })
  // jsdom has no layout and therefore no scrolling
  Element.prototype.scrollIntoView = () => {}
  Element.prototype.scrollTo = () => {}
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () {
    if (!this.open) return
    this.open = false
    this.dispatchEvent(new Event('close'))
  }
  host = document.createElement('div')
  host.className = 'sidebar-slot'
  document.body.append(host)
  root = createRoot(host)
  await act(async () => root.render(<ToastProvider><Workspace /></ToastProvider>))
  await act(async () => host.querySelector('button')!.click())
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

const dialog = () => document.querySelector<HTMLDialogElement>('dialog.workspace:not(.layer-editor)')!
const all = <T extends HTMLElement>(selector: string, text = '') =>
  Array.from(dialog().querySelectorAll<T>(selector)).filter(e => e.textContent!.includes(text))
const button = (text: string) => all<HTMLButtonElement>('button', text)[0]
const click = (element: HTMLElement) => act(async () => element.click())
const field = (label: string) => all<HTMLLabelElement>('label', label)[0].querySelector<HTMLTextAreaElement>('textarea, input, select')!
/** Types into a controlled field the way a browser does. */
async function type(element: HTMLElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(element), 'value')!.set!
  await act(async () => {
    setter.call(element, value)
    element.dispatchEvent(new Event(element instanceof HTMLSelectElement ? 'change' : 'input', { bubbles: true }))
  })
}
const steps = () => sent.filter(call => call.path === '/api/workspace/step')

it('opens outside the sidebar, so a collapsed sidebar cannot hide the modal', () => {
  expect(dialog().open).toBe(true)
  expect(dialog().closest('.sidebar-slot')).toBeNull()
})

it('ignores close and Escape of the image editor inside it', async () => {
  const notes = () => all<HTMLTextAreaElement>('textarea').find(e => e.maxLength === 1024)!
  await type(notes(), '[60,62,64]')
  const editor = document.querySelector<HTMLDialogElement>('dialog.layer-editor')!
  await click(all('button', 'Image editor')[0])
  await act(async () => editor.close())
  expect(notes().value).toBe('[60,62,64]')

  let finish = (_: unknown) => {}
  answer = call => call.path.endsWith('/step') ? new Promise(resolve => { finish = resolve }) : []
  await type(field('Text or code'), 'source')
  await click(button('Run steps'))
  await act(async () => { editor.dispatchEvent(new Event('cancel', { cancelable: true })) })
  expect(steps()[0].signal!.aborted).toBe(false)
  // Escape asks first: the task can have taken hours
  const confirm = vi.fn(() => false)
  vi.stubGlobal('confirm', confirm)
  await act(async () => { dialog().dispatchEvent(new Event('cancel', { cancelable: true })) })
  expect(steps()[0].signal!.aborted).toBe(false)
  confirm.mockReturnValue(true)
  await act(async () => { dialog().dispatchEvent(new Event('cancel', { cancelable: true })) })
  expect(steps()[0].signal!.aborted).toBe(true)
  await act(async () => finish({ text: '', model: '' }))
})

it('keeps unsaved composer notes when the window is closed and opened again', async () => {
  const notes = () => all<HTMLTextAreaElement>('textarea').find(e => e.maxLength === 1024)!
  await type(notes(), '[60,62,64]')
  await act(async () => dialog().close())
  await act(async () => host.querySelector('button')!.click())
  expect(notes().value).toBe('[60,62,64]')
})

it('switches tabs with Option and a digit, but never takes characters from a field', async () => {
  const press = (target: HTMLElement) => {
    const event = new KeyboardEvent('keydown', { key: '[', code: 'Digit5', altKey: true, bubbles: true, cancelable: true })
    act(() => { target.dispatchEvent(event) })
    return event.defaultPrevented
  }
  const timeline = () => all('.studio-tabs button', 'Timeline')[0].getAttribute('aria-pressed')
  expect(press(field('Text or code'))).toBe(false)
  expect(timeline()).toBe('false')
  expect(press(all('.studio-tabs button')[0])).toBe(true)
  expect(timeline()).toBe('true')
})

/* Models, cut answers, policy, texts and code */

async function reopen() {
  act(() => root.unmount())
  root = createRoot(host)
  await act(async () => root.render(<ToastProvider><Workspace /></ToastProvider>))
  await act(async () => host.querySelector('button')!.click())
}

it('compares models without switching the chosen one, and one that fails does not cost the others', async () => {
  models = [chat('alpha'), chat('beta'), chat('gamma')]
  await reopen()
  answer = call => call.body.model === 'beta'
    ? Response.json({ detail: 'broken model' }, { status: 500 })
    : { text: 'from ' + call.body.model, model: call.body.model, stats: {} }
  await type(field('Text or code'), 'source')
  await type(field('Model for the steps'), 'manual')
  for (const id of ['ALPHA', 'BETA', 'GAMMA']) await click(all<HTMLLabelElement>('label', id + ' ·')[0].querySelector('input')!)
  await click(button('Run steps'))
  expect(steps().map(call => call.body.model)).toEqual(['alpha', 'alpha', 'beta', 'gamma', 'gamma'])
  expect(sent.filter(call => /active|\/api\/models/.test(call.path))).toEqual([])
  const columns = all('.result-columns > section')
  expect(columns.map(column => column.querySelector('h4')!.textContent)).toEqual(['ALPHA · 4-bit', 'BETA · 4-bit', 'GAMMA · 4-bit'])
  expect(columns[1].textContent).toContain('broken model')
  expect(columns[2].textContent).toContain('from gamma')
})

it('marks a cut answer, holds the later steps back and continues where it stopped', async () => {
  answer = call => call.body.so_far ? { text: 'half and whole', model: 'alpha' }
    : call.body.text === 'source' ? { text: 'half', model: 'alpha', truncated: true } : { text: 'list', model: 'alpha' }
  await type(field('Text or code'), 'source')
  await click(button('Run steps'))
  expect(steps()).toHaveLength(1)
  expect(all('.result-cut')[0].textContent).toContain('length limit')
  await click(button('Continue the answer'))
  expect(steps().map(call => [call.body.text, call.body.so_far ?? ''])).toEqual([['source', ''], ['source', 'half'], ['half and whole', '']])
  expect(all('.result-cut')).toHaveLength(0)
  expect(all('article pre').map(e => e.textContent)).toEqual(expect.arrayContaining(['half and whole', 'list']))
})

it('disables what an IT policy forbids, says why and asks for no schedules', async () => {
  studio.status = { protection: { mode: 'enterprise', profile: 'it', tools: [], switchable: false } } as unknown as Partial<Status>
  await reopen()
  await type(field('Text or code'), 'source')
  expect(button('Run steps').disabled).toBe(true)
  const automations = all('summary', 'Automations')[0].parentElement as HTMLDetailsElement
  await act(async () => { automations.open = true; automations.dispatchEvent(new Event('toggle')) })
  expect(sent.filter(call => call.path.includes('schedules'))).toEqual([])
  expect(automations.querySelector('fieldset')).toBeNull()
  expect(automations.textContent).toContain('has not approved')
})

it('keeps graph results of unchanged steps and continues a cut one without repeating the others', async () => {
  answer = call => call.body.so_far ? { text: 'cut done', model: 'alpha' }
    : call.body.instruction === 'two' ? { text: 'cut', model: 'alpha', truncated: true } : { text: 'first', model: 'alpha' }
  const node = (n: number) => all('.flow-node')[n]
  await type(field('Text or code'), 'source')
  await type(node(0).querySelector('textarea')!, 'one')
  await click(button('Run workflow'))
  await click(button('+ Step'))
  expect(node(0).querySelector('pre')!.textContent).toBe('first')
  await type(node(1).querySelector('textarea')!, 'two')
  await click(button('Run workflow'))
  expect(node(1).querySelector('.result-cut')).not.toBeNull()
  await click(button('Continue the answer'))
  expect(steps().slice(-2).map(call => [call.body.instruction, call.body.so_far ?? ''])).toEqual([['two', ''], ['two', 'cut']])
  expect(node(1).querySelector('pre')!.textContent).toBe('cut done')
})

/** Three steps, the second one cut off. */
async function cutFlow(third: string) {
  answer = call => call.body.so_far ? { text: 'two done', model: 'alpha' }
    : call.body.instruction === 'two' ? { text: 'half', model: 'alpha', truncated: true } : { text: call.body.instruction + ' done', model: 'alpha' }
  await type(field('Text or code'), 'source')
  for (const [i, text] of ['one', 'two', third].entries()) {
    if (i) await click(button('+ Step'))
    await type(all('.flow-node')[i].querySelector('textarea')!, text)
  }
  await click(button('Run workflow'))
}
const flowTexts = () => all<HTMLTextAreaElement>('.flow-node textarea').map(e => e.value)

it('continues a cut workflow with the graph on screen, not with the one from the start', async () => {
  await cutFlow('send to all')
  await type(all('.flow-node')[2].querySelector('textarea')!, 'corrected')
  await type(all('.flow-node')[2].querySelectorAll('select')[1], '1')
  await click(button('+ Step'))
  await type(all('.flow-node')[3].querySelector('textarea')!, 'added')
  await click(button('Continue the answer'))
  expect(steps().map(call => [call.body.instruction, call.body.so_far ?? '']))
    .toEqual([['one', ''], ['two', ''], ['two', 'half'], ['corrected', ''], ['added', '']])
  expect(flowTexts()).toEqual(['one', 'two', 'corrected', 'added'])
  expect(all('.flow-node > pre').map(e => e.textContent)).toEqual(['one done', 'two done', 'corrected done', 'added done'])
  expect(all('.flow-node .result-cut')).toHaveLength(0)
})

it('keeps the cut answer of a workflow when continuing it fails', async () => {
  await cutFlow('three')
  // refused at once: step 3 has no instruction
  await type(all('.flow-node')[2].querySelector('textarea')!, '')
  const shown = () => all('.flow-node > pre').map(e => e.textContent)
  expect(shown()).toEqual(['one done', 'half'])
  await click(button('Continue the answer'))
  expect(all('.workspace-bar [role=alert]')[0].textContent).toContain('Check instructions')
  expect(shown()).toEqual(['one done', 'half'])
  // refused by the server
  await type(all('.flow-node')[2].querySelector('textarea')!, 'three')
  const working = answer
  answer = () => Response.json({ detail: 'busy' }, { status: 503 })
  await click(button('Continue the answer'))
  expect(shown()).toEqual(['one done', 'half'])
  // stopped by the person
  answer = call => new Promise((_, reject) => call.signal!.addEventListener('abort', () => reject(call.signal!.reason)))
  await click(button('Continue the answer'))
  await click(button('Stop'))
  expect(shown()).toEqual(['one done', 'half'])
  answer = working
  await click(button('Continue the answer'))
  expect(steps().at(-2)!.body.so_far).toBe('half')
  expect(shown()).toEqual(['one done', 'two done', 'three done'])
})

it('keeps the stages of a finished review while a later step goes on', async () => {
  await cutFlow('three')
  await type(all('.flow-node')[0].querySelector('select')!, 'team')
  await click(button('Run workflow'))
  const stages = () => all('.flow-node')[0].querySelectorAll('details')
  expect(stages()).toHaveLength(4)
  await click(button('Continue the answer'))
  expect(stages()).toHaveLength(4)
  expect(all('.flow-node .result-cut')).toHaveLength(0)
})

it('goes on saving a resumed run after a cut answer was continued', async () => {
  await click(field('Save input, steps'))
  await cutFlow('three')
  // as after a restart: the choice is off again, the saved run is still there
  await click(field('Save input, steps'))
  await click(button('Resume saved run'))
  await click(button('Continue the answer'))
  const run = JSON.parse(localStorage.getItem('studio.flow.recovery.v1')!) as { values: Record<string, string> }
  expect(Object.values(run.values)).toEqual(['one done', 'two done', 'three done'])
})

it('does not save a run nobody asked to save', async () => {
  await cutFlow('three')
  await click(button('Continue the answer'))
  expect(localStorage.getItem('studio.flow.recovery.v1')).toBeNull()
})

it('brings back the graph on screen after a saved run took its place', async () => {
  await type(field('Text or code'), 'source')
  await type(all('.flow-node')[0].querySelector('textarea')!, 'saved step')
  await click(field('Save input, steps'))
  await click(button('Run workflow'))
  const resume = () => button('Resume saved run')
  await click(resume())
  // the same graph: nothing was replaced
  expect(all('button', 'Bring back')).toHaveLength(0)
  await type(all('.flow-node')[0].querySelector('textarea')!, 'my new work')
  await click(resume())
  expect(flowTexts()).toEqual(['saved step'])
  await click(button('Bring back the previous workflow'))
  expect(flowTexts()).toEqual(['my new work'])
})

it('continues a cut answer with its own style, whatever the field says now', async () => {
  answer = call => call.body.so_far ? { text: 'half and whole', model: 'alpha' } : { text: 'half', model: 'alpha', truncated: true }
  await click(all<HTMLLabelElement>('label').find(l => l.textContent === ' Expert view')!.querySelector('input')!)
  await type(field('Text or code'), 'source')
  await type(field('Steps'), 'first\nsecond')
  await type(field('Response style'), 'praezise')
  await click(button('Run steps'))
  await type(field('Response style'), 'kreativ')
  await click(button('Continue the answer'))
  expect(steps().map(call => [call.body.instruction, call.body.profile]))
    .toEqual([['first', 'praezise'], ['first', 'praezise'], ['second', 'praezise']])
})

it('continues a cut file with the instruction and style it was started with', async () => {
  answer = call => call.body.so_far ? { text: 'half and whole', model: 'alpha' } : { text: 'half', model: 'alpha', truncated: true }
  await click(all<HTMLLabelElement>('label').find(l => l.textContent === ' Expert view')!.querySelector('input')!)
  await type(field('Response style'), 'kreativ')
  const input = all('.file-field', 'Process files individually')[0].querySelector('input')!
  const task = input.closest('details')!.querySelector<HTMLTextAreaElement>('textarea')!
  await type(task, 'translate')
  Object.defineProperty(input, 'files', { configurable: true, value: [new File(['text'], 'a.txt')] })
  await act(async () => { input.dispatchEvent(new Event('change', { bubbles: true })) })
  await type(task, 'summarize')
  await type(field('Response style'), 'normal')
  await click(all('button', 'Continue the answer').find(b => input.closest('details')!.contains(b))!)
  expect(steps().map(call => [call.body.instruction, call.body.profile, call.body.so_far ?? '']))
    .toEqual([['translate', 'kreativ', ''], ['translate', 'kreativ', 'half']])
})

it('compares Word, Excel and PowerPoint files, and says plainly which files it takes', async () => {
  const pair = all('.text-tool').find(e => e.querySelector('.text-pair'))!
  const pick = async (n: number, file: File) => {
    const input = pair.querySelectorAll<HTMLInputElement>('input[type=file]')[n]
    Object.defineProperty(input, 'files', { configurable: true, value: [file] })
    await act(async () => { input.dispatchEvent(new Event('change', { bubbles: true })); await new Promise(r => setTimeout(r, 20)) })
  }
  const text = (n: number) => pair.querySelectorAll('textarea')[n].value
  answer = () => ({ text: '# Letter\nDear Ada', truncated: false })
  await pick(0, new File(['PK\0\0'], 'Letter.DOCX'))
  expect(sent.at(-1)).toMatchObject({ path: '/api/dokumente/text?name=Letter.DOCX', method: 'POST' })
  expect(text(0)).toBe('# Letter\nDear Ada')

  answer = () => Response.json({ detail: 'This Excel file is damaged.' }, { status: 422 })
  await pick(1, new File(['PK'], 'costs.xlsx'))
  expect(dialog().querySelector('[role=alert]')?.textContent).toBe('This Excel file is damaged.')
  answer = () => ({ text: 'x', truncated: true })
  await pick(1, new File(['PK'], 'costs.xlsx'))
  expect(dialog().querySelector('[role=alert]')?.textContent).toContain('One text is too large')
  await pick(1, new File(['PK\0\0'], 'slides.odp'))
  expect(dialog().querySelector('[role=alert]')?.textContent).toContain('Word (.docx), Excel (.xlsx), PowerPoint (.pptx), PDFs and images')
  answer = () => ({ text: '# Plan', truncated: false })
  await pick(1, new File(['PK\0\0'], 'slides.pptx'))
  expect([sent.at(-1)!.path, text(1)]).toEqual(['/api/dokumente/text?name=slides.pptx', '# Plan'])
  await pick(1, new File(['plain'], 'notes.txt'))
  expect([text(1), dialog().querySelector('p[role=alert]')]).toEqual(['plain', null])
})

it('compares two texts in words, not only in colour', async () => {
  const pair = all<HTMLTextAreaElement>('.text-pair textarea')
  await type(pair[0], 'same\nold line of text\ngone')
  await type(pair[1], 'same\nnew line of text')
  expect(all('.diff [role=status]')[0].textContent).toBe('1 line changed · 1 line removed')
  await click(button('Next difference'))
  await act(async () => { await new Promise(resolve => requestAnimationFrame(resolve)) })
  expect(document.activeElement!.textContent).toContain('Changed, before, Line 2')
  expect(document.activeElement!.querySelector('ins')!.textContent).toBe('new')
})

const openCode = (area: HTMLElement, text: string) => act(async () => {
  const input = area.querySelector<HTMLInputElement>('input[type=file]')!
  Object.defineProperty(input, 'files', { configurable: true, value: [new File([text], 'a.js')] })
  input.dispatchEvent(new Event('change', { bubbles: true }))
})

it('changes a file only after the person accepted the proposal', async () => {
  const area = all('.text-tool', 'Open files')[0]
  await act(async () => {
    const input = area.querySelector<HTMLInputElement>('input[type=file]')!
    Object.defineProperty(input, 'files', { configurable: true, value: [new File(['let a = 1\n'], 'a.js'), new File(['let b = 1\n'], 'b.js')] })
    input.dispatchEvent(new Event('change', { bubbles: true }))
  })
  expect(area.querySelectorAll('[role=tab]')).toHaveLength(2)
  answer = () => ({ text: '```js\nlet a = 2\n```', model: 'alpha' })
  const editor = () => area.querySelector<HTMLTextAreaElement>('.code-editor textarea')
  await type(all<HTMLLabelElement>('label', 'What should the model')[0].querySelector('textarea')!, 'use 2')
  await click(all('.text-tool button', 'Propose')[0])
  expect(editor()).toBeNull()
  await click(all('.code-proposal button', 'Reject')[0])
  expect(editor()!.value).toBe('let a = 1\n')
  await click(all('.text-tool button', 'Propose')[0])
  await click(all('.code-proposal button', 'Accept')[0])
  expect(editor()!.value).toBe('let a = 2\n')
})

it('never takes typed text back together with an accepted proposal', async () => {
  const area = all('.text-tool', 'Open files')[0]
  const editor = () => area.querySelector<HTMLTextAreaElement>('.code-editor textarea')!
  await openCode(area, 'let a = 1\n')
  answer = () => ({ text: 'let a = 2', model: 'alpha' })
  await type(all<HTMLLabelElement>('label', 'What should the model')[0].querySelector('textarea')!, 'use 2')
  const accept = async () => {
    await click(all('.text-tool button', 'Propose')[0])
    await click(all('.code-proposal button', 'Accept')[0])
  }
  await accept()
  await click(all('.text-tool button', 'Undo the last')[0])
  expect(editor().value).toBe('let a = 1\n')
  await accept()
  await type(editor(), 'let a = 2\nmy own work\n')
  expect(all('.text-tool button', 'Undo the last')).toHaveLength(0)
})

it('saves a file with the line ends it came with, also after typing', async () => {
  const files: string[] = []
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  URL.createObjectURL = blob => { void (blob as Blob).text().then(text => files.push(text)); return 'blob:x' }
  URL.revokeObjectURL = () => {}
  const area = all('.text-tool', 'Open files')[0]
  const editor = () => area.querySelector<HTMLTextAreaElement>('.code-editor textarea')!
  const changed = () => area.querySelector('[role=tab]')!.textContent!.includes('not saved')
  const store = async () => {
    await click(all('.text-tool button', 'Save')[0])
    await act(async () => { await new Promise(done => setTimeout(done)) })
    return files.at(-1)
  }
  await openCode(area, '@echo\r\ndir\r\nend\n')
  expect(await store()).toBe('@echo\r\ndir\r\nend\n')
  await type(editor(), '@echo\ndir\nend\nx')
  expect(changed()).toBe(true)
  await type(editor(), '@echo\ndir\nend\n')
  expect(changed()).toBe(false)
  await type(editor(), '@echo\ndir\nend\nx')
  expect(await store()).toBe('@echo\r\ndir\r\nend\r\nx')
  expect(changed()).toBe(false)
  // the model works on the same text, and its proposal comes back with the same line ends
  answer = () => ({ text: 'dir\r\nend', model: 'alpha' })
  await type(all<HTMLLabelElement>('label', 'What should the model')[0].querySelector('textarea')!, 'shorter')
  await click(all('.text-tool button', 'Propose')[0])
  await click(all('.code-proposal button', 'Accept')[0])
  expect(await store()).toBe('dir\r\nend')
  vi.restoreAllMocks()
})

it('brings back a removed or replaced workflow, without losing what was saved since', async () => {
  const stored = () => JSON.parse(localStorage.getItem('studio.workflows')!) as { name: string; steps: string }[]
  const nameField = () => dialog().querySelector<HTMLInputElement>('input[aria-label="Workflow name"]')!
  const store = async (name: string, text: string) => {
    await type(nameField(), name)
    await type(field('Steps'), text)
    await click(button('Save workflow'))
  }
  await store('Week', 'one')
  await store('Week', 'two')
  // the notice lies inside the modal window: behind it nobody could press Undo
  expect(all('.toast')[0].textContent).toContain('The earlier “Week” was replaced.')
  await click(all('.toast button', 'Undo')[0])
  expect(stored()).toEqual([{ name: 'Week', steps: 'one' }])

  await click(all('button.btn--ghost', 'Remove').find(b => b.previousElementSibling?.textContent === 'Save workflow')!)
  expect(stored()).toEqual([])
  expect(document.activeElement!.textContent).toBe('Save workflow')
  await store('Month', 'three')
  await act(async () => { button('Save workflow').dispatchEvent(new KeyboardEvent('keydown', { key: 'z', metaKey: true, bubbles: true, cancelable: true })) })
  expect(stored().map(w => w.name)).toEqual(['Week', 'Month'])
})

it('opens from the command palette, which knows no model', async () => {
  await act(async () => dialog().close())
  expect(dialog().open).toBe(false)
  await act(async () => { window.dispatchEvent(new CustomEvent('studio:workspace')) })
  expect(dialog().open).toBe(true)
})

const shown = (element: HTMLElement) => !element.closest('[hidden]')
const visible = (selector: string, text = '') => all(selector, text).filter(shown)
const area = (name: string) => click(all('.studio-tabs button', name)[0])

it('keeps the overview to the text with its steps and names the other areas', async () => {
  expect(visible('label', 'Text or code')).toHaveLength(1)
  expect(visible('button', 'Run steps')).toHaveLength(1)
  for (const tool of ['Visual workflow', 'Automations', 'Local agent', 'Compose music', 'Speech studio', 'Image comparison'])
    expect(visible('summary', tool), tool).toHaveLength(0)
  const entries = visible('.workspace-areas button')
  expect(entries.map(e => e.querySelector('strong')!.textContent))
    .toEqual(all('.studio-tabs button').slice(1, 7).map(tab => tab.textContent))
  expect(entries.every(e => e.querySelector('span')!.textContent!.length > 20)).toBe(true)
  await click(entries[0])
  await act(async () => { await new Promise(resolve => requestAnimationFrame(resolve)) })
  // the entry is gone with the overview: the focus goes on to the tab
  expect(document.activeElement).toBe(all('.studio-tabs button', 'Workflows')[0])
  expect(visible('.workspace-areas')).toHaveLength(0)
  for (const tool of ['Visual workflow', 'Automations', 'Local agent']) expect(visible('summary', tool), tool).toHaveLength(1)
})

it('asks for a description beside the image tools and shows only buttons that belong there', async () => {
  studio.status = { diktat: { available: true }, features: { platform: { apple_silicon: true } } } as unknown as Partial<Status>
  await reopen()
  expect(visible('button', 'Transcribe audio')).toHaveLength(1)
  expect(visible('button', 'Image editor')).toHaveLength(0)
  await type(field('Text or code'), 'a lake')
  await area('Image and video')
  expect(visible('label', 'Text or code')).toHaveLength(0)
  const prompt = field('Describe the image or clip') as unknown as HTMLTextAreaElement
  expect(shown(prompt)).toBe(true)
  expect(prompt.value).toBe('a lake')
  expect(prompt.closest('.tool-body')).not.toBeNull()
  for (const text of ['Transcribe audio', 'Text from image', 'Insert text']) expect(visible('button', text), text).toHaveLength(0)
  expect(visible('button', 'Image editor')).toHaveLength(1)
  await act(async () => {
    const event = new Event('drop', { bubbles: true, cancelable: true })
    Object.assign(event, { dataTransfer: { files: [new File(['x'], 'photo.png', { type: 'image/png' })] } })
    prompt.dispatchEvent(event)
  })
  expect(all('.workspace-bar [role=alert]')[0].textContent).toContain('Choose pictures and clips in the tools below')
  // a message about this area is gone in the next one
  await area('Overview')
  expect(all('.workspace-bar [role=alert]')).toHaveLength(0)
  await area('Image and video')
  // the text of a file becomes part of the prompt, its name does not
  await act(async () => {
    const event = new Event('drop', { bubbles: true, cancelable: true })
    Object.assign(event, { dataTransfer: { files: [new File(['at dawn'], 'notes.md', { type: 'text/markdown' })] } })
    prompt.dispatchEvent(event)
    await new Promise(ok => setTimeout(ok, 20))
  })
  expect(prompt.value).toBe('a lake\n\nat dawn')

  await area('Audio and music')
  expect(visible('label', 'Text to read aloud')).toHaveLength(1)
  expect(visible('button', 'Transcribe audio')).toHaveLength(1)
  expect(visible('button', 'Text from image')).toHaveLength(0)
  expect(visible('button', 'Image editor')).toHaveLength(0)
})

it('reads text from pictures on Windows and Linux and shows lip sync there once it is installed', async () => {
  studio.status = { diktat: undefined, features: { platform: { os: 'linux', arch: 'arm64', apple_silicon: false }, images: { supported: false, available: false, reason: 'platform' } } } as unknown as Partial<Status>
  answer = call => call.path === '/api/workspace/vision/ocr' ? { text: 'Grüße' } : []
  await reopen()
  expect(visible('button', 'Text from image')).toHaveLength(1)
  await act(async () => {
    const event = new Event('drop', { bubbles: true, cancelable: true })
    Object.assign(event, { dataTransfer: { files: [new File(['x'], 'scan.pdf', { type: 'application/pdf' })] } })
    document.querySelector('textarea[rows="14"]')!.dispatchEvent(event)
    await new Promise(ok => setTimeout(ok, 20))
  })
  expect(field('Text or code').value).toContain('Grüße')
  await area('Image and video')
  expect(all('summary', 'Rework an image or video')).toHaveLength(0)
  models = [chat('alpha'), chat('wav2lip-96', { role: 'video', backend: 'wav2lip' })]
  await reopen()
  await area('Image and video')
  expect(all('summary', 'Rework an image or video')).toHaveLength(1)
})

it('opens a layout that was saved before the areas were tidied up', async () => {
  localStorage.setItem('studio.layouts', JSON.stringify([
    { name: 'Old', tab: 'overview', split: 60, expert: true }, { name: 'Pictures', tab: 'visualTab', split: 50, expert: false, dock: 'rightDock', wide: true }]))
  await reopen()
  await click(all('.studio-layouts button', 'Pictures')[0])
  expect(shown(field('Describe the image or clip'))).toBe(true)
  await click(all('.studio-layouts button', 'Old')[0])
  expect(shown(field('Text or code'))).toBe(true)
  expect(shown(field('Response style'))).toBe(true)
})

it('says for a dropped file what is missing: the speech model or the type', async () => {
  const drop = (name: string, type: string) => act(async () => {
    const event = new Event('drop', { bubbles: true, cancelable: true })
    Object.assign(event, { dataTransfer: { files: [new File(['x'], name, { type })] } })
    document.querySelector('textarea[rows="14"]')!.dispatchEvent(event)
  })
  const alerts = () => [...document.querySelectorAll('[role=alert]')].map(a => a.textContent).join(' ')
  await drop('talk.mp3', 'audio/mpeg')
  expect(alerts()).toContain('Whisper Tiny')
  await drop('data.zip', 'application/zip')
  expect(alerts()).toContain('This type of file')
})

it('shows how far a clip of the assistant is, and takes it when it is complete', async () => {
  studio.status = { diktat: undefined, features: { platform: { apple_silicon: true } } } as unknown as Partial<Status>
  const encoder = new TextEncoder()
  let stream!: ReadableStreamDefaultController<Uint8Array>
  answer = call => call.path.endsWith('/step') ? { text: '{"action":"video","value":"A calm lake"}', model: 'alpha' }
    : call.path !== '/api/workspace/render' ? []
      : call.method === 'GET' ? [{ name: 'wan', kind: 'video', license: 'Apache-2.0', sha256: 'a' }]
        : new Response(new ReadableStream<Uint8Array>({ start: c => { stream = c } }))
  await type(all<HTMLTextAreaElement>('textarea').find(e => e.maxLength === 4000 && e.rows === 3)!, 'Make a clip')
  await click(button('Run agent'))
  await click(all('.action-preview input[type=checkbox]')[0])
  await click(all('.action-preview fieldset button')[0])
  const send = (text: string) => act(async () => {
    stream.enqueue(encoder.encode(text))
    await new Promise(done => setTimeout(done, 5))
  })
  await send('{"done":13,"total":26}\n')
  expect(all('[role=status]')[0].textContent).toContain('50')
  const show = vi.fn((_: Blob) => 'blob:clip')
  Object.assign(URL, { createObjectURL: show, revokeObjectURL: () => {} })
  await send('{"frames":17,"media":"video/mp4","size":4}\nclip')
  await act(async () => { stream.close(); await new Promise(done => setTimeout(done, 5)) })
  expect(all('.result-error')).toHaveLength(0)
  expect(dialog().querySelector('.action-preview fieldset')).toBeNull()
  expect(show.mock.calls[0][0]).toMatchObject({ type: 'video/mp4', size: 4 })
  expect(sent.find(call => call.method === 'POST' && call.path === '/api/workspace/render')!.body).toMatchObject({ name: 'wan', prompt: 'A calm lake' })
})

it('keeps what was typed over a new start of the page', async () => {
  const texts: [string, string][] = [['Text or code', 'my notes'], ['Steps', 'one step'], ['What should the model', 'rename it']]
  const file = () => openCode(all('.text-tool', 'Open files')[0], 'let a = 1\n')
  await file()
  for (const [label, text] of texts) await type(field(label), text)
  await type(dialog().querySelector<HTMLInputElement>('input[aria-label="Workflow name"]')!, 'Week')
  const compared = () => all('.text-tool').find(e => e.querySelector('.text-pair'))!.querySelectorAll('textarea')
  await type(compared()[0], 'before'); await type(compared()[1], 'after')
  const graph = () => dialog().querySelector<HTMLTextAreaElement>('.flow-node textarea')!
  await type(graph(), 'my step')
  const small = (label: string) => dialog().querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)!
  await type(small('Layout name'), 'Wide'); await type(small('Tool name'), 'Letters')
  await reopen()
  await file()
  for (const [label, text] of texts) expect(field(label).value, label).toBe(text)
  expect(dialog().querySelector<HTMLInputElement>('input[aria-label="Workflow name"]')!.value).toBe('Week')
  expect([...compared()].slice(0, 2).map(e => e.value)).toEqual(['before', 'after'])
  expect(graph().value).toBe('my step')
  expect([small('Layout name').value, small('Tool name').value]).toEqual(['Wide', 'Letters'])
  // emptied steps stay empty while the window is open
  await type(field('Steps'), '')
  expect(field('Steps').value).toBe('')
})

it('goes on with the other tools when one of them breaks', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined)
  await type(field('Text or code'), 'my notes')
  broken.now = true
  await reopen()
  broken.now = false
  const notice = all('.crash-tool')
  expect(notice).toHaveLength(1)
  expect(field('Text or code').value).toBe('my notes')
  await click(notice[0].querySelector('button')!)
  expect(all('.crash-tool')).toHaveLength(0)
  vi.restoreAllMocks()
})

it('says that a run is done and leads to its result', async () => {
  const status = () => all('.workspace-bar [role=status]')[0].textContent
  await type(field('Text or code'), 'source')
  await click(button('Run steps'))
  expect(status()).toBe('Done.')
  await click(button('Go to the result'))
  expect(document.activeElement?.className).toBe('work-results')
  // another area: the old message would be about something else
  await click(all('.studio-tabs button', 'Timeline')[0])
  expect(status()).toBe('')
  expect(button('Go to the result')).toBeUndefined()
})

it('takes every dropped file and names the ones it cannot read', async () => {
  const event = Object.assign(new Event('drop', { bubbles: true, cancelable: true }), { dataTransfer: { types: ['Files'], files: [
    new File(['first'], 'a.txt', { type: 'text/plain' }), new File(['PK'], 'b.docx'),
    new File(['x'.repeat(400001)], 'big.txt', { type: 'text/plain' }), new File(['last'], 'z.md')] } })
  await act(async () => { field('Text or code').dispatchEvent(event) })
  const text = field('Text or code').value
  expect(text).toContain('first')
  expect(text).toContain('last')
  const alert = all('[role=alert]').map(e => e.textContent).join()
  expect(alert).toContain('b.docx: ')
  expect(alert).toContain('big.txt: This file is too large. Up to 0.4 MB are possible.')
  expect(alert).not.toContain('a.txt')
})

it('says whether folders have nothing or the input leaves no room', async () => {
  let hits: object[] = []
  answer = call => call.path.startsWith('/api/wissen/suche') ? { treffer: hits } : call.path.endsWith('/step') ? { text: 'x', model: 'alpha' } : []
  const tick = (text: string) => all('label', text).find(e => e.querySelector('[type=checkbox]'))!.querySelector('input')!
  await click(tick('Expert view'))
  await click(tick('Search shared knowledge'))
  await type(field('Text or code'), 'y'.repeat(99990))
  const status = () => all('.workspace-bar [role=status]')[0].textContent
  await click(button('Run steps'))
  expect(status()).toContain('No matching passage')
  hits = [{ rel: 'report.pdf', text: 'z'.repeat(200), score: .5 }]
  await click(button('Run steps'))
  expect(status()).toContain('none of them fits')
})

it('names a policy without a chat model, but does not send anyone to the Models page', async () => {
  studio.status = { features: { chat: { available: false, reason: 'not_approved', detail: 'No chat model is approved. Ask your IT.' } } } as unknown as Partial<Status>
  await act(async () => root.render(<ToastProvider><Workspace key="policy" /></ToastProvider>))
  await act(async () => host.querySelector('button')!.click())
  await type(field('Text or code'), 'a slow waltz')
  const compose = button('Create melody from input text')
  expect(compose.disabled).toBe(true)
  expect(compose.nextElementSibling!.textContent!.trim()).toBe('No chat model is approved. Ask your IT.')
})

it('leads to the Models page where a chat model is missing', async () => {
  studio.status = { features: { chat: { supported: true, available: false, reason: 'model_missing', detail: 'No chat model yet.' } } } as unknown as Partial<Status>
  await act(async () => root.render(<ToastProvider><Workspace /></ToastProvider>))
  await act(async () => root.render(<ToastProvider key="again"><Workspace /></ToastProvider>))
  await act(async () => host.querySelector('button')!.click())
  await type(field('Text or code'), 'a slow waltz')
  const compose = button('Create melody from input text')
  expect(compose.disabled).toBe(true)
  expect(compose.nextElementSibling!.textContent).toBe('No chat model yet. Open Models')
  answer = () => Response.json({ detail: 'No chat model is installed.' }, { status: 409 })
  await click(button('Run steps'))
  expect(all('[role=alert]', 'No chat model is installed.')[0].querySelector('button')!.textContent).toBe('Open Models')
})

it('changes the width of the columns with the handle, also from the keyboard', async () => {
  const handle = () => all('.workspace-divider')[0]
  const press = (key: string) => act(async () => { handle().dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })) })
  await act(async () => { handle().dispatchEvent(new MouseEvent('dblclick', { bubbles: true })) })
  expect(handle().getAttribute('aria-valuenow')).toBe('50')
  await press('ArrowRight')
  expect(handle().getAttribute('aria-valuenow')).toBe('52')
  expect(localStorage.getItem('studio.split')).toBe('52')
  await press('End')
  await press('ArrowRight')
  expect(handle().getAttribute('aria-valuenow')).toBe('64')
  await press('Home')
  expect(handle().getAttribute('aria-valuenow')).toBe('36')
  // one column has nothing to divide
  await area('Audio and music')
  expect(handle()).toBeUndefined()
})
