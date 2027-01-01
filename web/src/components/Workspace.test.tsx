// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Model } from '../api/models'
import type { Status } from '../api/types'
import { setDraft } from '../lib/drafts'
import { openTool, TOOLS, type Tool } from '../lib/workspaceTools'
import { renamePage } from '../lib/workspaceAddress'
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
  history.replaceState(null, '', '/chat')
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
/** The way a person gets to a tool: from the overview, the list at the side or the command palette. */
const tool = (name: Tool) => act(async () => openTool(name))
/** The text that steps, goals, schedules and workflows work with. */
const input = () => dialog().querySelector<HTMLTextAreaElement>('.work-input textarea')!
const stepTexts = () => all<HTMLTextAreaElement>('.step-list textarea').map(e => e.value)
/** One step for each line, in place of the example. */
const writeSteps = (text: string) => act(async () => setDraft('work.steps', text))
const drop = (element: HTMLElement, ...files: File[]) => act(async () => {
  element.dispatchEvent(Object.assign(new Event('drop', { bubbles: true, cancelable: true }), { dataTransfer: { types: ['Files'], files } }))
  await new Promise(done => setTimeout(done, 20))
})
const steps = () => sent.filter(call => call.path === '/api/workspace/step')

it('opens outside the sidebar, so a collapsed sidebar cannot hide the modal', () => {
  expect(dialog().open).toBe(true)
  expect(dialog().closest('.sidebar-slot')).toBeNull()
})

it('ignores close and Escape of the image editor inside it', async () => {
  const notes = () => all<HTMLTextAreaElement>('textarea').find(e => e.maxLength === 1024)!
  await type(notes(), '[60,62,64]')
  const editor = document.querySelector<HTMLDialogElement>('dialog.layer-editor')!
  await click(button('Start with an empty page'))
  expect(editor.open).toBe(true)
  await act(async () => editor.close())
  expect(notes().value).toBe('[60,62,64]')

  let finish = (_: unknown) => {}
  answer = call => call.path.endsWith('/step') ? new Promise(resolve => { finish = resolve }) : []
  await type(input(), 'source')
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
  expect(press(input())).toBe(false)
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
  await tool('steps')
  await type(input(), 'source')
  await writeSteps('one\ntwo')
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
  await tool('steps')
  await type(input(), 'source')
  await writeSteps('one\ntwo')
  await click(button('Run steps'))
  expect(steps()).toHaveLength(1)
  expect(all('.result-cut')[0].textContent).toContain('length limit')
  await click(button('Continue the answer'))
  expect(steps().map(call => [call.body.text, call.body.so_far ?? ''])).toEqual([['source', ''], ['source', 'half'], ['half and whole', '']])
  expect(all('.result-cut')).toHaveLength(0)
  expect(all('.result-card__text').map(e => e.textContent)).toEqual(expect.arrayContaining(['half and whole', 'list']))
})

it('disables what an IT policy forbids, says why and asks for no schedules', async () => {
  studio.status = { protection: { mode: 'enterprise', profile: 'it', tools: [], switchable: false } } as unknown as Partial<Status>
  await reopen()
  await type(input(), 'source')
  await tool('steps')
  expect(button('Run steps').disabled).toBe(true)
  expect(visible('.tool-why')[0].textContent).toContain('has not approved')
  await tool('schedule')
  expect(sent.filter(call => call.path.includes('schedules'))).toEqual([])
  expect(visible('button', 'Schedule it')).toHaveLength(0)
  expect(visible('.schedule-list')[0].textContent).toContain('has not approved')
})

it('keeps graph results of unchanged steps and continues a cut one without repeating the others', async () => {
  answer = call => call.body.so_far ? { text: 'cut done', model: 'alpha' }
    : call.body.instruction === 'two' ? { text: 'cut', model: 'alpha', truncated: true } : { text: 'first', model: 'alpha' }
  await tool('graph')
  const node = (n: number) => all('.flow-node')[n]
  await type(input(), 'source')
  await type(node(0).querySelector('textarea')!, 'one')
  await click(button('Run workflow'))
  await click(button('+ Step'))
  expect(node(0).querySelector('.flow-result')!.textContent).toBe('first')
  await type(node(1).querySelector('textarea')!, 'two')
  await click(button('Run workflow'))
  expect(node(1).querySelector('.result-cut')).not.toBeNull()
  await click(button('Continue the answer'))
  expect(steps().slice(-2).map(call => [call.body.instruction, call.body.so_far ?? ''])).toEqual([['two', ''], ['two', 'cut']])
  expect(node(1).querySelector('.flow-result')!.textContent).toBe('cut done')
})

/** Three steps, the second one cut off. */
async function cutFlow(third: string) {
  answer = call => call.body.so_far ? { text: 'two done', model: 'alpha' }
    : call.body.instruction === 'two' ? { text: 'half', model: 'alpha', truncated: true } : { text: call.body.instruction + ' done', model: 'alpha' }
  await tool('graph')
  await type(input(), 'source')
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
  expect(all('.flow-node > .flow-result').map(e => e.textContent)).toEqual(['one done', 'two done', 'corrected done', 'added done'])
  expect(all('.flow-node .result-cut')).toHaveLength(0)
})

it('keeps the cut answer of a workflow when continuing it fails', async () => {
  await cutFlow('three')
  // refused at once: step 3 has no instruction
  await type(all('.flow-node')[2].querySelector('textarea')!, '')
  const shown = () => all('.flow-node > .flow-result').map(e => e.textContent)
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
  const stages = () => all('.flow-node')[0].querySelectorAll('.flow-report')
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
  await tool('graph')
  await type(input(), 'source')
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
  await tool('steps')
  await type(input(), 'source')
  await writeSteps('first\nsecond')
  await type(field('Precise or creative'), 'praezise')
  await click(button('Run steps'))
  await type(field('Precise or creative'), 'kreativ')
  await click(button('Continue the answer'))
  expect(steps().map(call => [call.body.instruction, call.body.profile]))
    .toEqual([['first', 'praezise'], ['first', 'praezise'], ['second', 'praezise']])
})

