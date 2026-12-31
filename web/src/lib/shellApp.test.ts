// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { setLang, t } from '../i18n'
import { micErrorText } from './dictation'
import { askNotifyPermission, notifyPermission, notifyProblem } from './notify'

const agent = vi.spyOn(navigator, 'userAgent', 'get')
const denied = () => micErrorText(new DOMException('no', 'NotAllowedError'))
afterEach(() => {
  delete window.__cloudfreeApp
  vi.unstubAllGlobals()
  setLang('en')
})

it('names the place where the microphone is allowed: the browser, macOS, Windows or Linux', () => {
  setLang('de')
  agent.mockReturnValue('Mozilla/5.0 (Windows NT 10.0) Chrome/140')
  expect(denied()).toContain('Website-Einstellungen des Browsers')
  window.__cloudfreeApp = 'desktop'
  expect(denied()).toContain('„Einstellungen › Datenschutz und Sicherheit › Mikrofon“')
  agent.mockReturnValue('Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/605.1.15')
  expect(denied()).toContain('in den Einstellungen deines Systems')
  delete window.__cloudfreeApp
  agent.mockReturnValue('Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 CloudfreeApp/1.0')
  expect(denied()).toContain('„Systemeinstellungen › Datenschutz & Sicherheit › Mikrofon“')
})

it('does not ask for notifications in the app that has none, and names the settings of the Mac in its app', async () => {
  const ask = vi.fn(async () => 'granted' as const)
  vi.stubGlobal('Notification', Object.assign(vi.fn(), { permission: 'default', requestPermission: ask }))
  agent.mockReturnValue('Mozilla/5.0 (Windows NT 10.0) Chrome/140')
  expect(notifyProblem()).toBeNull()
  expect(await askNotifyPermission()).toBe('granted')
  window.__cloudfreeApp = 'desktop'
  expect(notifyPermission()).toBe('unsupported')
  expect(await askNotifyPermission()).toBe('unsupported')
  expect(ask).toHaveBeenCalledTimes(1)
  expect(t(notifyProblem()!)).toBe('This app shows no notifications.')
  delete window.__cloudfreeApp
  expect(t(notifyProblem('denied')!)).toContain('The browser blocks')
  agent.mockReturnValue('Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 CloudfreeApp/1.0')
  expect(t(notifyProblem('denied')!)).toContain('System Settings › Notifications')
})
