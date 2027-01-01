// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Status } from '../api/types'
import { LANGS, setLang, t, type Lang } from '../i18n'
import { DICTIONARIES } from '../i18n/dictionaries'
import { putOffers } from '../lib/offers'
import { rankCommands } from '../lib/palette'
import { PLACES } from '../lib/settingsPlaces'
import { filterSettings } from '../lib/settingsSearch'
import { ALL_TOOLS, type Tool } from '../lib/workspaceTools'
import { useChats } from '../state/chats'
import type { MenuEntry } from './ChatExtras'
import { ChatView } from './ChatView'
import { paletteCommands, type PaletteContext } from './paletteCommands'
import { SettingsPage } from './Settings'
import { Sidebar } from './Sidebar'
import { ToastProvider } from './ui'

/* "With Ctrl+K you find every function by its name": each page, tool and setting, by the words people use. */

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const studio = vi.hoisted(() => ({ value: {} as Record<string, unknown> }))
vi.mock('../state/studio', async (original) => ({ ...(await original<object>()), useStudio: () => studio.value }))

const no = { available: false, supported: true, reason: 'model_missing' }
const status = {
  llm: { state: 'ready', model: 'x' }, version: '4.0.0', leerlauf: { wissen: { available: true, folders: 2, files: 3, chunks: 9 }, beschreiben: { available: false } },
  features: { platform: { os: 'linux', apple_silicon: false }, chat: { available: true, supported: true }, images: { available: true, supported: true }, upscale: { ...no, factors: {} }, knowledge: no, dictation: no, helper: no, describe: no },
} as unknown as Status
const settings = {
  leerlauf_minuten: null, leerlauf_standard: 10, standardformat: 'quer', papierkorb_tage: null, nacht_ab: null, abkuehlen_minuten: null, bilder_im_chat: true, usage_overview: true,
  standard: { nacht_ab: 22, abkuehlen_minuten: 1 }, waerme: {}, auswahl: { standardformat: ['quer'], papierkorb_tage: [30], leerlauf_minuten: [5], nacht_ab: [22], abkuehlen_minuten: [1] },
}
const entries = (keys: string[]): MenuEntry[] => keys.map((key) => ({ key, label: null, onSelect: () => {} }))
const nothing = () => {}

/** A chat with two answers, as it is open in the app: its menus are the real ones. */
const chat = {
  id: 'c1', title: 'Contracts', updated_at: '2026-12-20T08:00:00Z', context: { tokens: 900, limit: 8000, warn_at: 6000 },
  messages: [['q1', 'First'], ['a1', 'One'], ['q2', 'Second'], ['a2', 'Two']].map(([id, content]) => ({ id, content, role: id[0] === 'q' ? 'user' : 'assistant' })),
}
const answers: Record<string, unknown> = {
  '/api/chats': [chat], '/api/chats/c1': chat, '/api/projekte': { projekte: [] },
  '/api/personas': { personas: [{ id: 'p1', name: 'Zahlenfuchs', text: '', profile: null, thinking: false }] }, '/api/manners': { manners: [{ id: 'm1', name: 'Hausstil', text: '' }] },
}
function OpenChat() {
  const chats = useChats(true, 'c1')
  const aside = { chats, mode: 'chat', drawer: false, showSwitch: false, settingsOpen: false, onMode: nothing, onClose: nothing, onNewChat: nothing, onSelectChat: nothing }
  return (
    <ToastProvider>
      <Sidebar {...(aside as unknown as React.ComponentProps<typeof Sidebar>)} />
      <ChatView chats={chats} active onOpenDrawer={nothing} drawerOpen={false} showMenuButton={false} onUsePrompt={nothing} onNewChat={nothing} composerFocus={0} incoming={null} />
    </ToastProvider>
  )
}
const settle = () => act(async () => { for (let i = 0; i < 12; i++) await new Promise((done) => setTimeout(done, 5)) })
const commands = (over: Partial<PaletteContext> = {}) => paletteCommands({
  status, settings, phone: false, mode: 'chat', chats: { chats: [], activeId: null }, toast: nothing, unloadLlm: nothing, setQueuePaused: nothing,
  onClose: nothing, onNewChat: nothing, onNewImage: nothing, onMode: nothing, onSelectChat: nothing, onOpenImage: nothing, onFilter: nothing, onShortcuts: nothing,
  onInsertPrompt: nothing, onSettings: nothing, onStoryboard: nothing, onNightShift: nothing, onSidebar: nothing, ...over,
} as unknown as PaletteContext)
/** The ids the palette shows for these words, best first. */
const find = (q: string) => rankCommands(commands(), q, (c) => c.name ?? String(c.label), (c) => c.words ?? '', (c) => String(c.label)).slice(0, 8).map((c) => c.id)