it('continues a cut file with the instruction and style it was started with', async () => {
  answer = call => call.body.so_far ? { text: 'half and whole', model: 'alpha' } : { text: 'half', model: 'alpha', truncated: true }
  await tool('batch')
  await type(field('Precise or creative'), 'kreativ')
  const files = visible('.file-field', 'Text, Word, LibreOffice and PDF files')[0].querySelector('input')!
  const task = field('What should happen with each file?')
  await type(task, 'translate')
  Object.defineProperty(files, 'files', { configurable: true, value: [new File(['text'], 'a.txt')] })
  await act(async () => { files.dispatchEvent(new Event('change', { bubbles: true })) })
  // choosing the files does not start anything yet
  expect(steps()).toEqual([])
  await click(button('Change 1 file'))
  await type(task, 'summarize')
  await type(field('Precise or creative'), 'normal')
  await click(visible('.batch-results button', 'Continue the answer')[0])
  expect(steps().map(call => [call.body.instruction, call.body.profile, call.body.so_far ?? '']))
    .toEqual([['translate', 'kreativ', ''], ['translate', 'kreativ', 'half']])
})

it('changes letters and old Windows texts, keeps each file its kind and saves them together', async () => {
  answer = call => call.path.startsWith('/api/dokumente/text') ? call.path.includes('broken') ? Response.json({ detail: 'This Office file is damaged.' }, { status: 422 })
    : { text: '# Letter\n\nDear Ada', truncated: false }
    : call.path === '/api/workspace/document' ? new Response('word file') : { text: String(call.body.text).replace('Größe', 'Länge €'), model: 'alpha' }
  const saved: { name: string; file: Blob }[] = []
  let latest: Blob
  Object.assign(URL, { createObjectURL: (file: Blob) => { latest = file; return 'blob:file' }, revokeObjectURL: () => {} })
  const download = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { saved.push({ name: this.download, file: latest }) })
  await tool('batch')
  await drop(visible('.file-field')[0], new File([Uint8Array.from([...'Größe;5\r\n'].map(c => c.charCodeAt(0)))], 'list.csv'), new File(['PK'], 'Letter.docx'), new File(['PK'], 'broken.docx'))
  await type(field('What should happen with each file?'), 'translate')
  await click(button('Change 3 files'))
  await act(async () => { await new Promise(done => setTimeout(done, 20)) })
  // the model gets the letters, and the person hears that they were a guess; one damaged file does not cost the others
  expect(steps().map(call => call.body.text)).toEqual(['Größe;5\n', '# Letter\n\nDear Ada'])
  expect(all('[role=status]').map(e => e.textContent).join()).toContain('Read as an older Windows text file: list.csv.')
  expect(all('[role=alert]')[0].textContent).toBe('broken.docx: This Office file is damaged.')

  await click(button('Save “list (changed).csv”'))
  await click(button('Save “Letter (changed).docx”'))
  await act(() => vi.waitFor(() => expect(saved).toHaveLength(2)))
  expect(saved.map(({ name }) => name)).toEqual(['list (changed).csv', 'Letter (changed).docx'])
  const bytes = async (file: Blob) => [...new Uint8Array(await file.arrayBuffer())]
  expect(await bytes(saved[0].file)).toEqual([...'L\xe4nge \x80;5\r\n'].map(c => c.charCodeAt(0)))
  expect(sent.find(call => call.path === '/api/workspace/document')!.body).toEqual({ text: '# Letter  \n  \nDear Ada', title: 'Letter.docx', format: 'docx', heading: false })

  // a sign the old format does not know
  await type(all<HTMLTextAreaElement>('.batch-results textarea')[0], 'a → b')
  await click(button('Save “list (changed).csv”'))
  await act(() => vi.waitFor(() => expect(saved).toHaveLength(3)))
  expect(await bytes(saved[2].file)).toEqual([0xef, 0xbb, 0xbf, ...new TextEncoder().encode('a → b')])
  expect(all('.batch-results [role=status]')[0].textContent).toContain('saved it as UTF-8: list (changed).csv.')

  await click(button('Save all 2 together as a ZIP'))
  await act(() => vi.waitFor(() => expect(saved).toHaveLength(4)))
  const { default: JSZip } = await import('jszip')
  const pack = await JSZip.loadAsync(await saved[3].file.arrayBuffer())
  expect([saved[3].name, Object.keys(pack.files)]).toEqual(['Changed files.zip', ['list (changed).csv', 'Letter (changed).docx']])

  // what was changed by hand comes back after "Remove"
  await click(button('Remove the results'))
  expect(all('.batch-results')).toEqual([])
  await click(all('.toast button', 'Undo').at(-1)!)
  expect(all<HTMLTextAreaElement>('.batch-results textarea')[0].value).toBe('a → b')
  download.mockRestore()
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
  await pick(1, new File(['PK\0\0'], 'drawing.odg'))
  expect(dialog().querySelector('[role=alert]')?.textContent).toContain('Word, Excel (.xlsx), PowerPoint (.pptx), LibreOffice, RTF, PDFs and images')
  // the server knows what helps with an old file
  answer = () => Response.json({ detail: 'Save it as .xlsx, then it works.' }, { status: 415 })
  await pick(1, new File(['PK\0\0'], 'old.xls'))
  expect(sent.at(-1)!.path).toBe('/api/dokumente/text?name=old.xls')
  expect(dialog().querySelector('[role=alert]')?.textContent).toBe('Save it as .xlsx, then it works.')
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
    await writeSteps(text)
    await click(button('Save workflow'))
  }
  await store('Week', 'one')
  await store('Week', 'two')
  // the notice lies inside the modal window: behind it nobody could press Undo
  expect(all('.toast')[0].textContent).toContain('The earlier “Week” was replaced.')
  await click(all('.toast button', 'Undo')[0])
  expect(stored()).toEqual([{ name: 'Week', steps: 'one' }])

  const focus = vi.spyOn(HTMLElement.prototype, 'focus')
  await click(all('button[aria-label="Remove Week"]')[0])
  expect(stored()).toEqual([])
  // the button is gone: not into a text field, there the keys for Undo belong to the text
  expect((focus.mock.contexts[0] as HTMLElement).tagName).toBe('SUMMARY')
  focus.mockRestore()
  await store('Month', 'three')
  await act(async () => { button('Save workflow').dispatchEvent(new KeyboardEvent('keydown', { key: 'z', metaKey: true, bubbles: true, cancelable: true })) })
  expect(stored().map(w => w.name)).toEqual(['Week', 'Month'])
})

