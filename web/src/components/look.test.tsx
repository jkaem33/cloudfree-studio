// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Status } from '../api/types'
import { setLang, t } from '../i18n'
import { PLACES } from '../lib/settingsPlaces'
import { applyTheme, setTheme } from '../lib/theme'
import app from '../styles/app.css?raw'
import controls from '../styles/controls.css?raw'
import script from '../../public/theme.js?raw'
import { ShortcutsDialog } from './Controls'
import { SecurityStatus } from './SecurityStatus'
import { StatusRows } from './StatusRows'
import { SettingsPage } from './Settings'
import { openSettingsAt } from '../state/more'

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
  history.replaceState(null, '', '/')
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

  it('prints a long answer over several pages, with its ticks and with every column of a table', () => {
    const paper = block(app, '@media print')
    expect(paper).not.toMatch(/\.msg,[^{]*{\s*break-inside/)
    expect(paper).toMatch(/checkbox'\] {[^}]*print-color-adjust: exact/)
    expect(paper).toMatch(/\.md-table\.is-wide {[^}]*overflow: visible/)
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

it('the settings list their groups, and a click opens the place that is meant', async () => {
  studio.value = { connection: 'online', status: { llm: {} }, settings: null, reloadSettings: async () => {}, patchSettings: async () => {} }
  Element.prototype.scrollIntoView ??= () => {}
  await act(async () => root.render(<SettingsPage active showMenuButton={false} onOpenDrawer={() => {}} />))
  const names = (kind = 'button') => [...host.querySelectorAll('.set-nav ' + kind)].map((b) => b.textContent)
  const nav = (text: string) => [...host.querySelectorAll<HTMLButtonElement>('.set-nav button')].find((b) => b.textContent === text)!
  expect(names('.set-nav__group')).toEqual(['General', 'Models and images', 'Your data', 'Help and updates', 'For advanced users'])
  // the group in view shows its sections
  expect(names('.set-nav__entry')).toContain('Appearance')
  await act(async () => nav('Help and updates').click())
  await act(async () => nav('About & updates').click())
  expect(document.activeElement!.textContent).toBe('About & updates')
  await act(async () => nav('General').click())
  expect(document.activeElement!.textContent).toBe('Language / Sprache')
  // the last group is folded until someone wants it
  const fold = host.querySelector<HTMLDetailsElement>('details.set-group')!
  expect(fold.open).toBe(false)
  await act(async () => nav('For advanced users').click())
  expect(fold.open).toBe(true)
})

it('the section that was asked for stands in the address, and only the person moves it on', async () => {
  const sized: (() => void)[] = []
  vi.stubGlobal('ResizeObserver', class { constructor(run: () => void) { sized.push(run) } observe() {} disconnect() {} })
  const grown = () => sized.forEach((run) => run())
  const settings = { leerlauf_minuten: null, auswahl: { standardformat: [], papierkorb_tage: [], leerlauf_minuten: [], nacht_ab: [], abkuehlen_minuten: [] }, standard: { nacht_ab: 22, abkuehlen_minuten: 1 }, waerme: {} }
  studio.value = { connection: 'online', status: { llm: {} }, settings: null, reloadSettings: async () => {}, patchSettings: async () => {} }
  Element.prototype.scrollIntoView ??= () => {}
  history.replaceState(null, '', '/einstellungen')
  const draw = () => act(async () => root.render(<SettingsPage active showMenuButton={false} onOpenDrawer={() => {}} />))
  await draw()
  const scroller = host.querySelector<HTMLElement>('.settings__scroll')!
  const scroll = (top: number) => act(async () => {
    Object.defineProperty(scroller, 'scrollTop', { value: top, configurable: true })
    scroller.dispatchEvent(new Event('scroll'))
  })
  const focused = () => document.activeElement!.textContent
  for (const place of PLACES.filter((p) => [...host.querySelectorAll('.set-sec__title')].some((h) => h.textContent!.trim() === t(p.title)))) {
    await act(async () => openSettingsAt(t(place.title)))
    await scroll(900)
    expect(location.hash).toBe(`#${place.id}`)
    expect(focused()).toBe(t(place.title))
  }
  // a part that comes later is shown as soon as it is there
  await act(async () => openSettingsAt(t('look.settings.answers')))
  expect(location.hash).toBe('#answers')
  studio.value = { ...studio.value, settings }
  await draw()
  act(() => grown())
  expect(focused()).toBe('How the chat answers')
  // once the person does something, the page stays where it is
  act(() => host.querySelector<HTMLElement>('input[type=search]')!.focus())
  await act(async () => window.dispatchEvent(new Event('pointerdown')))
  act(() => grown())
  expect(focused()).toBe('')
  expect(location.hash).toBe('#answers')
  await act(async () => scroller.dispatchEvent(new Event('wheel')))
  await scroll(900)
  expect(location.hash).toBe('#engine')
  await scroll(0)
  expect(location.hash).toBe('')
  // a link and a reload come to the same place
  act(() => root.unmount())
  history.replaceState(null, '', '/einstellungen#backup')
  root = createRoot(host)
  await draw()
  expect(focused()).toBe('Backup')
  expect(location.hash).toBe('#backup')
})

it('the search in the settings shows single rows and opens the folded group', async () => {
  studio.value = { connection: 'online', status: { llm: {} }, settings: null, reloadSettings: async () => {}, patchSettings: async () => {} }
  await act(async () => root.render(<SettingsPage active showMenuButton={false} onOpenDrawer={() => {}} />))
  const search = (text: string) => act(async () => {
    const field = host.querySelector<HTMLInputElement>('input[type=search]')!
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(field, text)
    field.dispatchEvent(new Event('input', { bubbles: true }))
  })
  const rows = () => [...host.querySelectorAll<HTMLElement>('.set-row')].filter((r) => !r.hidden && !r.closest<HTMLElement>('.set-sec')!.hidden).map((r) => r.querySelector('.set-row__label')?.textContent)
  await search('transparency')
  expect(rows()).toEqual(['Reduce transparency'])
  await search('programs allow')
  expect(host.querySelector<HTMLDetailsElement>('details.set-group')!.open).toBe(true)
  await search('')
  expect(rows().length).toBeGreaterThan(5)
})

describe('status rows', () => {
  const well = {
    engine: { id: 'drawthings', ready: true, models_missing: [] },
    betrieb: { power: { source: 'netzteil', percent: 80, has_battery: true, charging: false }, disk: { free: 1e11 }, memory: { pressure: 'normal' }, broken_chats: [], broken_files: [], worker: { state: 'aus', restarts: 0 }, awake: { available: true, active: [] } },
    security: { network: { state: 'sauber' }, integrity: { engine: { state: 'ok' }, models: { state: 'ok' } } },
  }
  const rows = async (over: object, mode: 'chat' | 'bild' = 'bild') => {
    studio.value = { connection: 'online', status: { ...well, ...over } }
    await act(async () => root.render(<StatusRows mode={mode} />))
    return [...host.querySelectorAll<HTMLElement>('.engine')].map((e) => e.hasAttribute('data-quiet'))
  }

  it('one line while all is well, and what needs attention shows itself', async () => {
    expect(await rows({})).toEqual([true, true, true])
    expect(host.querySelector('.status-rows__head')!.textContent).toBe('All ready, local only')
    expect(await rows({ engine: { ...well.engine, ready: false } })).toEqual([false, true, true])
    expect(host.querySelector('.status-rows__head')!.textContent).toBe('Status')
    // whoever only chats is not asked to set up pictures
    expect(await rows({ engine: { ...well.engine, ready: false } }, 'chat')).toEqual([true, true, true])
    expect(host.querySelector('.status-rows__head')!.textContent).toBe('Chat ready, local only')
    expect(await rows({ features: { chat: { supported: true, available: false, reason: 'model_missing' } } }, 'chat')).toEqual([true, true, true])
    expect(host.querySelector('.status-rows__head')!.textContent).toBe('No chat model yet')
    expect(await rows({ betrieb: { ...well.betrieb, memory: { pressure: 'kritisch' } } })).toEqual([true, false, true])
    expect(await rows({ enterprise: true, protection: { mode: 'offline', switchable: true, downloads: [] } })).toEqual([true, true, false])
  })
})
