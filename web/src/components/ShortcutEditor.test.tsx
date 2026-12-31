// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { setLang } from '../i18n'
import { SHORTCUTS_KEY, setPlainKeys, setShortcut, shortcut } from '../lib/shortcuts'
import { ShortcutsDialog } from './Controls'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLElement
let root: Root
const closed = vi.fn()

beforeEach(() => {
  localStorage.clear()
  closed.mockClear()
  setLang('en', { persist: false })
  vi.stubGlobal('matchMedia', (media: string) => ({ media, matches: false, addEventListener() {}, removeEventListener() {} }))
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

const show = (edit = true) => act(() => root.render(<ShortcutsDialog edit={edit} onClose={closed} />))
const row = (text: string) => [...host.querySelectorAll('.keys-edit__row')].find((r) => r.textContent!.startsWith(text))!
const button = (where: Element, name: RegExp) => [...where.querySelectorAll('button')].find((b) => name.test(b.getAttribute('aria-label') ?? b.textContent!))!
const click = (b: HTMLElement) => act(() => b.click())
const press = (key: string, init: KeyboardEventInit = {}) => {
  const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init })
  act(() => { document.body.dispatchEvent(event) })
  return event
}

it('records new keys; nothing else in Studio hears them', () => {
  const app = vi.fn()
  window.addEventListener('keydown', app)
  show()
  click(button(row('New chat'), /^Change the keys/))
  expect(row('New chat').textContent).toContain('Press the new keys')
  press('Shift', { shiftKey: true })
  expect(press('s', { ctrlKey: true, shiftKey: true, code: 'KeyS' }).defaultPrevented).toBe(true)
  expect(shortcut('app.newChat')).toBe('mod+shift+s')
  expect(app).not.toHaveBeenCalled()
  expect(row('New chat').textContent).toContain('Ctrl⇧S')
  window.removeEventListener('keydown', app)
  // the overview shows the changed keys
  click(button(host, /^Done$/))
  expect(host.querySelector('.keys-list')!.textContent).toContain('Ctrl⇧S')
})

it('names what already has the keys and takes them only after a click', () => {
  show()
  click(button(row('New chat'), /^Change the keys/))
  press('k', { ctrlKey: true, code: 'KeyK' })
  expect(row('New chat').textContent).toContain('Ctrl K already does this: Search and commands')
  expect(shortcut('app.newChat')).toBe('mod+shift+o')
  click(button(row('New chat'), /^Take it anyway$/))
  expect(shortcut('app.newChat')).toBe('mod+k')
  expect(shortcut('app.palette')).toBe('')
  expect(row('Search and commands').textContent).toContain('no keys')
  // back to the original keys: they are taken as well, so it asks again
  click(button(row('Search and commands'), /^Back to/))
  expect(row('Search and commands').textContent).toContain('already does this: New chat')
})

it('says why keys cannot be used and goes on recording', () => {
  show()
  click(button(row('New chat'), /^Change the keys/))
  press('w', { ctrlKey: true, code: 'KeyW' })
  expect(row('New chat').querySelector('[role=alert]')!.textContent).toContain('never reaches Studio')
  press('u', { ctrlKey: true, code: 'KeyU' })
  expect(shortcut('app.newChat')).toBe('mod+u')
  expect(row('New chat').textContent).toContain('no longer does what the browser does')
})

it('Esc cancels the recording and leaves the dialog open, afterwards it closes it', () => {
  show()
  const dialog = host.querySelector('dialog')!
  click(button(row('New chat'), /^Change the keys/))
  act(() => { dialog.dispatchEvent(new Event('cancel', { cancelable: true })) })
  expect(closed).not.toHaveBeenCalled()
  press('Escape')
  expect(row('New chat').textContent).not.toContain('Press the new keys')
  expect(localStorage.getItem(SHORTCUTS_KEY)).toBeNull()
  act(() => { dialog.dispatchEvent(new Event('cancel', { cancelable: true })) })
  expect(closed).toHaveBeenCalledOnce()
})

it('shows what is switched off, and resets everything', () => {
  setPlainKeys(false)
  setShortcut('app.chat', '')
  show(false)
  expect(host.textContent).toContain('switched off')
  click(button(host, /^Change shortcuts$/))
  expect(host.textContent).toContain('Shortcuts with a single character are switched off.')
  click(button(host, /^Reset all$/))
  expect(shortcut('app.chat')).toBe('mod+1')
  expect(shortcut('app.keys')).toBe('?')
  expect(button(host, /^Reset all$/).disabled).toBe(true)
})