/* Workflows with branches: every one has a name, and one never takes the place of another in silence */

const pane = () => all('.flow-editor')[0]
const inFlow = (text: string) => [...pane().querySelectorAll('button')].find(e => e.textContent!.includes(text))!
const flowsKept = () => (JSON.parse(localStorage.getItem('studio.localTools.v1') || '[]') as { name: string; nodes: { instruction: string }[] }[]).map(v => [v.name, v.nodes[0].instruction])
async function keepFlow(name: string, text: string) {
  await type(all('.flow-node')[0].querySelector('textarea')!, text)
  await type(pane().querySelector('input[aria-label="Workflow name"]')!, name)
  await click(inFlow('Save workflow'))
}

it('keeps several workflows with branches by name, and brings a replaced one back', async () => {
  await tool('graph')
  await keepFlow('Letters', 'one')
  expect(all('.toast').at(-1)!.textContent).toContain('“Letters” is saved.')
  await keepFlow('Invoices', 'two')
  expect(flowsKept()).toEqual([['Letters', 'one'], ['Invoices', 'two']])
  await keepFlow('Letters', 'three')
  expect(flowsKept()).toEqual([['Letters', 'three'], ['Invoices', 'two']])
  await click(all('.toast button', 'Undo').at(-1)!)
  expect(flowsKept()).toEqual([['Letters', 'one'], ['Invoices', 'two']])
  // what it does stands there in words before it is opened
  const entry = [...pane().querySelectorAll('details')].find(e => e.querySelector(':scope > summary')?.textContent === 'Invoices')!
  expect(entry.querySelector('.flow-words')!.textContent).toBe('twoworks with: Your text')
  await click([...entry.querySelectorAll('button')].find(e => e.textContent === 'Open')!)
  expect(flowTexts()).toEqual(['two'])
  await click(inFlow('Bring back the previous workflow'))
  expect(flowTexts()).toEqual(['three'])
})

it('keeps a running workflow in hand while a notice brings a saved one back', async () => {
  await tool('graph')
  await keepFlow('Letters', 'one')
  await click(inFlow('Remove'))
  await type(input(), 'source')
  await click([...pane().querySelectorAll('summary')].find(e => e.textContent === 'Letters')!.parentElement!.querySelector<HTMLElement>('.btn--ghost')!)
  expect(flowsKept()).toEqual([])
  let finish = (_: unknown) => {}
  answer = call => call.path.endsWith('/step') ? new Promise(resolve => { finish = resolve }) : []
  await click(button('Run workflow'))
  await click(all('.toast button', 'Undo').at(-1)!)
  expect(flowsKept()).toEqual([['Letters', 'one']])
  expect(button('Run workflow')).toHaveProperty('disabled', true)
  await click(all('.workspace-state button', 'Stop')[0])
  expect(steps()[0].signal!.aborted).toBe(true)
  await act(async () => finish({ text: 'late', model: 'alpha' }))
})

it('shows sorted lines as they are, and saves them so', async () => {
  Object.assign(URL, { createObjectURL: () => 'blob:file', revokeObjectURL: () => {} })
  await tool('graph')
  await type(input(), '14. May meeting\n3. May bill\n# Room 5\n5*3*2 = 30')
  const lines = '# Room 5\n3. May bill\n5*3*2 = 30\n14. May meeting'
  await type(all('.flow-node')[0].querySelector('select')!, 'sortLines')
  await click(button('Run workflow'))
  expect(all('.flow-node > .flow-result')[0].querySelector('.result-lines')!.textContent).toBe(lines)
  await click(visible('.result-actions button', 'Save')[0])
  await click(all('[role=menuitem]', 'Word')[0])
  expect(sent.find(call => call.path === '/api/workspace/document')!.body).toEqual({ text: lines, title: 'Result', format: 'docx', lines: true })
  let words = ''
  window.addEventListener('studio:chat-with', event => { words = (event as CustomEvent<string>).detail }, { once: true })
  await click(visible('.result-actions button', 'Go on in the chat')[0])
  expect(words).toBe(lines)
})

it('does not start a workflow whose template names a step that is not there', async () => {
  await tool('graph')
  await type(input(), 'source')
  await type(all('.flow-node')[0].querySelector('select')!, 'substitute')
  await type(all('.flow-node')[0].querySelector('textarea')!, 'Hello {{2}}')
  expect(button('Run workflow')).toHaveProperty('disabled', true)
  expect(pane().textContent).toContain('The template in step 1 names step 2')
})

it('shows the workflow an earlier version saved without a name, until it is removed', async () => {
  const old = JSON.stringify([{ id: 1, kind: 'infer', instruction: 'from before', parents: [], condition: '', invert: false, repeat: 1, retries: 0 }])
  localStorage.setItem('studio.graph.v1', old)
  await reopen()
  await tool('graph')
  expect(flowTexts()).toEqual(['from before'])
  await keepFlow('New', 'something else')
  const entry = () => [...pane().querySelectorAll('details')].find(e => e.querySelector(':scope > summary')?.textContent === 'Workflow saved earlier')
  const press = (text: string) => click([...entry()!.querySelectorAll('button')].find(e => e.textContent === text)!)
  await press('Open')
  expect(flowTexts()).toEqual(['from before'])
  await press('Remove')
  expect(entry()).toBeUndefined()
  expect(flowTexts()).toEqual(['from before'])
  await click(all('.toast button', 'Undo').at(-1)!)
  expect(localStorage.getItem('studio.graph.v1')).toBe(old)
  expect(entry()).toBeDefined()
})

