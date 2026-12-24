// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Status } from '../api/types'
import { setLang } from '../i18n'
import { applyTheme, setTheme } from '../lib/theme'
import app from '../styles/app.css?raw'
import controls from '../styles/controls.css?raw'
import script from '../../public/theme.js?raw'
import { ShortcutsDialog } from './Controls'
import { SecurityStatus } from './SecurityStatus'
import { StatusRows } from './StatusRows'
import { SettingsPage } from './Settings'

/* The look of the window: theme from the first moment on, the settings page's search and modes, shared controls. */

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const studio = vi.hoisted(() => ({ value: {} as Record<string, unknown> }))
vi.mock('../state/studio', async (original) => ({ ...(await original<object>()), useStudio: () => studio.value }))

let host: HTMLElement
let root: Root
let systemDark = false

beforeEach(() => {
  systemDark = false
  localStorage.clear()
  setLang('en', { persist: false })
  vi.stubGlobal('matchMedia', (media: string) => ({
    media, matches: media.includes('dark') && systemDark, addEventListener() {}, removeEventListener() {},
  }))
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('fetch', async () => Response.json({}, { status: 404 }))
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  document.head.innerHTML = ''
  document.documentElement.removeAttribute('data-theme')
  document.documentElement.removeAttribute('style')
  vi.unstubAllGlobals()
})

describe('theme', () => {
  const meta = (name: string) => document.querySelector(`meta[name="${name}"]`)!.getAttribute('content')

  it.each([
    [null, false, 'light'], [null, true, 'light'], ['light', true, 'light'], ['dark', false, 'dark'],
    ['system', false, 'light'], ['system', true, 'dark'],
  ])('saved %s with a dark system %s is %s, before the first paint and after it', (saved, system, expected) => {
    document.head.innerHTML = '<meta name="color-scheme" content="only light"><meta name="theme-color" content="#ffffff">'
    systemDark = system
    if (saved) localStorage.setItem('studio.theme', saved)
    ;(0, eval)(script)
    expect(document.documentElement.dataset.theme ?? 'light').toBe(expected)
    const early = [meta('color-scheme'), meta('theme-color')]
    applyTheme()
    expect(document.documentElement.dataset.theme).toBe(expected)
    expect([meta('color-scheme'), meta('theme-color')]).toEqual(early)
    // the colour for the first moment must not stay when the theme changes later
    expect(document.documentElement.style.backgroundColor).toBe('')
  })
})

describe('settings page', () => {
  const show = async (status: Partial<Status>) => {
    studio.value = {
      connection: 'online', status: { llm: {}, ...status }, settings: null, reloadSettings: async () => {}, patchSettings: async () => {},
    }
    await act(async () => root.render(<SettingsPage active showMenuButton={false} onOpenDrawer={() => {}} />))
  }
  const titles = () => [...host.querySelectorAll<HTMLElement>('.set-sec')].filter((s) => !s.hidden).map((s) => s.querySelector('h2')?.textContent)

  it('has its own section for the theme and follows a change from elsewhere', async () => {
    await show({})
    const select = [...host.querySelectorAll('select')].find((s) => s.querySelector('option[value=system]'))!
    expect(titles()).toContain('Appearance')
    expect(select.value).toBe('light')
    act(() => setTheme('dark'))
    expect(select.value).toBe('dark')
  })

  it('says when no setting matches and clears the search', async () => {
    await show({})
    const field = host.querySelector<HTMLInputElement>('input[type=search]')!
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(field, 'zzz')
      field.dispatchEvent(new Event('input', { bubbles: true }))
    })
    expect(titles()).toEqual([])
    expect(host.textContent).toContain('No setting matches “zzz”.')
    await act(async () => [...host.querySelectorAll('button')].find((b) => b.textContent === 'Clear search')!.click())
    expect(titles()).toContain('Appearance')
  })

  it('names the version in the restricted modes too', async () => {
    await show({ version: '3.0.0', enterprise: true, protection: { mode: 'offline' } } as Partial<Status>)
    expect(titles()).toContain('About & updates')
    expect(host.textContent).toContain('Cloudfree Studio 3.0.0')
  })
})

it('the row for security names the mode', () => {
  studio.value = { connection: 'online', status: { protection: { mode: 'offline', switchable: true } } }
  act(() => root.render(<SecurityStatus />))
  expect(host.querySelector('.engine-row')!.textContent).toMatch(/, Offline$/)
})

