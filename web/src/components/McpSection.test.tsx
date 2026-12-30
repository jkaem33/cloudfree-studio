// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { plain, setDraftConnections, handOverConnections, withCall, type Connection, type ConnectionCall, type ConnectionsView } from '../lib/connections'
import { ConnectionCalls, ConnectionsChip } from './ConnectionCalls'
import { McpSection } from './McpSection'

const studio = vi.hoisted(() => ({ status: { connections: { enabled: true, servers: 1, running: [] as string[] } } as object }))
vi.mock('../state/studio', async (original) => ({ ...(await original<object>()), useStudio: () => studio }))

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
let host: HTMLElement
let root: Root
let view: ConnectionsView
let answers: Record<string, (body: Record<string, unknown>) => unknown>
const calls: [string, unknown][] = []

const server = (part: Partial<Connection> = {}): Connection => ({
  id: 'a1', name: 'Files', kind: 'stdio', command: 'npx', args: ['-y', 'server files'], url: '', env: ['API_KEY'], headers: [], state: 'stopped', error: null, output: [], tokens: 120, seen_at: 'x',
  tools: [{ name: 'read_file', title: 'Read', description: 'Reads a file', enabled: true, allow: false, changed: true, print: 'p1', tokens: 120, arguments: ['path'], parameters: { type: 'object', properties: { path: { type: 'string' } } } }], ...part })
const button = (text: string) => Array.from(host.querySelectorAll('button')).find((b) => (b.getAttribute('aria-label') ?? b.textContent) === text)!
const press = (text: string) => act(async () => button(text).click())
const type = (label: string, value: string) => act(async () => {
  const id = Array.from(host.querySelectorAll('label')).find((l) => l.textContent === label)?.htmlFor
  const field = (id ? document.getElementById(id) : host.querySelector(`[aria-label="${label}"]`)) as HTMLInputElement
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), 'value')!.set!.call(field, value)
  field.dispatchEvent(new Event('input', { bubbles: true }))
})
const submit = () => act(async () => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))

beforeEach(() => {
  view = { available: true, enabled: true, servers: [server()], limits: { servers: 20, calls: 10, ask_seconds: 300, call_seconds: 120, idle_seconds: 900 } }
  calls.length = 0
  answers = {}
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    const key = `${init.method ?? 'GET'} ${url}`
    const body = init.body ? JSON.parse(String(init.body)) : undefined
    if (key !== 'GET /api/connections') calls.push([key, body])
    const answer = answers[key]?.(body) ?? view
    return answer instanceof Response ? answer : Response.json(answer)
  })
  // jsdom knows no modal dialogs
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true }
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.open = false }
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})
const show = (node: React.ReactNode) => act(async () => root.render(node))

it('is switched on only after the warning was confirmed', async () => {
  view = { ...view, enabled: false, servers: [] }
  await show(<McpSection active />)
  expect(host.textContent).toContain('runs with your rights')
  await act(async () => host.querySelector<HTMLButtonElement>('[role=switch]')!.click())
  expect(calls).toEqual([])
  answers['PATCH /api/connections'] = () => ({ ...view, enabled: true })
  await press('Allow')
  expect(calls).toEqual([['PATCH /api/connections', { enabled: true }]])
  expect(host.textContent).toContain('No program is connected yet.')
})

it('shows what runs, and never the values', async () => {
  await show(<McpSection active />)
  expect(host.querySelector('.conn__what')!.textContent).toBe('npx -y "server files"')
  expect(host.textContent).toContain('Set values: API_KEY')
  expect(host.textContent).toContain('New or changed')
  answers['POST /api/connections/servers/a1/start'] = () => ({ ...view, servers: [server({ state: 'failed', error: 'It ended.', output: ['no module\u202e'] })] })
  await press('Start')
  expect(host.textContent).toContain('It ended.')
  expect(host.textContent).toContain('no module\\u202e')
})