it('runs a workflow with branches with the model of the settings', async () => {
  models = [chat('alpha'), chat('beta', { recommended: true })]
  await reopen()
  await tool('graph')
  await type(input(), 'source')
  await type(all('.flow-node')[0].querySelector('textarea')!, 'one')
  await type(visible<HTMLLabelElement>('label', 'Model for steps')[0].querySelector('select')!, 'quality')
  await click(button('Run workflow'))
  expect(steps().at(-1)!.body.model).toBe('beta')
})

it('has the results of the steps and of a workflow again after a new start of the page', async () => {
  await tool('steps')
  await type(input(), 'source')
  await writeSteps('one')
  await click(button('Run steps'))
  await tool('graph')
  await type(all('.flow-node')[0].querySelector('textarea')!, 'two')
  await click(button('Run workflow'))
  await reopen()
  await tool('graph')
  expect(all('.flow-node > .flow-result').map(e => e.textContent)).toEqual(['answer'])
  expect(visible('.work-results')).toHaveLength(0)
  await tool('steps')
  expect(visible('.result-card__text').map(e => e.textContent)).toEqual(['answer'])
  // removing them can be undone, and they stay away afterwards
  await click(visible('button', 'Remove the results')[0])
  expect(visible('.work-results')).toHaveLength(0)
  await click(all('.toast button', 'Undo').at(-1)!)
  expect(visible('.work-results')).toHaveLength(1)
  await click(visible('button', 'Remove the results')[0])
  await reopen()
  await tool('steps')
  expect(visible('.work-results')).toHaveLength(0)
})

it('says in words when a step runs, and keeps the way it is stored', async () => {
  const kept = () => localStorage.getItem('studio.text.work.steps')
  const menu = async (item: string) => { await click(all('.step-list [aria-haspopup=menu]')[0]); await click(all('[role=menuitem]', item)[0]) }
  await tool('steps')
  await writeSteps('[unless:Invoice] Shorten it\nTranslate it')
  expect(stepTexts()).toEqual(['Shorten it', 'Translate it'])
  const word = () => dialog().querySelector<HTMLInputElement>('.step-list .only-if input')!
  const kind = () => dialog().querySelector<HTMLSelectElement>('.step-list .only-if select')!
  expect([word().value, kind().value]).toEqual(['Invoice', 'not'])
  await type(kind(), 'has')
  await type(word(), 'Order')
  await type(all<HTMLTextAreaElement>('.step-list textarea')[0], 'Answer it')
  expect(kept()).toBe('[if:Order] Answer it\nTranslate it')
  await menu('Always run')
  expect(kept()).toBe('Answer it\nTranslate it')
  expect(word()).toBeNull()
  // a condition without a word is none
  await menu('Run only sometimes')
  await type(kind(), 'not')
  expect(kept()).toBe('Answer it\nTranslate it')
  await type(word(), 'Bill')
  expect(kept()).toBe('[unless:Bill] Answer it\nTranslate it')
})

/** Skips a step whose condition does not fit, like the server. */
const withConditions = ({ body }: Sent) => {
  const [, kind, word, rest] = /^\[(if|unless):(.+?)\] (.*)$/.exec(String(body.instruction)) ?? []
  const input = String(body.text)
  return kind && input.includes(word) !== (kind === 'if') ? { text: input, model: 'not met', skipped: true } : { text: `${input} > ${rest ?? body.instruction}`, model: 'alpha', stats: {} }
}

it('never shows the code of a condition, and says in one line that a step was skipped', async () => {
  const seen = new Set<string>()
  answer = call => {
    seen.add(dialog().querySelector('.workspace-progress')!.textContent!)
    return withConditions(call)
  }
  await tool('steps')
  await type(input(), 'balcony')
  await writeSteps('[if:balcony] Shorten it\n[if: zebra ] List it\n[unless:balcony] Sort it')
  await click(button('Run steps'))
  expect([...seen].join()).toContain('Step 1 of 3 · Shorten it')
  expect([...seen].join()).not.toContain('[')
  const cards = visible('.result-card')
  expect(cards.map(e => e.querySelector('strong')!.textContent)).toEqual(['1. Shorten it', '2. Skipped: “zebra” is not in the text', '3. Skipped: “balcony” is in the text'])
  // nothing was made there, so there is nothing to copy, save or go on with
  expect(cards.map(e => e.querySelectorAll('.result-card__text, button').length > 0)).toEqual([true, false, false])
  await click(all('.step-list [aria-haspopup=menu]')[1])
  await click(all('[role=menuitem]', 'Remove')[0])
  expect(all('.toast').at(-1)!.textContent).toContain('“List it” removed')
})

it('takes the steps over into a workflow with branches, where a skipped one does not end the rest', async () => {
  answer = withConditions
  await tool('steps')
  await type(input(), 'balcony')
  await writeSteps('Shorten it\n[if:zebra] List it\nTranslate it\n[unless:zebra] Sort it')
  await click(button('Run steps'))
  const [last] = visible('.result-card__text').map(e => e.textContent).slice(-1)
  expect(last).toBe('balcony > Shorten it > Translate it > Sort it')
  await tool('graph')
  await click(button('Import steps'))
  expect(all<HTMLTextAreaElement>('.flow-node textarea').map(e => e.value)).toEqual(['Shorten it', 'List it', 'Translate it', 'Sort it'])
  expect(all('.flow-node .only-if').map(e => [e.querySelector('input')!.value, e.querySelector('select')!.value])).toEqual(
    [['', 'has'], ['zebra', 'has'], ['zebra', 'not'], ['', 'has'], ['zebra', 'not'], ['zebra', 'has']])
  await click(button('Run workflow'))
  const results = all('.flow-node').map(e => e.querySelector('.flow-result')?.textContent)
  expect(results).toEqual(['balcony > Shorten it', undefined, 'balcony > Shorten it', 'balcony > Shorten it > Translate it', last, undefined])
})

it('says why steps do not fit into a workflow with branches', async () => {
  const note = () => all('.flow-editor .tool-note', 'counts twice').length
  await writeSteps(Array(8).fill('[if:a] Shorten it').join('\n'))
  await tool('graph')
  expect([button('Import steps').disabled, note()]).toEqual([false, 0])
  await writeSteps(Array(9).fill('[if:a] Shorten it').join('\n'))
  expect([button('Import steps').disabled, note()]).toEqual([true, 1])
})

