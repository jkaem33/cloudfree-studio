// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { it, expect, vi } from 'vitest'
import { getLang } from '../i18n'
import { AutoRead, Speech } from './Speech'

it('only reads new completed local turns while it is on, and cancels on exit', () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const synth = Object.assign(new EventTarget(), {
    getVoices: () => [{ lang: getLang(), localService: false }],
    speak: vi.fn(), cancel: vi.fn(),
  })
  vi.stubGlobal('speechSynthesis', synth)
  vi.stubGlobal('SpeechSynthesisUtterance', class {
    text: string
    constructor(text: string) { this.text = text }
  })
  const container = document.createElement('div')
  const root = createRoot(container)
  const render = (pending: boolean, stopped = false, on = true) => act(() => {
    root.render(<AutoRead on={on} live={pending} message={{ role: 'assistant', key: 'id', content: 'Hello', pending, stopped }} />)
  })
  try {
    render(false)
    render(true)
    render(false)
    expect(synth.speak).not.toHaveBeenCalled() // no voice of this computer
    synth.getVoices = () => [{ lang: getLang(), localService: true }]
    act(() => { synth.dispatchEvent(new Event('voiceschanged')) })
    render(true, false, false)
    render(false, false, false)
    render(true)
    render(false, true)
    expect(synth.speak).not.toHaveBeenCalled()
    render(true)
    render(false)
    render(false)
    expect(synth.speak).toHaveBeenCalledTimes(1)
    expect(synth.speak.mock.calls[0][0].voice.localService).toBe(true)
    synth.cancel.mockClear()
  } finally {
    act(() => root.unmount())
    vi.unstubAllGlobals()
  }
  expect(synth.cancel).toHaveBeenCalledOnce()
})

it('ends its own reading when the answer goes away, and leaves that of another one alone', () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const synth = Object.assign(new EventTarget(), {
    getVoices: () => [{ lang: getLang(), localService: true }], speak: vi.fn(), cancel: vi.fn(),
  })
  vi.stubGlobal('speechSynthesis', synth)
  vi.stubGlobal('SpeechSynthesisUtterance', class { onend?: () => void })
  const container = document.createElement('div')
  const root = createRoot(container)
  const show = (...texts: string[]) => act(() => root.render(<>{texts.map(text => <Speech key={text} text={text} />)}</>))
  try {
    show('one', 'two')
    act(() => container.querySelector('button')!.click())
    synth.cancel.mockClear()
    show('one')
    expect(synth.cancel).not.toHaveBeenCalled()
    show()
    expect(synth.cancel).toHaveBeenCalledOnce()
    show('one')
    act(() => container.querySelector('button')!.click())
    act(() => synth.speak.mock.calls.at(-1)![0].onend())
    synth.cancel.mockClear()
    show()
    expect(synth.cancel).not.toHaveBeenCalled()
  } finally {
    act(() => root.unmount())
    vi.unstubAllGlobals()
  }
})

it('stops reading when the window around it closes, although the text stays', () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const synth = Object.assign(new EventTarget(), {
    getVoices: () => [{ lang: getLang(), localService: true }], speak: vi.fn(), cancel: vi.fn(),
  })
  vi.stubGlobal('speechSynthesis', synth)
  vi.stubGlobal('SpeechSynthesisUtterance', class { onend?: () => void })
  const dialog = document.createElement('dialog')
  const root = createRoot(dialog)
  try {
    act(() => root.render(<Speech text="one" />))
    const button = dialog.querySelector('button')!
    const idle = button.getAttribute('aria-label')
    act(() => button.click())
    synth.cancel.mockClear()
    act(() => { dialog.dispatchEvent(new Event('close')) })
    expect(synth.cancel).toHaveBeenCalledOnce()
    expect(button.getAttribute('aria-label')).toBe(idle)
    act(() => { dialog.dispatchEvent(new Event('close')) })
    expect(synth.cancel).toHaveBeenCalledOnce()
  } finally {
    act(() => root.unmount())
    vi.unstubAllGlobals()
  }
})

it('reads the same cleaned text by itself and with the button', () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const synth = Object.assign(new EventTarget(), {
    getVoices: () => [{ lang: getLang(), localService: true }], speak: vi.fn(), cancel: vi.fn(),
  })
  vi.stubGlobal('speechSynthesis', synth)
  vi.stubGlobal('SpeechSynthesisUtterance', class {
    text: string
    constructor(text: string) { this.text = text }
  })
  const content = 'It is **840 euros** [W1] ([W2]).\n```choice\n{"question": "Pay now?", "options": ["Yes", "No"]}\n```'
  const container = document.createElement('div')
  const root = createRoot(container)
  const render = (pending: boolean) => act(() => root.render(<>
    <AutoRead on live={pending} message={{ role: 'assistant', key: 'id', content, pending }} />
    <Speech text={content} />
  </>))
  try {
    render(true)
    render(false)
    act(() => container.querySelector('button')!.click())
    const aloud = 'It is 840 euros.\nPay now?\n\nYes\n\nNo'
    expect(synth.speak.mock.calls.map(([speech]) => speech.text)).toEqual([aloud, aloud])
  } finally {
    act(() => root.unmount())
    vi.unstubAllGlobals()
  }
})
