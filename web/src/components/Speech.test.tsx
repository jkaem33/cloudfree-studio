// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, it, expect, vi } from 'vitest'
import { getLang } from '../i18n'
import { MODELS_PAGE_EVENT } from '../state/models'
import { AutoRead, Speech } from './Speech'
import { ToastProvider } from './ui'

const studio = vi.hoisted(() => ({ status: null as unknown }))
const sound = vi.hoisted(() => ({ made: [] as string[], played: [] as (() => void)[], fail: '' }))
vi.mock('../state/studio', async original => ({ ...await original<object>(), useStatus: () => studio.status }))
vi.mock('../lib/audioTools', async original => ({
  ...await original<object>(),
  speechBlob: async (text: string, voice: string, speed: number) => {
    if (sound.fail) throw Error(sound.fail)
    sound.made.push(`${voice} ${speed} ${text}`)
    return new Blob()
  },
  playBlob: (_: Blob, signal: AbortSignal) => new Promise<void>(ok => { sound.played.push(ok); signal.addEventListener('abort', () => ok()) }),
}))
afterEach(() => { studio.status = null; sound.made = []; sound.played = []; sound.fail = '' })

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

it('reads with an installed voice piece by piece, also by itself, and one text at a time', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.stubGlobal('speechSynthesis', undefined) // Linux often has none
  studio.status = { voices: [{ id: 'piper-thorsten', name: 'Thorsten · Deutsch' }, { id: 'piper-lessac', name: 'Lessac · English' }] }
  const container = document.createElement('div')
  const root = createRoot(container)
  const long = Array.from({ length: 12 }, (_, i) => `This is sentence number ${i} of a long answer.`).join(' ')
  const render = (pending: boolean) => act(async () => root.render(<ToastProvider>
    <AutoRead on live={pending} message={{ role: 'assistant', key: 'id', content: 'Read by itself.', pending }} />
    <Speech text={long} />
  </ToastProvider>))
  const button = () => container.querySelector('button')!
  try {
    await render(true)
    await render(false)
    expect(sound.made).toEqual(['piper-lessac 1 Read by itself.'])
    await act(async () => button().click())
    // the next piece is made while the first one plays
    expect(sound.made).toHaveLength(3)
    expect(sound.made[1].length).toBeLessThan(430)
    expect(button().getAttribute('aria-label')).toBe('Stop reading')
    await act(async () => sound.played[1]())
    await act(async () => sound.played[2]())
    expect(button().getAttribute('aria-label')).toBe('Read aloud locally')
    expect(sound.made.slice(1).map(s => s.slice(15)).join('').replace(/\s+/g, ' ')).toBe(long)
    sound.fail = 'Not enough memory.'
    await act(async () => button().click())
    expect(document.body.textContent + container.textContent!).toContain('Not enough memory.')
    expect(button().getAttribute('aria-label')).toBe('Read aloud locally')
  } finally {
    act(() => root.unmount())
    vi.unstubAllGlobals()
  }
})

it('stays without any voice and leads to the Models page, except where the policy allows none', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.stubGlobal('speechSynthesis', undefined)
  studio.status = { voices: [] }
  const container = document.body.appendChild(document.createElement('div'))
  const root = createRoot(container)
  const opened = vi.fn()
  window.addEventListener(MODELS_PAGE_EVENT, opened)
  try {
    await act(async () => root.render(<ToastProvider><Speech text="one" /></ToastProvider>))
    await act(async () => container.querySelector<HTMLButtonElement>('.msg__copy')!.click())
    expect(container.textContent).toContain('Reading aloud needs a voice.')
    await act(async () => [...container.querySelectorAll('button')].find(b => b.textContent === 'Get a voice')!.click())
    expect(opened).toHaveBeenCalledOnce()
    studio.status = { voices: [{ id: 'piper-lessac', name: 'Lessac · English' }], protection: { mode: 'enterprise', profile: 'own', tools: [] } }
    await act(async () => root.render(<ToastProvider><Speech key="blocked" text="one" /></ToastProvider>))
    expect(container.querySelector('.msg__copy')).toBeNull()
  } finally {
    window.removeEventListener(MODELS_PAGE_EVENT, opened)
    act(() => root.unmount())
    container.remove()
    vi.unstubAllGlobals()
  }
})