it('gives back the typed text after a result took its place', async () => {
  await tool('steps')
  await type(input(), 'my own words')
  await click(button('Run steps'))
  await click(visible('button', 'Use as input')[0])
  expect(input().value).toBe('answer')
  await click(all('.toast button', 'Undo').at(-1)!)
  expect(input().value).toBe('my own words')
})

it('saves a result as Word or text and goes on with it in a chat', async () => {
  let words = ''
  const hear = (event: Event) => { words = (event as CustomEvent<string>).detail }
  window.addEventListener('studio:chat-with', hear)
  Object.assign(URL, { createObjectURL: () => 'blob:file', revokeObjectURL: () => {} })
  await tool('steps')
  await type(input(), 'source')
  await click(button('Run steps'))
  await click(visible('.result-actions button', 'Save')[0])
  await click(all('[role=menuitem]', 'Word')[0])
  expect(sent.find(call => call.path === '/api/workspace/document')!.body).toEqual({ text: 'answer', title: 'Result', format: 'docx' })
  await click(visible('.result-actions button', 'Go on in the chat')[0])
  expect(words).toBe('answer')
  window.removeEventListener('studio:chat-with', hear)
})

it('shows the answer to a goal first and the way there in words', async () => {
  const said = [{ action: 'count', value: '' }, { action: 'find', value: 'May' }, { action: 'finish', value: 'Two dates.' }, { reached: true, reason: '' }]
  answer = () => ({ text: JSON.stringify(said.shift()), model: 'alpha', stats: {} })
  await tool('goal')
  await type(input(), 'On 3 May we eat.\nOn 9 May we sing.\nThen we rest.')
  await type(all<HTMLTextAreaElement>('[data-area=workflowTab] textarea').find(e => e.placeholder.startsWith('For example: Find'))!, 'Find the dates')
  await click(button('Run agent'))
  const results = visible('.work-results')[0]
  expect(results.querySelector('h3')!.textContent).toBe('Result')
  expect(results.querySelector('.result-card__text')!.textContent).toBe('Two dates.')
  const parts = results.querySelector<HTMLDetailsElement>('.result-parts')!
  expect(parts.open).toBe(false)
  expect([...parts.querySelectorAll('header strong')].map(e => e.textContent)).toEqual(['1. Count', '2. Searched for “May”'])
  expect(parts.textContent).toContain('13 words, ')
  expect(results.textContent).not.toContain('{"')
  // lines of the text, not Markdown: each keeps its place and every sign
  expect(parts.querySelector('.result-lines')!.textContent).toBe('On 3 May we eat.\nOn 9 May we sing.')
})

it('opens from the command palette, which knows no model', async () => {
  await act(async () => dialog().close())
  expect(dialog().open).toBe(false)
  await act(async () => { window.dispatchEvent(new CustomEvent('studio:workspace')) })
  expect(dialog().open).toBe(true)
})

const shown = (element: HTMLElement) => !element.closest('[hidden]')
const visible = <T extends HTMLElement>(selector: string, text = '') => all<T>(selector, text).filter(shown)
const area = (name: string) => click(all('.studio-tabs button', name)[0])
const choices = () => visible('.tool-choice button').map(e => e.dataset.tool)

it('begins with every tool of every area, one click away', async () => {
  studio.status = { features: { platform: { apple_silicon: true } } } as unknown as Partial<Status>
  await reopen()
  expect(visible('.tool-pane, .work-input')).toHaveLength(0)
  const cards = visible('.area-card')
  expect(cards.map(card => card.querySelector('strong')!.textContent)).toEqual(all('.studio-tabs button').slice(1, 7).map(tab => tab.textContent))
  // an area with one tool says what it is for, the others list their tools. Songs need a model that cannot be installed at present.
  const listed = Object.values(TOOLS).map(tools => tools.filter(id => (id as Tool) !== 'song').length)
  expect(cards.map(card => card.querySelectorAll('.area-card__tools button').length)).toEqual(listed.map(count => count > 1 ? count : 0))
  await click(visible('.area-card__tools button', 'Read a text aloud')[0])
  await act(async () => { await new Promise(resolve => requestAnimationFrame(resolve)) })
  expect(visible('.area-card')).toHaveLength(0)
  expect(visible('.tool-pane').map(e => e.dataset.pane)).toEqual(['speak'])
  // the entry is gone with the overview: the focus goes on to the tool that is open now
  expect((document.activeElement as HTMLElement).dataset.tool).toBe('speak')
})

it('shows one tool at a time, with its own text field', async () => {
  studio.status = { diktat: { available: true }, features: { platform: { apple_silicon: true } } } as unknown as Partial<Status>
  await reopen()
  await area('Workflows')
  expect(visible('.work-text textarea')).toEqual([input()])
  expect(visible('button', 'Run steps')).toHaveLength(1)
  await type(input(), 'a lake')
  await tool('goal')
  expect(visible('button', 'Run steps')).toHaveLength(0)
  // the same text goes on to the next tool of the area, the other areas have their own
  expect(input().value).toBe('a lake')
  await tool('compare')
  const prompt = visible<HTMLTextAreaElement>('.work-text textarea')[0]
  expect(prompt.value).toBe('')
  await type(prompt, 'a lake')

  await drop(prompt, new File(['x'], 'photo.png', { type: 'image/png' }))
  expect(visible('[role=alert]')[0].textContent).toContain('Choose pictures and clips in the fields further down')
  // the text of a file becomes part of the prompt, its name does not
  await drop(prompt, new File(['at dawn'], 'notes.md', { type: 'text/markdown' }))
  expect(prompt.value).toBe('a lake\n\nat dawn')
  expect(visible('[role=alert]').map(e => e.textContent).join('')).toBe('')
  expect(input().value).toBe('a lake')
})

