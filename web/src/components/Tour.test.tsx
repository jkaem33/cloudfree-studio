// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { setLang } from '../i18n'
import { place, tourSeen } from '../lib/tour'
import { Tour, TourOffer } from './Tour'

const { studio, chats } = vi.hoisted(() => ({
  studio: { status: null as unknown, jobs: [] as unknown[], connection: 'online', settings: null as unknown, patchSettings: vi.fn() }, chats: vi.fn(),
}))
vi.mock('../state/studio', async original => ({ ...await original<object>(), useStudio: () => studio }))
vi.mock('../api/client', async original => {
  const real = await original<{ api: object }>()
  return { ...real, api: { ...real.api, chats } }
})
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let page: HTMLElement
let root: Root
const ended = vi.fn()
const can = (chat = true, images = true, supported = true) => ({
  models: { needs_setup: !chat }, features: { chat: { available: chat }, images: { available: images, supported } },
})

/** Studio as far as the tour looks at it. `at` = left edge of a control, to push it out of the window. */
const SHELL = `
  <button class="pane-head__menu">Menu</button>
  <a class="mode-switch__opt" href="/bild">Image</a>
  <div class="log"></div>
  <textarea id="composer-input"></textarea>
  <div class="composer__docs"></div>
  <button aria-label="Add">+</button>
  <aside><button data-tour="workspace">Workspace</button><button class="brand__settings">Settings</button></aside>
  <dialog class="workspace"></dialog>`