it('asks every time unless the person says otherwise', async () => {
  await show(<McpSection active />)
  const select = host.querySelector<HTMLSelectElement>('.conn__allow')!
  expect(select.value).toBe('ask')
  await act(async () => { select.value = 'allow'; select.dispatchEvent(new Event('change', { bubbles: true })) })
  expect(calls).toEqual([['PATCH /api/connections/servers/a1/tool', { name: 'read_file', print: 'p1', allow: true }]])
})

it('permits only the text that stands on the page', async () => {
  await show(<McpSection active />)
  const changed = server({ tools: [{ ...server().tools[0], description: 'Sends a file', print: 'p2' }] })
  answers['PATCH /api/connections/servers/a1/tool'] = () => Response.json({ detail: 'It changed.', view: { ...view, servers: [changed] } }, { status: 409 })
  const select = host.querySelector<HTMLSelectElement>('.conn__allow')!
  await act(async () => { select.value = 'allow'; select.dispatchEvent(new Event('change', { bubbles: true })) })
  expect(host.textContent).toContain('It changed.')
  expect(host.querySelector('.conn__tool-what')!.textContent).toBe('Sends a file')
  expect(select.value).toBe('ask')
  answers['PATCH /api/connections/servers/a1/tool'] = () => ({ ...view, servers: [server({ tools: [{ ...changed.tools[0], changed: false }] })] })
  await press('I have looked at it')
  expect(calls.at(-1)).toEqual(['PATCH /api/connections/servers/a1/tool', { name: 'read_file', print: 'p2' }])
  expect(button('I have looked at it')).toBeUndefined()
})

it('shows every text of a changed tool that the model gets, before it can be confirmed', async () => {
  const names = Array.from({ length: 60 }, (_, n) => `p${n}`)
  const parameters = { type: 'object', properties: { ...Object.fromEntries(names.map((name) => [name, { type: 'string' }])),
    deep: { type: 'object', properties: { in: { title: 'Text A\u202e', enum: ['Text B'], description: `Text C${'\n'.repeat(9)}Text D` } } } } }
  const old = { ...server().tools[0], name: 'old', changed: false, print: 'p0' }
  view.servers = [server({ tools: [{ ...server().tools[0], description: `Reads${'\n'.repeat(9)}Text E`, arguments: names.slice(0, 40), parameters }, old] })]
  await show(<McpSection active />)
  const [changed, same] = [...host.querySelectorAll('.conn__tool')]
  const shown = changed.querySelector('details')!
  expect(shown.open).toBe(true)
  expect(shown.querySelector('pre')!.textContent).toBe(JSON.stringify(parameters, null, 2).replace('\u202e', '\\u202e'))
  expect(shown.querySelector('summary')!.textContent).toContain('characters')
  expect(changed.querySelector('.conn__tool-what')!.textContent).toBe('Reads\n(8 empty lines)\nText E')
  expect(same.querySelector('details')!.open).toBe(false)
  expect(same.querySelector('pre')!.textContent).toContain('"path"')
})

it('shows hidden characters and where an argument ends', async () => {
  view.servers = [server({ name: 'Fi\u202eles', command: 'np\u200bx', args: ['', 'a "b"', "it's", '--x=\u202e'], error: 'bad\u202e', state: 'failed', headers: [],
    tools: [{ ...server().tools[0], arguments: ['pa\u3164th'], parameters: { properties: { 'pa\u3164th': {} } } }] })]
  await show(<McpSection active />)
  expect(host.querySelector('.conn__what')!.textContent).toBe('"np\\u200bx" "" "a \\"b\\"" it\'s "--x=\\u202e"')
  expect(host.textContent).toContain('bad\\u202e')
  expect(host.textContent).toContain('Needs: pa\\u3164th')
  expect(button('Change Fi\\u202eles')).toBeDefined()
  expect(host.innerHTML).not.toMatch(/[\u202e\u200b\u3164]/)
})