it('reads text from pictures on Windows and Linux and shows lip sync there once it is installed', async () => {
  studio.status = { diktat: undefined, features: { platform: { os: 'linux', arch: 'arm64', apple_silicon: false }, images: { supported: false, available: false, reason: 'platform' } } } as unknown as Partial<Status>
  // a scan has no text of its own: it is read like a picture. A damaged file is not
  answer = call => call.path === '/api/workspace/vision/ocr' ? { text: 'Grüße' }
    : call.path.includes('damaged') ? Response.json({ detail: 'The PDF could not be read.' }, { status: 422 })
    : call.path.startsWith('/api/dokumente/text') ? Response.json({ detail: 'The file contains no text.', code: 'scan' }, { status: 422 }) : []
  await reopen()
  await tool('steps')
  await drop(input(), new File(['x'], 'damaged.pdf', { type: 'application/pdf' }))
  expect(all('[role=alert]').map(e => e.textContent).join()).toContain('The PDF could not be read.')
  await drop(input(), new File(['x'], 'scan.pdf', { type: 'application/pdf' }))
  expect(input().value).toContain('Grüße')
  await area('Image and video')
  expect(choices()).not.toContain('convert')
  models = [chat('alpha'), chat('wav2lip-96', { role: 'video', backend: 'wav2lip' })]
  await reopen()
  await area('Image and video')
  expect(choices()).toContain('convert')
})

it('says why no pictures can be made here, and offers no tool that would need them', async () => {
  studio.status = { features: { platform: { os: 'linux', arch: 'arm64', apple_silicon: false }, images: { supported: false, available: false, reason: 'platform' } } } as unknown as Partial<Status>
  await reopen()
  expect(visible('.area-card__tools button', 'New clip')).toHaveLength(0)
  await area('Image and video')
  expect(choices()).toEqual(['layers'])
  expect(visible('.tool-need')[0].textContent).toBe('Images are not available on Linux in this version.')
  expect(visible('button', 'Start with an empty page')).toHaveLength(1)
})

it('opens a layout that was saved before the areas were tidied up', async () => {
  localStorage.setItem('studio.layouts', JSON.stringify([
    { name: 'Old', tab: 'overview', split: 60, expert: true }, { name: 'Pictures', tab: 'visualTab', split: 50, expert: false, dock: 'rightDock', wide: true }]))
  await reopen()
  await click(all('.studio-layouts button', 'Pictures')[0])
  expect(visible('.work-area')[0].dataset.area).toBe('visualTab')
  await click(all('.studio-layouts button', 'Old')[0])
  expect(visible('.area-card').length).toBeGreaterThan(0)
  // "expert" of an old layout opens the further settings
  await tool('steps')
  expect(shown(field('Precise or creative'))).toBe(true)
  expect(field('Precise or creative').closest('details')!.open).toBe(true)
})

it('shows the first tool of an area where the chosen one is not here', async () => {
  await tool('song')
  expect(choices()).not.toContain('song')
  expect(visible('.tool-pane').map(e => e.dataset.pane)).toEqual(['speak'])
  models = [chat('alpha'), chat('ace', { role: 'singing', backend: 'acestep' })]
  await reopen()
  await tool('song')
  expect(visible('.tool-pane').map(e => e.dataset.pane)).toEqual(['song'])
})

it('brings a saved layout back with its tool', async () => {
  await tool('batch')
  await type(dialog().querySelector<HTMLInputElement>('input[aria-label="Layout name"]')!, 'Files')
  await click(button('Save layout'))
  await tool('speak')
  await click(all('.studio-layouts button', 'Files')[0])
  expect(visible('.tool-pane .tool-head h3, .tool-pane h3')[0].textContent).toBe('Change several files')
})

it('says for a dropped file what is missing: the speech model or the type', async () => {
  const alerts = () => visible('[role=alert]').map(a => a.textContent).join(' ')
  await tool('steps')
  await drop(input(), new File(['x'], 'talk.mp3', { type: 'audio/mpeg' }))
  expect(alerts()).toContain('Whisper Tiny')
  await drop(input(), new File(['x'], 'data.zip', { type: 'application/zip' }))
  expect(alerts()).toContain('This type of file')
  // a message about this tool is gone at the next one
  await tool('speak')
  expect(alerts()).toBe('')
})

it('shows how far a clip of the assistant is, and takes it when it is complete', async () => {
  studio.status = { diktat: undefined, features: { platform: { apple_silicon: true } } } as unknown as Partial<Status>
  const encoder = new TextEncoder()
  let stream!: ReadableStreamDefaultController<Uint8Array>
  answer = call => call.path.endsWith('/step') ? { text: '{"action":"video","value":"A calm lake"}', model: 'alpha' }
    : call.path !== '/api/workspace/render' ? []
      : call.method === 'GET' ? [{ name: 'wan', kind: 'video', license: 'Apache-2.0', sha256: 'a' }]
        : new Response(new ReadableStream<Uint8Array>({ start: c => { stream = c } }))
  await tool('goal')
  await type(all<HTMLTextAreaElement>('[data-area=workflowTab] textarea').find(e => e.placeholder.startsWith('For example: Find'))!, 'Make a clip')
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
  const file = () => openCode(all('[data-pane=code]')[0], 'let a = 1\n')
  await file()
  await type(input(), 'my notes')
  await type(all<HTMLTextAreaElement>('.step-list textarea')[0], 'one step\nand one more')
  await type(field('What should the model'), 'rename it')
  // the steps, the view and the workflow with branches have a name each
  const names = () => all<HTMLInputElement>('input[aria-label="Workflow name"], input[aria-label="Layout name"]')
  for (const [index, text] of ['Wide', 'Week', 'Letters'].entries()) await type(names()[index], text)
  const compared = () => [...all('[data-pane=diff]')[0].querySelectorAll('textarea')].slice(0, 2)
  await type(compared()[0], 'before'); await type(compared()[1], 'after')
  const graph = () => dialog().querySelector<HTMLTextAreaElement>('.flow-node textarea')!
  await type(graph(), 'my step')
  await reopen()
  await file()
  expect(input().value).toBe('my notes')
  // several lines in one step have become steps of their own
  expect(stepTexts()).toEqual(['one step', 'and one more', ...stepTexts().slice(2)])
  expect(field('What should the model').value).toBe('rename it')
  expect(names().map(e => e.value)).toEqual(['Wide', 'Week', 'Letters'])
  expect(compared().map(e => e.value)).toEqual(['before', 'after'])
  expect(graph().value).toBe('my step')
  // emptied steps stay empty while the window is open
  await writeSteps('only this')
  await type(all<HTMLTextAreaElement>('.step-list textarea')[0], '')
  expect(stepTexts()).toEqual([''])
})

