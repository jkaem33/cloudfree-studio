// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { getLang, setLang } from '../i18n'
import { useFirstLanguage } from './FirstLanguage'

const { studio } = vi.hoisted(() => ({ studio: { settings: null as unknown, connection: 'online', patchSettings: vi.fn() } }))
vi.mock('../state/studio', () => ({ useStudio: () => studio }))
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let root: Root
const Page = () => { useFirstLanguage(); return null }
const open = (settings: object, browser = 'en-US') => {
  vi.spyOn(navigator, 'language', 'get').mockReturnValue(browser)
  studio.settings = settings
  act(() => root.render(<Page />))
}
beforeEach(() => {
  localStorage.clear()
  studio.patchSettings.mockReset().mockResolvedValue({})
  setLang('en', { persist: false })
  root = createRoot(document.createElement('div'))
})
afterEach(() => {
  act(() => root.unmount())
  setLang('en', { persist: false })
  localStorage.clear()
})

it('a new Studio follows a German browser and tells the server, but nobody has chosen yet', () => {
  open({ language: 'en', language_auto: true }, 'de-DE')
  expect(getLang()).toBe('de')
  expect(studio.patchSettings).toHaveBeenCalledWith({ language: 'de', language_auto: true })
  expect(localStorage.getItem('studio.lang')).toBeNull()
})

it('a new Studio on a German computer stays German in any browser', () => {
  open({ language: 'de', language_auto: true }, 'fr-FR')
  expect(getLang()).toBe('de')
  expect(studio.patchSettings).not.toHaveBeenCalled()
})

it('an installation from before keeps its language, whatever the browser speaks', () => {
  open({ language: 'en', language_auto: false }, 'de-DE')
  expect(getLang()).toBe('en')
  expect(studio.patchSettings).not.toHaveBeenCalled()
})

it('a choice made in this browser before counts for a new Studio at the same address', () => {
  setLang('en')
  localStorage.setItem('studio.lang', 'en')
  open({ language: 'de', language_auto: true }, 'de-DE')
  expect(getLang()).toBe('en')
  expect(studio.patchSettings).toHaveBeenCalledWith({ language: 'en', language_auto: false })
})