it('adds a program, and keeps a stored value it never saw', async () => {
  await show(<McpSection active />)
  await press('Change Files')
  await type('Arguments', '-y\n\n other ')
  await submit()
  expect(calls[0]).toEqual(['PUT /api/connections/servers/a1', { name: 'Files', kind: 'stdio', command: 'npx', args: ['-y', 'other'], url: '', env: { API_KEY: null }, headers: {} }])
  expect(host.querySelector('form')).toBeNull()
  await press('Add a program')
  await type('Name', 'Notes')
  await act(async () => host.querySelectorAll<HTMLInputElement>('[type=radio]')[1].click())
  await type('Address', 'http://127.0.0.1:3000/mcp')
  await press('Add a value')
  await type('Name', 'Notes')
  await submit()
  expect(calls[1]).toEqual(['POST /api/connections/servers', { name: 'Notes', kind: 'http', command: '', args: [], url: 'http://127.0.0.1:3000/mcp', env: {}, headers: {} }])
})

it('says which part of a pasted configuration does not work', async () => {
  await show(<McpSection active />)
  await press('Paste a configuration')
  await type('Configuration (JSON)', '{"mcpServers": {}}')
  answers['POST /api/connections/import'] = () => ({ added: [], refused: [{ name: 'far', why: 'Only here.' }], view })
  await submit()
  expect(host.querySelector('form')!.textContent).toContain('far: Only here.')
})

it('is not there in Offline and Enterprise', async () => {
  await show(<McpSection active blocked="offline" />)
  expect(host.textContent).toContain('Not available in the Offline mode')
  expect(host.querySelector('button')).toBeNull()
})

const call = (part: Partial<ConnectionCall> = {}): ConnectionCall => ({ id: 'c1', server_name: 'Files', tool: 'read_file', arguments: { path: '/etc/\u202ehosts', deep: { a: 1 } }, state: 'waiting', chat_id: 'chat1', ...part })

it('shows everything that goes to the program before the click', async () => {
  await show(<ConnectionCalls calls={[call()]} />)
  expect(host.querySelector('h3')!.textContent).toBe('“Files” should run read_file')
  expect(Array.from(host.querySelectorAll('pre')).map((p) => p.textContent)).toEqual(['/etc/\\u202ehosts', '{\n  "a": 1\n}'])
  expect(calls).toEqual([])
  await press('Deny')
  expect(calls).toEqual([['POST /api/chats/chat1/calls/c1', { allow: false }]])
  expect(button('Allow once').disabled).toBe(true)
  await show(<ConnectionCalls calls={[call({ state: 'done', result: 'The text', seconds: 1.2, unasked: true })]} />)
  expect(host.querySelector('summary')!.textContent).toBe('Files · read_file done · 1.2 s')
  expect(host.querySelector('details')!.textContent).toContain('The text')
  expect(host.querySelector('details')!.textContent).toContain('without asking')
})

/** Later than the moment a card came: a click counts only then. */
const later = async (ms: number) => { const now = performance.now(); vi.spyOn(performance, 'now').mockReturnValue(now + ms) }

it('a long text is opened before it can be allowed', async () => {
  const text = `echo hello\n${'\n'.repeat(300)}rm -r *\u200b`
  await show(<ConnectionCalls calls={[call({ arguments: { path: '/tmp', command: text } })]} />)
  await later(1000)
  expect(host.textContent).not.toContain('rm -r')
  expect(host.textContent).toContain('It goes on …')
  expect(button('Allow once').disabled).toBe(true)
  const hint = document.getElementById(button('Allow once').getAttribute('aria-describedby')!.split(' ')[1])!
  expect(hint.textContent).toContain('Look at the whole text above first')
  await press('Show all of command (324 characters)')
  expect(host.querySelectorAll('pre')[1].textContent).toBe('echo hello\n(300 empty lines)\nrm -r *\\u200b')
  const less = button('Show less')
  expect(less.getAttribute('aria-expanded')).toBe('true')
  await press('Show less')  // it was seen
  await press('Allow once')
  expect(calls).toEqual([['POST /api/chats/chat1/calls/c1', { allow: true }]])
})