it('goes on with the other tools when one of them breaks', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined)
  await type(input(), 'my notes')
  broken.now = true
  await reopen()
  broken.now = false
  const notice = all('.crash-tool')
  expect(notice).toHaveLength(1)
  expect(input().value).toBe('my notes')
  await click(notice[0].querySelector('button')!)
  expect(all('.crash-tool')).toHaveLength(0)
  vi.restoreAllMocks()
})

it('says that a run is done and leads to its result', async () => {
  const status = () => all('.workspace-bar [role=status]')[0].textContent
  await tool('steps')
  await type(input(), 'source')
  await click(button('Run steps'))
  expect(status()).toBe('Done.')
  await click(button('Go to the result'))
  expect(document.activeElement?.className).toBe('work-results')
  // another area: the old message would be about something else
  await click(all('.studio-tabs button', 'Timeline')[0])
  expect(status()).toBe('')
  expect(button('Go to the result')).toBeUndefined()
})

it('reads an old Windows text with its umlauts and says that it was a guess', async () => {
  await drop(input(), new File([Uint8Array.from([0x67, 0x72, 0xfc, 0xdf, 0x65])], 'alt.txt', { type: 'text/plain' }))
  expect(input().value).toContain('grüße')
  expect(all('[role=status]').map(e => e.textContent).join()).toContain('Read as an older Windows text file: alt.txt.')
  await drop(input(), new File(['grün'], 'neu.txt', { type: 'text/plain' }))
  expect(all('[role=status]').map(e => e.textContent).join()).not.toContain('older Windows')
})

it('takes every dropped file and names the ones it cannot read', async () => {
  answer = () => Response.json({ detail: 'This Word file is damaged.' }, { status: 422 })
  await drop(input(), new File(['first'], 'a.txt', { type: 'text/plain' }), new File(['PK'], 'b.docx'),
    new File(['x'.repeat(400001)], 'big.txt', { type: 'text/plain' }), new File(['last'], 'z.md'))
  const text = input().value
  expect(text).toContain('first')
  expect(text).toContain('last')
  const alert = all('[role=alert]').map(e => e.textContent).join()
  expect(alert).toContain('b.docx: This Word file is damaged.')
  expect(alert).toContain('big.txt: This file is too large. Up to 0.4 MB are possible.')
  expect(alert).not.toContain('a.txt')
})

it('says whether folders have nothing or the input leaves no room', async () => {
  let hits: object[] = []
  answer = call => call.path.startsWith('/api/wissen/suche') ? { treffer: hits } : call.path.endsWith('/step') ? { text: 'x', model: 'alpha' } : []
  const tick = (text: string) => all('label', text).find(e => e.querySelector('[type=checkbox]'))!.querySelector('input')!
  await click(tick('Search shared knowledge'))
  await type(input(), 'y'.repeat(99990))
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
  await tool('compose')
  const compose = button('Compose the piece')
  expect(compose.disabled).toBe(true)
  expect(compose.closest('.tool-go')!.querySelector('.tool-why')!.textContent!.trim()).toBe('No chat model is approved. Ask your IT.')
})

it('leads to the Models page where a chat model is missing', async () => {
  studio.status = { features: { chat: { supported: true, available: false, reason: 'model_missing', detail: 'No chat model yet.' } } } as unknown as Partial<Status>
  await act(async () => root.render(<ToastProvider><Workspace /></ToastProvider>))
  await act(async () => root.render(<ToastProvider key="again"><Workspace /></ToastProvider>))
  await act(async () => host.querySelector('button')!.click())
  await tool('compose')
  const compose = button('Compose the piece')
  expect(compose.disabled).toBe(true)
  expect(compose.closest('.tool-go')!.querySelector('.tool-why')!.textContent).toBe('No chat model yet. Open Models')
  await tool('steps')
  expect(button('Run steps').disabled).toBe(true)
  expect(visible('.tool-why')[0].querySelector('button')!.textContent).toBe('Open Models')
  // the list of tools says it before anybody has opened one
  expect(visible('.tool-choice [data-tool=goal]')[0].textContent).toContain('No model yet')
})

