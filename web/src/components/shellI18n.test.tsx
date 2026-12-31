// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { ShortcutsDialog } from './Controls'
import { RowState } from './Settings'
import { setLang } from '../i18n'
import { STYLES } from '../lib/promptTools'

/* The app shell in both languages: what is seen and what the screen reader gets. */

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLDivElement
let root: Root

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
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  setLang('en', { persist: false })
})

const text = () => host.textContent ?? ''

describe('keyboard shortcuts dialog', () => {
  it('is English by default and follows a switch to German', () => {
    act(() => root.render(<ShortcutsDialog onClose={() => {}} />))
    expect(host.querySelector('h2')?.textContent).toBe('Keyboard shortcuts')
    expect(text()).toContain('Everywhere')
    expect(text()).toContain('Search and commands: chats, images, B-0012, every function')
    expect(text()).toContain('Right-click')
    expect(host.querySelector('[aria-label="Close (Esc)"]')).not.toBeNull()

    act(() => setLang('de', { persist: false }))
    expect(host.querySelector('h2')?.textContent).toBe('Tastenkürzel')
    expect(text()).toContain('Überall')
    expect(text()).toContain('Rechtsklick')
    expect(text()).toContain('Kürzel ohne')
    expect(host.querySelector('[aria-label="Schließen (Esc)"]')).not.toBeNull()
  })

  it('section ids stay valid IDREFs in both languages', () => {
    for (const lang of ['en', 'de'] as const) {
      act(() => setLang(lang, { persist: false }))
      act(() => root.render(<ShortcutsDialog key={lang} onClose={() => {}} />))
      for (const sec of host.querySelectorAll('section[aria-labelledby]')) {
        const id = sec.getAttribute('aria-labelledby')!
        expect(id).not.toMatch(/\s/)
        expect(document.getElementById(id)?.textContent).toBeTruthy()
      }
    }
  })
})

describe('settings row state', () => {
  it('announces "Saved" in the UI language', () => {
    act(() => root.render(<RowState saved />))
    expect(host.querySelector('[role="status"]')?.textContent).toBe('Saved')
    act(() => setLang('de', { persist: false }))
    expect(host.querySelector('[role="status"]')?.textContent).toBe('Gespeichert')
  })
})

describe('style building blocks', () => {
  it('label in the UI language, fragment always English', () => {
    const bw = STYLES.find((s) => s.key === 'schwarzweiss')!
    expect(bw.label).toBe('Black and white')
    setLang('de', { persist: false })
    expect(bw.label).toBe('Schwarzweiß')
    expect(bw.fragment).toBe('black and white photograph, rich tonal range')
  })
})
