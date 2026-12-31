// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { ChatMeter } from './ChatMeter'
import { UpdateSection } from './UpdateSection'
import { variables } from './LocalApiPrograms'
import { LocalApiSection, curlExample } from './LocalApiSection'
import { setLang } from '../i18n'
import type { ChatContextInfo, ChatMeterInfo, LocalApiView, UpdateView } from '../api/types'

/* Package 5 (2.1): chat meter, "About & updates" (network only on click), local API settings. */

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLDivElement
let root: Root
let calls: { method: string; url: string; body: unknown }[]
let routes: Record<string, (body: unknown) => { status?: number; json: unknown }>

beforeEach(() => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.setAttribute('open', '')
  }
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.removeAttribute('open')
  }
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  calls = []
  routes = {}
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = (init?.method ?? 'GET').toUpperCase()
      const body = init?.body ? JSON.parse(String(init.body)) : undefined
      calls.push({ method, url, body })
      const route = routes[`${method} ${url}`]
      if (!route) return new Response(JSON.stringify({ detail: 'not mocked' }), { status: 404, headers: { 'Content-Type': 'application/json' } })
      const r = route(body)
      return new Response(JSON.stringify(r.json), { status: r.status ?? 200, headers: { 'Content-Type': 'application/json' } })
    }),
  )
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
  vi.useRealTimers()
  setLang('en', { persist: false })
})

/** Let pending fetches and their state updates settle. */
async function settle(times = 4) {
  for (let i = 0; i < times; i++) await act(async () => await Promise.resolve())
}

function click(el: Element | null | undefined) {
  expect(el).toBeTruthy()
  act(() => (el as HTMLElement).click())
}

function button(text: string): HTMLButtonElement | undefined {
  return [...document.querySelectorAll('button')].find((b) => b.textContent?.includes(text)) as HTMLButtonElement | undefined
}

/* ---------- chat meter ---------- */

const ctx = (tokens: number | null, extra: Partial<ChatContextInfo> = {}): ChatContextInfo => ({ tokens, limit: 65536, warn_at: 49152, ...extra })
const meter: ChatMeterInfo = {
  last: { tokens_per_second: 42.5, seconds: 19.25, first_token_seconds: 0.8, tokens: 812, thinking_seconds: null, at: null },
  total_seconds: 192,
  answers: 7,
}

