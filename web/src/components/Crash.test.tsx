// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { setLang } from '../i18n'
import { Crash } from './Crash'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
afterEach(() => setLang('en'))

const Broken = (): never => {
  throw new TypeError('no such field')
}

it.each([
  ['en', 'This page stopped because of an error', 'Reload'],
  ['de', 'Diese Seite ist wegen eines Fehlers stehen geblieben', 'Neu laden'],
] as const)('an error while drawing shows what happened and a way on (%s)', async (lang, title, reload) => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined)
  setLang(lang)
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  await act(async () => root.render(<Crash><Broken /></Crash>))
  expect(host.querySelector('h1')!.textContent).toBe(title)
  expect(host.querySelector('button')!.textContent).toBe(reload)
  expect(host.querySelector('a')!.getAttribute('href')).toBe('/einstellungen')
  expect(host.querySelector('pre')!.textContent).toBe('TypeError: no such field')
  await act(async () => root.unmount())
  host.remove()
})

it.each([
  ['en', 'Song desk stopped because of an error', 'Start again'],
  ['de', 'Song desk ist wegen eines Fehlers stehen geblieben', 'Neu starten'],
] as const)('one broken tool leaves the others alone and can start again (%s)', async (lang, title, again) => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined)
  setLang(lang)
  let broken = true
  const Tool = () => (broken ? <Broken /> : <p>works</p>)
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  await act(async () => root.render(<><textarea defaultValue="my text" /><Crash tool="Song desk"><Tool /></Crash></>))
  expect(host.querySelector('[role=alert] h3')!.textContent).toBe(title)
  expect(host.querySelector('pre')!.textContent).toBe('TypeError: no such field')
  expect(host.querySelector('textarea')!.value).toBe('my text')
  broken = false
  const button = host.querySelector('button')!
  expect(button.textContent).toBe(again)
  await act(async () => button.click())
  expect(host.querySelector('[role=alert]')).toBeNull()
  expect(host.textContent).toContain('works')
  await act(async () => root.unmount())
  host.remove()
})