let host: HTMLElement
let root: Root
let gone: (() => void)[]
/** Beside the settings page, which the same tests draw. */
async function openChat() {
  const place = document.body.appendChild(document.createElement('div'))
  const chatRoot = createRoot(place)
  gone.push(() => { act(() => chatRoot.unmount()); place.remove() })
  act(() => chatRoot.render(<OpenChat />))
  await settle()
  return place
}
beforeEach(async () => {
  localStorage.clear()
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  vi.stubGlobal('CSS', { escape: (text: string) => text })
  vi.stubGlobal('fetch', async (input: string) => { const answer = answers[String(input).split('?')[0]]; return Response.json(answer ?? {}, { status: answer ? 200 : 404 }) })
  Element.prototype.scrollTo = nothing
  studio.value = {
    connection: 'online', status, settings, reloadSettings: async () => settings, patchSettings: async () => {},
    jobs: [], images: [], view: { projekt: null }, setView: nothing, helper: { target: 'chat', running: false, phase: 'idle', note: null, error: null }, chatHelper: null,
  }
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  gone = [putOffers('image', () => entries(['photo', 'edit']))]
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  gone.forEach((off) => off())
  setLang('en', { persist: false })
  vi.unstubAllGlobals()
})

/** What people type, and what has to be among the first; `!` in front: it has to be the first. */
const WORDS: Record<Lang, Record<string, string>> = {
  de: {
    storyboard: '!storyboard', nachtschicht: '!nachtschicht', Sicherung: '!einstellung-backup', backup: '!einstellung-backup', passwort: 'einstellung-security', drucken: '!drucken', pdf: 'drucken',
    exportieren: 'chat-docx', herunterladen: 'modelle', löschen: 'chats-geloescht', 'gelöschte chats': '!chats-geloescht', archiv: 'archiv', 'neues projekt': '!projekt-neu', projekt: 'projekt-neu',
    notizen: '!notizen', diktat: 'diktieren', diktieren: '!diktieren', übersetzen: '!werkzeug-steps', handbuch: '!handbuch', hilfe: 'handbuch', update: '!einstellung-updates', aktualisieren: '!einstellung-updates',
    version: '!einstellung-updates', offline: '!einstellung-security', datenschutz: '!einstellung-security', temporär: '!temporaer', chatmodell: 'modelle', 'modell wechseln': '!modelle', tastenkürzel: 'kuerzel',
    wissen: 'einstellung-knowledge', antwortstil: 'einstellung-answers', Antwortstil: '!menu-chat-style/manner-standard', 'lokale api': '!einstellung-api', verbindungen: '!einstellung-connections', sprache: 'einstellung-language', mitteilungen: '!einstellung-notifications',
    dunkel: '!darstellung-dark', 'dunkler modus': '!darstellung-dark', nacht: 'darstellung-dark', hell: '!darstellung-light', papierkorb: '!v-trash', favoriten: '!v-fav', vergrößern: '!werkzeug-convert', hochskalieren: '!werkzeug-convert',
    'hintergrund entfernen': '!werkzeug-layers', freistellen: '!werkzeug-layers', musik: 'werkzeug-compose', vorlesen: 'werkzeug-speak', transkribieren: '!werkzeug-transcribe', 'film schneiden': '!werkzeug-film', schnitt: 'werkzeug-film',
    rollen: '!rollen', skills: '!skills', gedächtnis: 'notizen', figuren: '!figuren', zusammenfassen: 'chat-kuerzen', speicherplatz: 'betrieb', akku: 'betrieb', diagnose: 'mehr-check', rundgang: '!mehr-tour', statistik: '!mehr-usage',
    lizenz: 'modelle', umziehen: 'einstellung-backup', chatgpt: 'chats-uebernehmen', kopieren: '!chat-kopieren', word: '!chat-docx', 'chat archivieren': '!chat-archivieren', sicherungen: 'einstellung-backup', 'modelle herunterladen': '!modelle',
    'chat anheften': '!chat-anheften', 'chat umbenennen': '!chat-umbenennen', umbenennen: '!chat-umbenennen', 'im chat suchen': '!im-chat-suchen', 'in ein projekt': '!chat-projekt', 'chat löschen': '!chat-loeschen',
    nachdenken: '!denken-voll', 'nachdenken aus': '!denken-aus', kreativ: '!kreativ', präzise: '!genau', 'genau oder kreativ': 'genau', rolle: '!rollen', 'wie voll ist dieser chat?': '!chat-voll', 'neu antworten': '!neu-antworten', 'lesezeichen setzen': '!menu-answer-bookmark',
  },
  en: {
    storyboard: '!storyboard', 'night shift': '!nachtschicht', backup: '!einstellung-backup', password: 'einstellung-security', print: '!drucken', pdf: 'drucken', export: 'chat-docx', download: 'modelle', delete: 'chats-geloescht',
    'deleted chats': '!chats-geloescht', archive: 'archiv', 'new project': '!projekt-neu', notes: '!notizen', dictation: 'diktieren', translate: '!werkzeug-steps', guide: '!handbuch', help: 'handbuch', update: '!einstellung-updates',
    version: '!einstellung-updates', offline: '!einstellung-security', privacy: '!einstellung-security', temporary: '!temporaer', 'switch model': '!modelle', 'chat model': 'modelle', shortcuts: '!kuerzel', knowledge: 'einstellung-knowledge',
    'answer style': '!menu-chat-style/manner-edit', 'short answer style': '!menu-chat-style/manner-short', 'local api': '!einstellung-api', connections: '!einstellung-connections', language: '!einstellung-language', notifications: '!einstellung-notifications', dark: '!darstellung-dark',
    'dark mode': '!darstellung-dark', light: '!darstellung-light', trash: 'v-trash', favorites: '!v-fav', upscale: '!werkzeug-convert', enlarge: '!werkzeug-convert', 'remove background': '!werkzeug-layers', music: 'werkzeug-compose',
    'read aloud': 'werkzeug-speak', transcribe: 'werkzeug-transcribe', 'cut film': '!werkzeug-film', personas: '!rollen', skills: '!skills', memory: 'notizen', characters: '!figuren', summarize: 'chat-kuerzen', battery: 'betrieb',
    'disk space': 'betrieb', tour: '!mehr-tour', statistics: '!mehr-usage', license: 'modelle', chatgpt: 'chats-uebernehmen', copy: '!chat-kopieren', word: '!chat-docx', manual: '!handbuch', settings: '!einstellungen', bookmarks: '!lesezeichen',
    'archive chat': '!chat-archivieren', 'pin chat': '!chat-anheften', 'rename chat': '!chat-umbenennen', rename: '!chat-umbenennen', 'search in chat': '!im-chat-suchen', 'move to project': '!chat-projekt', 'delete chat': '!chat-loeschen',
    think: '!denken-voll', creative: '!kreativ', precise: '!genau', 'precise or creative': 'genau', persona: '!rollen', 'how full is this chat?': '!chat-voll', 'answer again': '!neu-antworten', 'bookmark this answer': '!menu-answer-bookmark',
  },
}