it('the shortcuts dialog lists the workspace keys', () => {
  act(() => root.render(<ShortcutsDialog onClose={() => {}} />))
  const text = host.textContent!
  expect(text).toContain('Open the guide')
  expect(text).toContain('F1')
  expect(text).toContain('Switch between the seven areas')
})

describe('style sheets', () => {
  const block = (css: string, start: string, from = 0) => {
    const at = css.indexOf(start, from)
    if (at < 0) return ''
    let depth = 0
    for (let i = css.indexOf('{', at); i < css.length; i++) {
      if (css[i] === '{') depth++
      if (css[i] === '}' && !--depth) return css.slice(at, i + 1)
    }
    return ''
  }

  it('leaves notices out of a printed chat', () => {
    expect(block(app, '@media print')).toContain('.toasts')
  })

  it('shows what is chosen in Windows contrast themes, where fills disappear', () => {
    const forced = block(controls, '@media (forced-colors: active)')
    for (const chosen of ['[aria-pressed', '.nav-item.is-on', '.seg__opt', '.switch']) expect(forced, chosen).toContain(chosen)
  })

  it('gives plain fields a border that can be seen', () => {
    for (const css of [block(app, '\n.input {'), block(app, '\n.side-search__input {')]) expect(css).toContain('var(--line-control)')
    expect(controls).toContain('var(--line-control)')
  })
})

it('lets the header give way in a narrow window, so no button leaves the screen', () => {
  // jsdom has no layout: the rules that keep new chat and model status on screen at 320 and 744 px
  expect(app).toMatch(/\.gallery-search \{[^}]*flex: 0 1 [^}]*min-width: \d+px/)
  const narrow = app.split('@media (max-width: 380px)').slice(1).map(rule => rule.split('@media')[0])
  expect(narrow.some(rule => /\.pane-head__title \{\s*min-width: 1\.5em/.test(rule) && /\.pill-wrap \{\s*flex: 0 1 auto;\s*min-width: 0/.test(rule))).toBe(true)
})

it('the settings list their sections, and the list follows the search', async () => {
  studio.value = { connection: 'online', status: { llm: {} }, settings: null, reloadSettings: async () => {}, patchSettings: async () => {} }
  Element.prototype.scrollIntoView ??= () => {}
  await act(async () => root.render(<SettingsPage active showMenuButton={false} onOpenDrawer={() => {}} />))
  const names = () => [...host.querySelectorAll('.set-nav button')].map((b) => b.textContent)
  expect(names()).toEqual([...host.querySelectorAll('.set-sec:not([hidden])')].flatMap((s) => s.querySelector('h2')?.textContent ?? []))
  const target = [...host.querySelectorAll<HTMLButtonElement>('.set-nav button')].find((b) => b.textContent === 'Appearance')!
  await act(async () => target.click())
  expect(document.activeElement!.textContent).toBe('Appearance')
})

describe('status rows', () => {
  const well = {
    engine: { id: 'drawthings', ready: true, models_missing: [] },
    betrieb: { power: { source: 'netzteil', percent: 80, has_battery: true, charging: false }, disk: { free: 1e11 }, memory: { pressure: 'normal' }, broken_chats: [], broken_files: [], worker: { state: 'aus', restarts: 0 }, awake: { available: true, active: [] } },
    security: { network: { state: 'sauber' }, integrity: { engine: { state: 'ok' }, models: { state: 'ok' } } },
  }
  const rows = async (over: object) => {
    studio.value = { connection: 'online', status: { ...well, ...over } }
    await act(async () => root.render(<StatusRows />))
    return [...host.querySelectorAll<HTMLElement>('.engine')].map((e) => e.hasAttribute('data-quiet'))
  }

  it('one line while all is well, and what needs attention shows itself', async () => {
    expect(await rows({})).toEqual([true, true, true])
    expect(host.querySelector('.status-rows__head')!.textContent).toBe('All ready, local only')
    expect(await rows({ engine: { ...well.engine, ready: false } })).toEqual([false, true, true])
    expect(host.querySelector('.status-rows__head')!.textContent).toBe('Status')
    expect(await rows({ betrieb: { ...well.betrieb, memory: { pressure: 'kritisch' } } })).toEqual([true, false, true])
    expect(await rows({ enterprise: true, protection: { mode: 'offline', switchable: true, downloads: [] } })).toEqual([true, true, false])
  })
})