beforeEach(() => {
  vi.useFakeTimers()
  localStorage.clear()
  setLang('en', { persist: false })
  ended.mockClear()
  chats.mockReset().mockResolvedValue([])
  studio.status = can()
  studio.jobs = []
  studio.settings = null
  studio.patchSettings.mockReset().mockResolvedValue({})
  vi.stubGlobal('matchMedia', (media: string) => ({ media, matches: false, addEventListener() {}, removeEventListener() {} }))
  vi.stubGlobal('CSS', { escape: (text: string) => text })
  const left = (el: Element) => Number(el.closest('[data-left]')?.getAttribute('data-left') ?? 100)
  Element.prototype.getBoundingClientRect = function () { return { left: left(this), right: left(this) + 50, top: 200, bottom: 240, width: 50, height: 40 } as DOMRect }
  Element.prototype.getClientRects = function () {
    return (this.closest('dialog:not([open])') ? [] : [this.getBoundingClientRect()]) as unknown as DOMRectList
  }
  Element.prototype.scrollIntoView = () => {}
  page = document.body.appendChild(document.createElement('div'))
  page.innerHTML = SHELL
  root = createRoot(document.body.appendChild(document.createElement('div')))
})
afterEach(() => {
  act(() => root.unmount())
  document.body.innerHTML = ''
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const card = () => document.querySelector<HTMLElement>('.tour-card')
const text = () => card()?.textContent ?? ''
const button = (name: string) => [...card()!.querySelectorAll('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent) === name)!
const click = (name: string) => act(() => button(name).click())
const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })
const start = () => act(() => root.render(<Tour onEnd={ended} />))
const key = (name: string) => act(() => { window.dispatchEvent(new KeyboardEvent('keydown', { key: name, cancelable: true })) })

it('shows a real control, and doing it leads on to the next step', async () => {
  await start()
  expect(text()).toContain('Step 1 of 6')
  expect(document.activeElement).toBe(card()!.querySelector('h2'))
  expect(document.querySelector('.tour-ring')).toBeTruthy()
  page.querySelector('.log')!.innerHTML = '<div class="msg--user">Hello</div>'
  await wait(300)
  expect(text()).toContain('Done!')
  await wait(1200)
  expect(text()).toContain('Step 2 of 6')
  page.querySelector('.composer__docs')!.innerHTML = '<span class="doc-chip">a.pdf</span>'
  await wait(300)
  expect(text()).toContain('Done!')
})

it('goes on, back and out, also with Esc, and starts at the first step again', async () => {
  await start()
  for (let n = 2; n <= 6; n++) {
    await click('Next')
    expect(text()).toContain(`Step ${n} of 6`)
  }
  await click('Back')
  expect(text()).toContain('Open the workspace')
  await click('Next')
  await click('Next')
  expect(text()).toContain('That was the tour')
  await click('Close')
  expect(ended).toHaveBeenCalledTimes(1)
  key('Escape')
  expect(ended).toHaveBeenCalledTimes(2)
})

it('waits behind an open dialog, and Esc belongs to the dialog then', async () => {
  await start()
  for (let n = 0; n < 4; n++) await click('Next')
  const dialog = page.querySelector('dialog')!
  dialog.setAttribute('open', '')
  await wait(300)
  expect(card()).toBeNull()
  key('Escape')
  expect(ended).not.toHaveBeenCalled()
  dialog.removeAttribute('open')
  await wait(1500)
  // the workspace was opened: that step is done
  expect(text()).toContain('Step 6 of 6')
})

it('names the menu when the side bar is closed on a narrow window', async () => {
  page.querySelector('aside')!.setAttribute('data-left', '-300')
  await start()
  for (let n = 0; n < 4; n++) await click('Next')
  expect(document.documentElement.dataset.tourStep).toBe('workspace')
  expect(text()).toContain('This is in the menu')
  page.querySelector('aside')!.setAttribute('data-left', '10')
  await wait(300)
  expect(text()).not.toContain('This is in the menu')
})

it('fits what is installed', async () => {
  studio.status = can(false, false, true)
  await start()
  expect(text()).toContain('needs a chat model first')
  expect(button('Models')).toBeTruthy()
  await click('Next')
  await click('Next')
  expect(text()).toContain('No image model is installed yet')
  studio.status = can(true, false, false)
  await start()
  expect(text()).toContain('not on this computer')
  expect(button('Models')).toBeUndefined()
})

it('is offered once, only in an empty Studio with a chat model', async () => {
  const offer = async () => {
    await act(async () => root.render(<TourOffer key={Math.random()} />))
    await wait(1500)
    return text()
  }
  studio.status = can(false)
  expect(await offer()).toBe('')
  expect(tourSeen()).toBe(false)
  studio.status = can()
  expect(await offer()).toContain('New here?')
  await click('No, thanks')
  expect(card()).toBeNull()
  expect(await offer()).toBe('')
  localStorage.clear()
  chats.mockResolvedValue([{ id: 'a' }])
  expect(await offer()).toBe('')
  expect(tourSeen()).toBe(true)
})

it('says which language a new Studio took, with the way back in one click', async () => {
  studio.settings = { language: 'de', language_auto: true }
  setLang('de', { persist: false })
  await act(async () => root.render(<TourOffer key="lang" />))
  await wait(1500)
  expect(text()).toContain('Studio ist auf Deutsch')
  await click('Switch to English')
  expect(studio.patchSettings).toHaveBeenCalledWith({ language: 'en' })
  expect(text()).toContain('New here?')
  // whoever goes on without changing it has seen it
  await click('No, thanks')
  expect(studio.patchSettings).toHaveBeenLastCalledWith({ language: 'en' })
})

it('does not count the questions of a chat that only comes back on screen', async () => {
  page.querySelector('#composer-input')!.setAttribute('style', 'visibility: hidden') // the settings lie over it
  await start()
  await wait(600)
  page.querySelector('.log')!.innerHTML = '<div class="msg--user">Earlier</div>'
  page.querySelector('#composer-input')!.removeAttribute('style')
  await wait(600)
  expect(text()).toContain('Step 1 of 6')
  expect(text()).not.toContain('Done')
  page.querySelector('.log')!.innerHTML += '<div class="msg--user">Now</div>'
  await wait(300)
  expect(text()).toContain('Done')
})

it('puts the card beside the control and always into the window', () => {
  const card = { width: 340, height: 200 }
  const wide = { width: 1440, height: 900 }
  expect(place({ left: 700, top: 800, width: 100, height: 40 }, card, wide)).toEqual({ left: 580, top: 586 })
  expect(place({ left: 10, top: 10, width: 40, height: 40 }, card, wide)).toEqual({ left: 12, top: 64 })
  for (const view of [{ width: 375, height: 667 }, { width: 667, height: 320 }, wide])
    for (const left of [0, view.width - 60]) for (const top of [0, view.height / 2, view.height - 40]) {
      const at = place({ left, top, width: 60, height: 40 }, card, view)
      expect(at.left).toBeGreaterThanOrEqual(12)
      expect(at.top).toBeGreaterThanOrEqual(12)
      expect(at.left + card.width).toBeLessThanOrEqual(view.width - 12)
      expect(at.top + card.height).toBeLessThanOrEqual(view.height - 12)
    }
})

it('takes the offer away as soon as the person starts to write', async () => {
  studio.status = can()
  await act(async () => root.render(<TourOffer key="write" />))
  await wait(1500)
  expect(text()).toContain('New here?')
  const field = document.body.appendChild(document.createElement('textarea'))
  field.value = 'Hello'
  await act(async () => { field.dispatchEvent(new Event('input', { bubbles: true })) })
  expect(card()).toBeNull()
  expect(tourSeen()).toBe(true)
  field.remove()
})