it('changes the width of the columns with the handle, also from the keyboard', async () => {
  await tool('steps')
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

it('has no second page header: screen readers list one for the whole window', async () => {
  // a <header> outside of these is a landmark of the page (the image editor is a window of its own)
  const landmarks = () => all('header').filter(e => !e.closest('article, aside, main, nav, section, .layer-editor'))
  expect(landmarks()).toEqual([])
  await tool('compose')
  expect(landmarks()).toEqual([])
})

const CLOSE = '.workspace-bar__side > .icon-btn:last-child'
/** The browser steps through its history a moment later. */
const travel = (step: () => void) => act(async () => { step(); await new Promise(ok => setTimeout(ok, 40)) })

it('stands in the address, so that Back closes it and Forward opens it where it was', async () => {
  expect(location.hash).toBe('#workspace')
  const entries = history.length
  await tool('learn')
  expect(location.pathname + location.hash).toBe('/chat#workspace/learn')
  // a new chat got its id meanwhile: Back must not lead to an empty one
  renamePage('/chat/abc', null)
  expect(location.pathname + location.hash).toBe('/chat/abc#workspace/learn')
  await travel(() => history.back())
  expect([dialog().open, location.pathname + location.hash]).toEqual([false, '/chat/abc'])
  await travel(() => history.forward())
  expect([dialog().open, all('.work-area:not([hidden])')[0].dataset.area]).toEqual([true, 'learnTab'])
  // the close button takes the entry away again
  await click(dialog().querySelector<HTMLButtonElement>(CLOSE)!)
  await travel(() => {})
  expect([dialog().open, location.pathname + location.hash, history.length]).toEqual([false, '/chat/abc', entries])
})

it('makes way for a compared picture in the viewer and comes back to it', async () => {
  const shot = (id: string) => ({ job: { id: 'job-' + id, image_id: id, sheet: 'B-' + id, state: 'fertig' } })
  Object.assign(studio, { jobs: [shot('1'), shot('2')] })
  let made = 0
  answer = call => call.path === '/api/jobs' ? { id: 'job-' + ++made } : call.path.startsWith('/api/images/') ? { id: call.path.at(-1), file: 'a.png' } : []
  await tool('compare')
  await type(visible<HTMLTextAreaElement>('.work-text textarea')[0], 'a lake')
  await click(button('Fine edges'))
  await click(button('Make both pictures'))
  await act(async () => { await new Promise(done => setTimeout(done, 20)) })
  expect(all('a[href*="/media/"]')).toEqual([])
  const pictures = all<HTMLButtonElement>('.render-pair__open')
  expect(pictures.map(e => e.getAttribute('aria-label'))).toEqual(['View large: As the model recommends', 'View large: Your settings'])
  // the page below shows the viewer
  const seen: string[] = []
  const page = (event: Event) => { seen.push((event as CustomEvent<{ id: string }>).detail.id); history.pushState(null, '', '/bild/2') }
  window.addEventListener('studio:open-image', page)
  await travel(() => pictures[1].click())
  window.removeEventListener('studio:open-image', page)
  expect([seen, dialog().open, location.pathname + location.hash]).toEqual([['2'], false, '/bild/2'])
  await travel(() => history.back())
  expect([dialog().open, location.hash, all('.work-area:not([hidden])')[0].dataset.area]).toEqual([true, '#workspace/compare', 'visualTab'])
  expect(document.activeElement).toBe(pictures[1])
})

it('opens again at the same tool after a reload, and at the overview for an address it does not know', async () => {
  for (const [hash, area] of [['#workspace/speak', 'soundTab'], ['#workspace/gone', undefined]] as const) {
    act(() => root.unmount())
    history.replaceState(null, '', `/chat${hash}`)
    root = createRoot(host)
    await act(async () => root.render(<ToastProvider><Workspace /></ToastProvider>))
    expect([dialog().open, all('.work-area:not([hidden])')[0]?.dataset.area]).toEqual([true, area])
    act(() => dialog().close())
    expect(location.hash).toBe('')
  }
})

it('asks before Back stops a run, and closes what lies on top first', async () => {
  answer = call => call.path.endsWith('/step') ? new Promise(() => {}) : []
  await tool('steps')
  await type(input(), 'source')
  await click(button('Run steps'))
  const confirm = vi.fn(() => false)
  vi.stubGlobal('confirm', confirm)
  await travel(() => history.back())
  expect([dialog().open, location.hash, steps()[0].signal!.aborted]).toEqual([true, '#workspace/steps', false])
  confirm.mockReturnValue(true)
  await travel(() => history.back())
  expect([dialog().open, location.hash, steps()[0].signal!.aborted]).toEqual([false, '', true])

  await tool('layers')
  await click(button('Start with an empty page'))
  const editor = document.querySelector<HTMLDialogElement>('dialog.layer-editor')!
  await travel(() => history.back())
  expect([editor.open, dialog().open, location.hash]).toEqual([false, true, '#workspace/layers'])
})

it('leaves a tool in its own window at work when it closes', async () => {
  const popup = Object.assign(new EventTarget(), { closed: false, document: document.implementation.createHTMLDocument(), close: vi.fn() })
  vi.spyOn(window, 'open').mockReturnValue(popup as unknown as Window)
  let finish = (_: unknown) => {}
  answer = call => call.path.endsWith('/step') ? new Promise(resolve => { finish = resolve }) : []
  await tool('graph')
  const inWindow = (text: string) => Array.from(popup.document.querySelectorAll('button')).find(b => (b.getAttribute('aria-label') ?? b.textContent)!.includes(text))!
  await type(input(), 'source')
  await type(all<HTMLTextAreaElement>('.flow-editor textarea[aria-label*="step 1"]')[0], 'Shorten it')
  await click(all<HTMLButtonElement>('[data-pane=graph] .tool-strip button')[1])
  await click(inWindow('Run workflow'))
  // nothing here runs, so nothing is asked and nothing stops
  await click(dialog().querySelector<HTMLButtonElement>(CLOSE)!)
  expect([dialog().open, steps()[0].signal!.aborted, popup.close.mock.calls.length]).toEqual([false, false, 0])
  await act(async () => finish({ text: 'short text', model: 'alpha', stats: {} }))
  expect(popup.document.body.textContent).toContain('short text')
  // the way back leads to the tool
  await click(inWindow('Dock tool'))
  expect([dialog().open, location.hash, dialog().querySelector('.flow-editor')?.textContent?.includes('short text')]).toEqual([true, '#workspace/graph', true])
})

it('remembers where the columns stand and how wide it is', async () => {
  const view = () => dialog().querySelector<HTMLElement>('.studio-layouts')!
  await type(view().querySelector('select')!, 'rightDock')
  await click(view().querySelector<HTMLInputElement>('input[type=checkbox]')!)
  act(() => root.unmount())
  root = createRoot(host)
  await act(async () => root.render(<ToastProvider><Workspace /></ToastProvider>))
  expect(view().querySelector('select')!.value).toBe('rightDock')
  expect(document.querySelector('dialog.workspace')!.classList).toContain('workspace-wide')
})

it('names the explained differences, not the instruction that Studio wrote itself', async () => {
  await tool('diff')
  const pair = all<HTMLTextAreaElement>('.text-pair textarea')
  await type(pair[0], 'before')
  await type(pair[1], 'after')
  await click(button('Let the model explain the differences'))
  const results = all('.work-results')[0].textContent!
  expect(results).toContain('What the differences mean')
  expect(results).not.toContain('Explain in plain words')
  // the name of the model as in the chat, not its id
  expect(results).toContain('ALPHA · ')
  expect(results).not.toContain('alpha')
})