describe.each(LANGS)('the command search (%s)', (lang) => {
  beforeEach(async () => {
    setLang(lang, { persist: false })
    await openChat()
  })

  it('finds what people type', () => {
    const wrong = Object.entries(WORDS[lang]).flatMap(([q, want]) => {
      const got = find(q)
      return want.startsWith('!') ? (got[0] === want.slice(1) ? [] : [[q, want, got]]) : got.includes(want) ? [] : [[q, want, got]]
    })
    expect(wrong).toEqual([])
  })

  it('finds every tool of the workspace by its name', () => {
    const elsewhere: Partial<Record<Tool, string>> = { clip: 'neues-video', learn: 'lernen', schedule: 'regelmaessig', folder: 'agent' }
    // "song" needs a model that Studio does not offer at present
    for (const tool of ALL_TOOLS.filter((tool) => tool !== 'song')) expect(commands().map((c) => c.id), tool).toContain(elsewhere[tool] ?? `werkzeug-${tool}`)
    for (const tool of ALL_TOOLS.filter((tool) => tool !== 'song' && !elsewhere[tool])) expect(find(t(`work.tool.${tool}.name`))[0], tool).toBe(`werkzeug-${tool}`)
  })

  it('finds every entry of the menus of an open chat by the name it has there', async () => {
    const page = document.querySelector<HTMLElement>('main.chat')!.parentElement!
    const lines = () => [...page.querySelectorAll<HTMLElement>('[role=menu]:not([data-closing]) [role^=menuitem]')]
    const nameOf = (line: HTMLElement) => (line.querySelector('.menu__label') ?? line).textContent!.trim()
    const names = new Set<string>()
    const last = [...page.querySelectorAll('.msg__foot')].at(-1)
    for (const button of page.querySelectorAll<HTMLElement>('main.chat [aria-haspopup=menu], .chat-item [aria-haspopup=menu]')) {
      // what is meant for an answer further up needs that answer
      if (button.closest('.msg__foot') && !last!.contains(button)) continue
      await act(async () => button.click())
      const first = lines()
      first.forEach((line) => names.add(nameOf(line)))
      for (const [i] of first.entries()) {
        if (first[i].getAttribute('aria-haspopup') !== 'menu') continue
        await act(async () => lines()[i].click())
        lines().forEach((line) => names.add(nameOf(line)))
        await act(async () => lines()[0].click())
      }
      await act(async () => button.click())
    }
    expect(names.size).toBeGreaterThan(40)
    /** Called something else there. */
    const other: Record<string, string> = lang === 'de'
      ? { 'Als Markdown laden': 'chat-md', 'Skills verwalten': 'skills', 'Rollen bearbeiten': 'rollen', 'Rollen, Notizen und Skills': 'rollen', 'Ansehen und ändern': 'rollen' }
      : { 'Download as Markdown': 'chat-md', 'Manage skills': 'skills', 'Edit personas': 'rollen', 'Personas, notes and skills': 'rollen', 'See and change': 'rollen', 'Move to project': 'chat-projekt', 'Copy whole chat': 'chat-kopieren', 'Print or save as PDF': 'drucken' }
    const missing = [...names].map((name) => name.replace(/ …$| \(\.\w+\)$/, '')).filter((name) => {
      const ids = find(name)
      return !commands().some((c) => ids.includes(c.id) && (c.id === other[name] || `${c.label} ${c.words}`.toLowerCase().includes(name.toLowerCase())))
    })
    expect(missing).toEqual([])
  })

  it('finds every section and every row of the settings by the name on the page', async () => {
    await act(async () => root.render(<SettingsPage active showMenuButton={false} onOpenDrawer={() => {}} />))
    const sections = [...host.querySelectorAll<HTMLElement>('.set-sec')]
    expect(sections.length).toBeGreaterThan(17)
    const all = commands()
    const missing: string[] = []
    for (const section of sections) {
      const title = section.querySelector('h2')!.textContent!.trim()
      const id = PLACES.find((p) => t(p.title) === title)?.id
      // the version stands in "updates", with a number
      const names = [title, ...(id === 'updates' ? [] : [...section.querySelectorAll('.set-row__label')].map((row) => row.textContent!))]
      for (const name of names) {
        if (!id || !rankCommands(all, name, (c) => c.name ?? String(c.label), (c) => c.words ?? '', (c) => String(c.label)).some((c) => c.id === `einstellung-${id}`)) missing.push(`${title}: ${name}`)
      }
    }
    // a new section or row needs its line in lib/settingsPlaces.ts
    expect(missing).toEqual([])
  })

  it('has other words for every command, and only for commands that exist', () => {
    const ids = [...commands(), ...commands({ mode: 'bild' })].map((c) => c.id).filter((id) => !id.startsWith('einstellung-') && !id.startsWith('menu-'))
    expect(Object.keys(DICTIONARIES[lang].find.words).sort()).toEqual([...new Set(ids)].sort())
  })
})