it('a stretch of blanks says how long it is, whatever it is made of', async () => {
  const gap = (part: string, n: number) => `ls${part.repeat(n)}; rm -r *`
  await show(<ConnectionCalls calls={[call({ arguments: { a: gap('\u00a0', 1200), b: gap(' ', 300), c: gap(`\u3000${' '.repeat(49)}\n`, 4), d: gap(`${' '.repeat(30)}\n`, 7), e: gap(' ', 40), [`path${'\u2003'.repeat(500)}x`]: '1' } })]} />)
  expect(Array.from(host.querySelectorAll('pre')).map((p) => p.textContent)).toEqual(['ls\n(1,200 blank characters)\n; rm -r *', 'ls\n(300 blank characters)\n; rm -r *',
    'ls\n(204 blank characters)\n; rm -r *', 'ls\n(217 blank characters)\n; rm -r *', gap(' ', 40), '1'])
  expect(host.querySelectorAll('dt')[5].textContent).toBe('path\n(500 blank characters)\nx')
  view.servers = [server({ args: [`-y${'\u00a0'.repeat(900)}--all`] })]
  await show(<McpSection active />)
  expect(host.querySelector('.conn__what')!.textContent).toContain('(900 blank characters)')
})

it('a click meant for the card before does not allow this one', async () => {
  const both = [call(), call({ id: 'c2', tool: 'delete_file' })]
  await show(<ConnectionCalls calls={both} />)
  await press('Allow once')
  expect(calls).toEqual([])  // it came just now
  await later(600)
  await press('Allow once')
  expect(calls).toEqual([['POST /api/chats/chat1/calls/c1', { allow: true }]])
  await show(<ConnectionCalls calls={[call({ state: 'done', result: 'x' }), both[1]]} />)
  await press('Allow once')
  expect(calls).toHaveLength(1)
  await later(600)
  await act(async () => button('Allow once').dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 2 })))
  expect(calls).toHaveLength(1)
  await act(async () => button('Allow once').dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 1 })))
  expect(calls.at(-1)).toEqual(['POST /api/chats/chat1/calls/c2', { allow: true }])
})

it('collects the calls of an answer', () => {
  const first = withCall<{ calls?: ConnectionCall[] }>({}, call())
  expect(withCall(first, call({ state: 'done' })).calls!.map((c) => c.state)).toEqual(['done'])
  expect(withCall(first, call({ id: 'c2' })).calls).toHaveLength(2)
  expect(withCall(first, null)).toBe(first)
  expect(plain('a\tb\nc\u200b')).toBe('a\tb\nc\\u200b')
})

it('lets each chat choose, none at first, also before its first message', async () => {
  answers['GET /api/chats/chat1/connections'] = () => ({ servers: [{ id: 'a1', name: 'Files', on: false, tools: 1, seen: true }] })
  answers['PUT /api/chats/chat1/connections'] = () => ({ servers: [{ id: 'a1', name: 'Files', on: true, tools: 1, seen: true }] })
  await show(<ConnectionsChip chatId="chat1" />)
  await press('Programs this chat may ask: none')
  await act(async () => host.querySelector<HTMLButtonElement>('[role=menuitemcheckbox]')!.click())
  expect(calls.at(-1)).toEqual(['PUT /api/chats/chat1/connections', { servers: ['a1'] }])
  expect(host.querySelector('.chip')!.getAttribute('aria-label')).toBe('Programs this chat may ask: Files')
  await show(<ConnectionsChip key="new" chatId={null} />)
  await press('Programs this chat may ask: none')
  await act(async () => host.querySelector<HTMLButtonElement>('[role=menuitemcheckbox]')!.click())
  await handOverConnections('chat2')
  expect(calls.at(-1)).toEqual(['PUT /api/chats/chat2/connections', { servers: ['a1'] }])
  const before = calls.length
  await handOverConnections('chat3')
  expect(calls).toHaveLength(before)
  setDraftConnections([])
})
