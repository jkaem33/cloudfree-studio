// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { clearView } from './underlap'
import { applyTheme, glassOff, setGlassOff } from './theme'

afterEach(() => {
  localStorage.clear()
  vi.restoreAllMocks()
  applyTheme()
})

it('leaves out what the header and the composer cover', () => {
  const el = document.createElement('div')
  el.style.padding = '56px 0 200px'
  document.body.append(el)
  vi.spyOn(el, 'getBoundingClientRect').mockReturnValue({ top: 10, bottom: 810 } as DOMRect)
  expect(clearView(el)).toEqual({ top: 66, bottom: 610, height: 544 })
})

describe('glass', () => {
  const agent = (text: string) => vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue(text)

  it('is on until the person turns it off, and stays off', () => {
    agent('Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 (KHTML, like Gecko)')
    applyTheme()
    expect(document.documentElement.dataset.glass).toBeUndefined()
    setGlassOff(true)
    expect(document.documentElement.dataset.glass).toBe('off')
    expect(glassOff()).toBe(true)
    setGlassOff(false)
    expect(document.documentElement.dataset.glass).toBeUndefined()
  })

  it('starts off in the Linux app only, where the person can turn it on', () => {
    agent('Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15')
    expect(glassOff()).toBe(true)
    setGlassOff(false)
    expect(glassOff()).toBe(false)
    localStorage.clear()
    agent('Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36')
    expect(glassOff()).toBe(false)
  })
})