it('the search in the settings knows everyday words, down to the row', async () => {
  setLang('de', { persist: false })
  await act(async () => root.render(<SettingsPage active showMenuButton={false} onOpenDrawer={() => {}} />))
  const search = (text: string) => act(async () => {
    const field = host.querySelector<HTMLInputElement>('input[type=search]')!
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(field, text)
    field.dispatchEvent(new Event('input', { bubbles: true }))
  })
  const shown = () => [...host.querySelectorAll<HTMLElement>('.set-sec')].filter((s) => !s.hidden).map((s) => s.querySelector('h2')!.textContent!.trim())
  const rows = () => [...host.querySelectorAll<HTMLElement>('.set-row')].filter((r) => !r.hidden && !r.closest<HTMLElement>('.set-sec')!.hidden).map((r) => r.querySelector('.set-row__label')?.textContent)
  for (const [word, section] of Object.entries({
    Nachtmodus: 'Darstellung', Gedächtnis: 'So antwortet der Chat', Speicherplatz: 'Papierkorb', Tastenkombination: 'Tastatur', umziehen: 'Sicherung', Lizenz: 'Modelle', Diagnose: 'Hilfe und Übersicht',
    Datenschutz: 'Sicherheit & Datenschutz', offline: 'Sicherheit & Datenschutz', Passwort: 'Sicherheit & Datenschutz',
  })) {
    await search(word)
    expect(shown(), word).toContain(section)
  }
  await search('Mikrofon')
  expect(rows()).toContain('Nach dem Diktat gleich senden')
  expect(rows()).not.toContain('Nächste Frage vorschlagen')
  await search('Hilfe')
  expect(shown()[0]).toBe('Hilfe und Übersicht')
})