describe('ChatMeter', () => {
  it('is a real meter with a full text value', () => {
    act(() => root.render(<ChatMeter ctx={ctx(12288)} meter={meter} />))
    const m = host.querySelector('[role="meter"]')!
    expect(m.getAttribute('aria-valuemin')).toBe('0')
    expect(m.getAttribute('aria-valuemax')).toBe('65536')
    expect(m.getAttribute('aria-valuenow')).toBe('12288')
    expect(m.getAttribute('aria-valuetext')).toBe('Room in the chat: 19% full, about 25 of 131 pages of text.')
    expect(m.getAttribute('aria-label')).toBe('Room in the chat')
    expect(host.textContent).toContain('19% full')
    // no warning at this level, but the icon keeps its box (no shift when it appears)
    expect(host.querySelector('.chat-meter__icon svg')).toBeNull()
    expect(host.querySelector('.chat-meter__icon')).not.toBeNull()
  })

  it('warns near the limit and when full, not by colour alone', () => {
    act(() => root.render(<ChatMeter ctx={ctx(50000)} meter={meter} />))
    expect(host.querySelector('.chat-meter--warn')).not.toBeNull()
    expect(host.querySelector('.chat-meter__icon svg')).not.toBeNull()
    expect(host.querySelector('[role="meter"]')!.getAttribute('aria-valuetext')).toContain('Nearly full.')
    act(() => root.render(<ChatMeter ctx={ctx(70000)} meter={meter} />))
    const m = host.querySelector('[role="meter"]')!
    expect(host.querySelector('.chat-meter--full')).not.toBeNull()
    // aria-valuenow stays inside min..max
    expect(m.getAttribute('aria-valuenow')).toBe('65536')
    expect(m.getAttribute('aria-valuetext')).toContain('Full.')
  })

  it('marks an estimate', () => {
    act(() => root.render(<ChatMeter ctx={ctx(2048, { estimated: true })} meter={meter} />))
    expect(host.textContent).toContain('~3% full')
    expect(host.querySelector('[role="meter"]')!.getAttribute('aria-valuetext')).toContain('about 3% full, 4 of 131 pages')
  })

  it('opens the details with the keyboard button and closes with Escape', () => {
    act(() => root.render(<ChatMeter ctx={ctx(12288)} meter={meter} />))
    const more = host.querySelector<HTMLButtonElement>('.chat-meter__more')!
    expect(more.getAttribute('aria-label')).toBe('Room, speed and time')
    expect(more.getAttribute('aria-expanded')).toBe('false')
    click(more)
    expect(more.getAttribute('aria-expanded')).toBe('true')
    const dialog = host.querySelector('[role="dialog"]')!
    expect(dialog.id).toBe(more.getAttribute('aria-controls'))
    const text = dialog.textContent ?? ''
    expect(text).toContain('about 26 words per second, 490 words')
    expect(text).toContain('19.3 s')
    expect(text).toContain('0.8 s')
    expect(text).toContain('3 min 12 s for 7 answers')
    act(() => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' })))
    expect(more.getAttribute('aria-expanded')).toBe('false')
    expect(document.activeElement).toBe(more)
  })

  it('says when nothing was measured, in German too', () => {
    setLang('de', { persist: false })
    act(() => root.render(<ChatMeter ctx={ctx(null)} meter={{ last: null, total_seconds: 0, answers: 0 }} />))
    expect(host.textContent).toContain('0\u00a0% voll')
    click(host.querySelector('.chat-meter__more'))
    expect(host.querySelector('[role="dialog"]')!.textContent).toContain('In diesem Chat ist noch keine Antwort gemessen.')
  })

  it('renders nothing without a context', () => {
    act(() => root.render(<ChatMeter ctx={null} meter={meter} />))
    expect(host.innerHTML).toBe('')
  })
})

/* ---------- About & updates ---------- */

function updateView(over: Partial<UpdateView> = {}): UpdateView {
  return {
    current: '2.1.0',
    repo_url: 'https://github.com/jkaem33/cloudfree-studio',
    releases_url: 'https://github.com/jkaem33/cloudfree-studio/releases',
    install: { kind: 'git', can_apply: true, reason: null, head: 'v2.1.0', shell: null, restart: 'manual' },
    check: null,
    apply: { state: 'idle', target: null, previous: null, step: null, started_at: null, finished_at: null, log_tail: [], error: null, exit_code: null, restart_needed: false },
    ...over,
  }
}

const newer = (over: Partial<NonNullable<UpdateView['check']>> = {}): NonNullable<UpdateView['check']> => ({
  state: 'ok',
  checked_at: new Date().toISOString(),
  latest: '2.1.1',
  tag: 'v2.1.1',
  name: 'Cloudfree Studio 2.1.1',
  published_at: '2026-12-20T10:00:00Z',
  url: 'https://github.com/jkaem33/cloudfree-studio/releases/tag/v2.1.1',
  notes: '## Fixes\n- <img src="https://evil.example/x.png"> stays text',
  newer: true,
  error: null,
  ...over,
})

describe('UpdateSection', () => {
  it('never asks GitHub on its own: only GET on open, POST only on click', async () => {
    vi.useFakeTimers()
    routes['GET /api/update'] = () => ({ json: updateView() })
    routes['POST /api/update/check'] = () => ({ json: updateView({ check: newer({ newer: false, latest: '2.1.0', tag: 'v2.1.0' }) }) })
    act(() => root.render(<UpdateSection active version="2.1.0" />))
    await settle()
    // time passes, the window gets focus: still no check
    await act(async () => {
      vi.advanceTimersByTime(120_000)
    })
    act(() => window.dispatchEvent(new Event('focus')))
    await settle()
    expect(calls.filter((c) => c.url === '/api/update/check')).toHaveLength(0)
    expect(calls.every((c) => c.method === 'GET' && c.url === '/api/update')).toBe(true)
    expect(host.textContent).toContain('Cloudfree Studio 2.1.0')
    expect(host.textContent).toContain('From Git at v2.1.0')

    click(button('Check for updates'))
    await settle()
    expect(calls.filter((c) => c.method === 'POST' && c.url === '/api/update/check')).toHaveLength(1)
    expect(host.textContent).toContain('Cloudfree Studio 2.1.0 is up to date.')
  })

  it('shows a failed check as an error, never as up to date', async () => {
    routes['GET /api/update'] = () => ({ json: updateView() })
    routes['POST /api/update/check'] = () => ({
      json: updateView({
        check: newer({ state: 'error', newer: false, latest: null, tag: null, url: null, notes: '', error: { code: 'offline', status: null, detail: 'No connection to GitHub.' } }),
      }),
    })
    act(() => root.render(<UpdateSection active />))
    await settle()
    click(button('Check for updates'))
    await settle()
    expect(host.textContent).not.toContain('up to date')
    const alert = host.querySelector('[role="alert"]')!
    expect(alert.textContent).toContain('it is not known whether an update exists')
    expect(alert.textContent).toContain('No connection to GitHub.')
  })

  it('shows a refused click (too soon) as an error', async () => {
    routes['GET /api/update'] = () => ({ json: updateView() })
    routes['POST /api/update/check'] = () => ({ status: 429, json: { detail: 'Wait a few seconds before checking again.' } })
    act(() => root.render(<UpdateSection active />))
    await settle()
    click(button('Check for updates'))
    await settle()
    expect(host.querySelector('[role="alert"]')!.textContent).toContain('Wait a few seconds')
    expect(host.textContent).not.toContain('up to date')
  })

  it('shows notes as plain text and installs in two confirmed steps', async () => {
    let state: UpdateView = updateView()
    routes['GET /api/update'] = () => ({ json: state })
    routes['POST /api/update/check'] = () => {
      state = updateView({ check: newer() })
      return { json: state }
    }
    routes['POST /api/update/apply'] = () => {
      state = { ...state, apply: { ...state.apply, state: 'running', target: 'v2.1.1', previous: 'v2.1.0', step: 'python', log_tail: ['::previous v2.1.0', '::step fetch', 'Resolved 40 packages'] } }
      return { status: 202, json: state }
    }
    routes['POST /api/update/restart'] = () => ({ status: 202, json: { restarting: true, mode: 'manual' } })
    act(() => root.render(<UpdateSection active />))
    await settle()
    click(button('Check for updates'))
    await settle()
    expect(host.textContent).toContain('Version 2.1.1 is available.')
    const notes = host.querySelector('[role="region"]')!
    expect(notes.getAttribute('tabindex')).toBe('0')
    expect(notes.getAttribute('aria-label')).toBe('Release notes for version 2.1.1')
    // plain text: the tag is shown, never rendered or loaded
    expect(notes.querySelector('img')).toBeNull()
    expect(notes.textContent).toContain('<img src=')
    const link = host.querySelector<HTMLAnchorElement>('a.upd__link')!
    expect(link.href).toBe('https://github.com/jkaem33/cloudfree-studio/releases/tag/v2.1.1')
    expect(link.rel).toContain('noopener')

    click(button('Download and install …'))
    expect(host.querySelector('dialog[open]')?.textContent).toContain('Download and install 2.1.1?')
    expect(calls.some((c) => c.url === '/api/update/apply')).toBe(false)
    click([...host.querySelectorAll('dialog[open] button')].find((b) => b.textContent === 'Download and install'))
    await settle()
    expect(calls.find((c) => c.url === '/api/update/apply')?.body).toEqual({ tag: 'v2.1.1', confirm: true })
    expect(host.textContent).toContain('Step 3 of 4: loading the packages')
    expect(host.querySelector('[role="log"]')?.textContent).toBe('Step 1 of 4: fetching the new version\nResolved 40 packages')

    // the server finishes: the poll (GET once a second) sees it
    state = { ...state, apply: { ...state.apply, state: 'done', step: 'web', restart_needed: true } }
    await act(async () => await new Promise((r) => setTimeout(r, 1100)))
    await settle()
    expect(host.textContent).toContain('2.1.1 is installed.')
    expect(calls.some((c) => c.url === '/api/update/restart')).toBe(false)
    click(button('Restart now …'))
    expect(host.querySelector('dialog[open]')?.textContent).toContain('./start.sh')
    click([...host.querySelectorAll('dialog[open] button')].find((b) => b.textContent === 'Restart'))
    await settle()
    expect(calls.find((c) => c.url === '/api/update/restart')?.body).toEqual({ confirm: true })
    expect(host.textContent).toContain('Cloudfree Studio has stopped.')
  })

  it('explains why it cannot update itself and links to the releases', async () => {
    routes['GET /api/update'] = () => ({
      json: updateView({ install: { kind: 'git', can_apply: false, reason: 'not_on_release', head: null, shell: 'mac-app', restart: 'auto' } }),
    })
    routes['POST /api/update/check'] = () => ({
      json: updateView({ install: { kind: 'git', can_apply: false, reason: 'not_on_release', head: null, shell: 'mac-app', restart: 'auto' }, check: newer() }),
    })
    setLang('de', { persist: false })
    act(() => root.render(<UpdateSection active />))
    await settle()
    expect(host.textContent).toContain('Aus Git (Entwicklungsstand)')
    // before any check: the reason and the releases page are shown already
    expect(host.textContent).toContain('keine fertige Version')
    expect(host.querySelector('a[href="https://github.com/jkaem33/cloudfree-studio/releases"]')).not.toBeNull()
    click(button('Nach Updates suchen'))
    await settle()
    expect(button('Laden und installieren …')).toBeUndefined()
    expect(host.textContent).toContain('keine fertige Version')
    // the reason is shown once, the release of the found version replaces the releases page link
    expect(host.textContent!.split('kann sich hier nicht selbst aktualisieren').length).toBe(2)
    expect(host.querySelector('a[href="https://github.com/jkaem33/cloudfree-studio/releases"]')).toBeNull()
    expect(host.textContent).toContain('SHA256SUMS.txt')
  })

  it('says that Studio starts no new work until the restart', async () => {
    const run = { state: 'done' as const, target: 'v2.1.1', previous: 'v2.1.0', step: 'web' as const, started_at: null, finished_at: null, log_tail: [], error: null, exit_code: 0, restart_needed: true, locked: true }
    routes['GET /api/update'] = () => ({ json: updateView({ apply: run }) })
    act(() => root.render(<UpdateSection active />))
    await settle()
    expect(host.textContent).toContain('starts no new answers, image jobs or downloads')
    routes['GET /api/update'] = () => ({
      json: updateView({ apply: { ...run, state: 'failed', exit_code: 7, error: 'deps failed', restart_needed: false } }),
    })
    act(() => root.render(<UpdateSection active key="again" />))
    await settle()
    expect(host.textContent).toContain('Some of the files are already new')
    expect(host.textContent).not.toContain('keeps running with the version it had')
  })

  it('offers three ways on after a failure: once more, back, restart', async () => {
    const failed = { state: 'failed' as const, target: 'v2.1.1', previous: 'v2.1.0', step: 'python' as const, started_at: null, finished_at: null, log_tail: [], error: 'No internet.', exit_code: 7, restart_needed: false, locked: true, retry: 'v2.1.1', back: 'v2.1.0' }
    let state = updateView({ check: newer(), apply: failed })
    routes['GET /api/update'] = () => ({ json: state })
    routes['POST /api/update/apply'] = () => {
      state = { ...state, apply: { ...failed, state: 'running' } }
      return { status: 202, json: state }
    }
    routes['POST /api/update/restart'] = () => ({ status: 202, json: { restarting: true, mode: 'manual' } })
    act(() => root.render(<UpdateSection active />))
    await settle()
    // not a second, different button for the same thing
    expect(button('Download and install …')).toBeUndefined()

    click(button('Restart Studio …'))
    expect(host.querySelector('dialog[open]')?.textContent).toContain('goes back to the previous version by itself')
    click([...host.querySelectorAll('dialog[open] button')].find((b) => b.textContent === 'Cancel'))
    click(button('Back to the previous version …'))
    expect(host.querySelector('dialog[open]')?.textContent).toContain('Go back to version 2.1.0?')
    click([...host.querySelectorAll('dialog[open] button')].find((b) => b.textContent === 'Go back'))
    await settle()
    expect(calls.filter((c) => c.url === '/api/update/apply').at(-1)?.body).toEqual({ tag: 'v2.1.0', confirm: true })

    state = updateView({ apply: failed })
    act(() => root.render(<UpdateSection active key="again" />))
    await settle()
    click(button('Try again'))
    await settle()
    expect(calls.filter((c) => c.url === '/api/update/apply').at(-1)?.body).toEqual({ tag: 'v2.1.1', confirm: true })
  })

  it('offers no way back when nothing was replaced', async () => {
    routes['GET /api/update'] = () => ({
      json: updateView({ apply: { state: 'failed', target: 'v2.1.1', previous: 'v2.1.0', step: 'fetch', started_at: null, finished_at: null, log_tail: [], error: 'Offline.', exit_code: 5, restart_needed: false, locked: false, retry: 'v2.1.1', back: null } }),
    })
    act(() => root.render(<UpdateSection active />))
    await settle()
    expect(button('Try again')).toBeDefined()
    expect(button('Back to the previous version …')).toBeUndefined()
    expect(button('Restart Studio …')).toBeUndefined()
    expect(host.textContent).toContain('keeps running with the version it had')
  })

  it.each([
    ['mac', 'mac-app', 'macos', 'Cloudfree-2.1.1-macOS-arm64.zip', 'Dennoch öffnen'],
    ['exe', 'desktop', 'windows', 'Cloudfree-Studio_2.1.1_x64-setup.exe', 'Trotzdem ausführen'],
    ['deb', 'desktop', 'linux', 'Cloudfree-Studio_2.1.1_amd64.deb', 'sudo apt install ./Cloudfree-Studio_2.1.1_amd64.deb'],
    ['appimage', 'desktop', 'linux', 'Cloudfree-Studio_2.1.1_amd64.AppImage', 'Als Programm ausführen'],
  ] as const)('names the one file and three steps for a ready-made app: %s', async (kind, shell, os, name, hint) => {
    const url = `https://github.com/jkaem33/cloudfree-studio/releases/download/v2.1.1/${name}`
    const install = { kind: 'archive' as const, can_apply: false, reason: 'not_git' as const, head: null, shell, restart: 'auto' as const, package: kind }
    routes['GET /api/update'] = () => ({ json: updateView({ install, check: newer({ file: { name, url } }) }) })
    setLang('de', { persist: false })
    act(() => root.render(<UpdateSection active os={os} />))
    await settle()
    expect(host.querySelectorAll('.upd__steps li')).toHaveLength(3)
    expect(host.querySelector('.upd__steps')!.textContent).toContain(hint)
    const link = host.querySelector<HTMLAnchorElement>('.upd__steps a')!
    expect(link.href).toBe(url)
    expect(link.textContent).toBe(name)
    // nothing about Git for somebody who never used it
    expect(host.textContent).not.toContain('Git ')
    expect(/\bMac\b/.test(host.textContent!)).toBe(os === 'macos')
  })
})

/* ---------- Local API ---------- */

function apiView(over: Partial<LocalApiView> = {}): LocalApiView {
  return {
    enabled: true,
    has_token: true,
    token_hint: 'cfs_…abcd',
    base_url: 'http://127.0.0.1:8790/v1',
    anthropic_base_url: 'http://127.0.0.1:8790',
    terminal: '/repo/studio',
    shell: 'sh',
    model: 'qwen3.6-35b-a3b-4bit',
    context_length: 65536,
    embeddings: false,
    limits: { requests_per_minute: 240, max_body_bytes: 4194304, max_tokens: 8192, max_messages: 2000, max_waiting: 4 },
    stats: { requests: 3, last_at: null, active: 0 },
    ...over,
  }
}

describe('LocalApiSection', () => {
  it('is off by default and turns on with the switch', async () => {
    routes['GET /api/local-api'] = () => ({ json: apiView({ enabled: false, has_token: false, token_hint: null }) })
    routes['PATCH /api/local-api'] = (b) => ({ json: apiView({ enabled: (b as { enabled: boolean }).enabled }) })
    act(() => root.render(<LocalApiSection active />))
    await settle()
    const sw = host.querySelector('[role="switch"]')!
    expect(sw.getAttribute('aria-checked')).toBe('false')
    expect(host.textContent).not.toContain('Address')
    click(sw)
    await settle()
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ enabled: true })
    expect(host.querySelector('[role="switch"]')!.getAttribute('aria-checked')).toBe('true')
    expect(host.textContent).toContain('http://127.0.0.1:8790/v1')
  })

  it('keeps the token hidden until asked, and asks before replacing it', async () => {
    routes['GET /api/local-api'] = () => ({ json: apiView() })
    routes['GET /api/local-api/token'] = () => ({ json: { token: 'cfs_secret_token_abcd' } })
    routes['POST /api/local-api/token'] = () => ({ json: { token: 'cfs_new_token_wxyz' } })
    act(() => root.render(<LocalApiSection active />))
    await settle()
    expect(host.textContent).not.toContain('cfs_secret')
    expect(host.textContent).toContain('Hidden (cfs_…abcd)')
    expect(host.querySelector('pre')?.textContent).toContain('Bearer <token>')
    expect(host.querySelector('pre')?.textContent).toContain('curl http://127.0.0.1:8790/v1/chat/completions')
    expect(calls.some((c) => c.url === '/api/local-api/token')).toBe(false)

    click(button('Show'))
    await settle()
    expect(host.textContent).toContain('cfs_secret_token_abcd')
    expect(host.querySelector('pre')?.textContent).toContain('Bearer cfs_secret_token_abcd')
    click(button('Hide'))
    expect(host.textContent).not.toContain('cfs_secret')

    click(button('New key …'))
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
    expect(host.querySelector('dialog[open]')?.textContent).toContain('stops working at once')
    click([...host.querySelectorAll('dialog[open] button')].find((b) => b.textContent === 'Make new key'))
    await settle()
    expect(calls.filter((c) => c.method === 'POST' && c.url === '/api/local-api/token')).toHaveLength(1)
    // it was hidden, so the new one stays hidden too
    expect(host.textContent).not.toContain('cfs_new_token')
  })

  it('shows the terminal and coding agents their values, with the token only when it is shown', async () => {
    routes['GET /api/local-api'] = () => ({ json: apiView() })
    routes['GET /api/local-api/token'] = () => ({ json: { token: 'cfs_secret_token_abcd' } })
    act(() => root.render(<LocalApiSection active />))
    await settle()
    const texts = () => [...host.querySelectorAll('.lapi__programs pre')].map((e) => e.textContent!)
    expect(texts()[0]).toBe('/repo/studio "What is a haiku?"')
    expect(texts()[1]).toContain("export ANTHROPIC_BASE_URL='http://127.0.0.1:8790'\nexport ANTHROPIC_AUTH_TOKEN='<token>'")
    expect(host.querySelector('.lapi__programs dl')!.textContent).toContain('qwen3.6-35b-a3b-4bit')
    click(button('Show'))
    await settle()
    expect(texts()[2]).toContain("export CFS_TOKEN='cfs_secret_token_abcd'")
  })

  it('writes variables for PowerShell', () => {
    expect(variables('powershell', { A: "it's" })).toBe("$env:A = 'it''s'")
    expect(variables('sh', { A: "it's" })).toBe("export A='it'\\''s'")
  })

  it('builds the curl example with the given address', () => {
    expect(curlExample('http://127.0.0.1:8790/v1', null)).toContain('-H "Authorization: Bearer <token>"')
    expect(curlExample('http://127.0.0.1:8790/v1', 'cfs_x')).toContain('Bearer cfs_x')
  })
})

/* ---------- chat as HTML ---------- */

describe('chat HTML export link', () => {
  it('points at the server route with the language and downloads through a real link', async () => {
    const { chatHtmlUrl } = await import('../api/client')
    const { downloadLink } = await import('../lib/chatExport')
    expect(chatHtmlUrl('a b/c', 'de')).toBe('/api/chats/a%20b%2Fc/export.html?lang=de')
    const seen: { href: string | null; download: boolean }[] = []
    const spy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      seen.push({ href: this.getAttribute('href'), download: this.hasAttribute('download') })
    })
    downloadLink(chatHtmlUrl('c1', 'en'))
    spy.mockRestore()
    expect(seen).toEqual([{ href: '/api/chats/c1/export.html?lang=en', download: true }])
    // the link is gone again
    expect(document.querySelector('a[download]')).toBeNull()
  })
})