it('a function of the chat that needs an open chat says so', () => {
  gone.forEach((off) => off())
  gone = [putOffers('chat', () => [{ key: 'shorten', label: '', disabled: true, onSelect: () => {}, items: entries(['condense']) }])]
  const by = (id: string) => commands().find((c) => c.id === id)
  expect(by('drucken')!.disabled).toBe('Works once a chat with an answer is open')
  expect(by('chat-kuerzen')!.disabled).toBeTruthy()
  // not there at all on this computer: not offered either
  expect(by('antworten-vorlesen')).toBeUndefined()
})

it('runs the entry of the menu itself', () => {
  vi.stubGlobal('requestAnimationFrame', (run: () => void) => run())
  const print = vi.fn()
  gone.push(putOffers('chat', () => [{ key: 'export', label: '', onSelect: () => {}, items: [{ key: 'print', label: '', onSelect: print }] }]))
  const onMode = vi.fn()
  commands({ mode: 'bild', onMode }).find((c) => c.id === 'drucken')!.run!()
  expect(onMode).toHaveBeenCalledWith('chat')
  expect(print).toHaveBeenCalledOnce()
})

it('filters rows by the words for one row', () => {
  const body = document.createElement('div')
  body.innerHTML = '<section class="set-sec"><h2>A</h2><div class="set-row"><span class="set-row__label">One</span></div><div class="set-row"><span class="set-row__label">Two</span></div></section>'
  filterSettings(body, 'uno', { One: 'uno eins' })
  expect([...body.querySelectorAll<HTMLElement>('.set-row')].map((r) => r.hidden)).toEqual([false, true])
})
