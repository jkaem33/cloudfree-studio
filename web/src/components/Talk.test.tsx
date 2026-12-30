// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { UiMessage } from '../state/chats'
import { TalkPanel } from './Talk'
import { SendAfterChip, TalkChip } from './VoiceChips'
import { voicePrefs } from '../lib/voicePrefs'

const studio = vi.hoisted(() => ({ status: {} as object, connection: 'online' }))
const ear = vi.hoisted(() => ({ heard: [] as (string | null)[], closed: 0, open: 0, played: [] as string[], waiting: [] as (() => void)[], hold: false }))
vi.mock('../state/studio', async original => ({ ...await original<object>(), useStudio: () => studio }))
vi.mock('../state/models', async original => ({ ...await original<object>(), useModelList: () => ({ list: { models: [] } }) }))
vi.mock('./Speech', () => ({ useLocalVoice: () => ({ name: 'Anna', lang: 'en-US', localService: true }) }))
vi.mock('../lib/dictation', async original => ({ ...await original<object>(), canDictate: () => true }))
vi.mock('../lib/talkEar', () => {
  const never = (signal: AbortSignal) => new Promise<never>((_, no) => signal.addEventListener('abort', () => no(signal.reason)))
  let words = ''
  return {
    openEar: async () => {
      ear.open++
      return {
        hear: async (signal: AbortSignal) => {
          if (!ear.heard.length) return never(signal)
          const next = ear.heard.shift()!
          words = next ?? ''
          return next === null ? null : new Blob([words])
        },
        interrupted: never,
        close: () => { ear.closed++ },
      }
    },
    writeDown: async () => words,
    prepareVoice: async (text: string) => (signal: AbortSignal) => {
      ear.played.push(text)
      return ear.hold ? never(signal) : Promise.resolve()
    },
  }
})

beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  Object.assign(studio, { status: { diktat: { available: true } }, connection: 'online' })
  Object.assign(ear, { heard: [], closed: 0, open: 0, played: [], hold: false })
  localStorage.clear()
})
afterEach(() => { vi.unstubAllGlobals(); document.body.replaceChildren() })

const wait = (ms = 30) => act(async () => { await new Promise((ok) => setTimeout(ok, ms)) })
const answer = (content: string, pending = false): UiMessage => ({ key: 'a1', role: 'assistant', content, pending })

function show(props: Partial<React.ComponentProps<typeof TalkPanel>> = {}) {
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  const all = { busy: false, onSend: vi.fn(async () => true), onStopAnswer: vi.fn(), onClose: vi.fn(), ...props }
  const draw = (more: object = {}) => act(async () => root.render(<TalkPanel {...Object.assign(all, more)} />))
  const button = (name: string) => [...host.querySelectorAll('button')].find((b) => b.textContent?.includes(name))
  return { host, all, draw, button, state: () => host.querySelector('[role="status"]')!.textContent, end: () => act(() => root.unmount()) }
}

it('sends what was said as a message, reads the answer and listens again', async () => {
  ear.heard = ['What is the weather like?']
  const p = show()
  await p.draw()
  await wait()
  expect(p.all.onSend).toHaveBeenCalledWith('What is the weather like?')
  expect(p.state()).toContain('Thinking')
  expect(p.host.textContent).toContain('You said: What is the weather like?')
  await p.draw({ message: answer('It rains. Take', true) })
  await wait(120)
  expect(ear.played).toEqual(['It rains.'])
  expect(p.state()).toContain('Speaking')
  await p.draw({ message: answer('It rains. Take an umbrella.') })
  await wait(120)
  expect(ear.played).toEqual(['It rains.', 'Take an umbrella.'])
  expect(p.state()).toContain('Listening')
  p.end()
  expect(ear.closed).toBeGreaterThan(0)
})

it('reads a question with buttons aloud, and no source marks', async () => {
  ear.heard = ['Can I pay?']
  const p = show()
  await p.draw()
  await wait()
  const block = '```choice\n{"question": "Pay now?", "options": ["Yes", "No"]}\n```'
  await p.draw({ message: answer(`Yes, 840 euros [W1].\n${block}`, true) })
  await wait(120)
  expect(ear.played).toEqual(['Yes, 840 euros.'])
  await p.draw({ message: answer(`Yes, 840 euros [W1].\n${block}`) })
  await wait(120)
  expect(ear.played).toEqual(['Yes, 840 euros.', 'Pay now? Yes, No'])
  p.end()
})

it('interrupts with the space bar or the button, and Esc or the button end it', async () => {
  ear.heard = ['Tell me something']
  ear.hold = true
  const p = show({ busy: false })
  await p.draw()
  await wait()
  await p.draw({ message: answer('Once upon a time. There'), busy: true })
  await wait(120)
  expect(p.state()).toContain('Speaking')
  p.all.onStopAnswer = vi.fn(() => { void p.draw({ busy: false }) })
  await p.draw()
  // typing in a field is not an interruption
  const field = document.body.appendChild(document.createElement('input'))
  await act(async () => { field.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true })) })
  expect(p.state()).toContain('Speaking')
  await act(async () => { document.body.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true })) })
  await wait(120)
  expect(p.all.onStopAnswer).toHaveBeenCalledTimes(1)
  expect(p.state()).toContain('Listening')
  expect(p.all.onClose).not.toHaveBeenCalled()
  await act(async () => { document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })) })
  await act(async () => p.button('End conversation')!.click())
  expect(p.all.onClose).toHaveBeenCalledTimes(2)
  p.end()
})

it('says why it ended and can go on', async () => {
  ear.heard = [null]
  const p = show()
  await p.draw()
  await wait()
  expect(p.state()).toContain('Nobody spoke for half a minute')
  expect(ear.closed).toBeGreaterThan(0)
  await act(async () => p.button('Talk again')!.click())
  await wait()
  expect([ear.open, p.state()?.includes('Listening')]).toEqual([2, true])
  p.end()
})

it('ends with the reason when the message could not be sent', async () => {
  ear.heard = ['Hello you there']
  const p = show({ onSend: vi.fn(async () => false) })
  await p.draw()
  await wait(120)
  expect(p.state()).toContain('could not be sent')
  p.end()
})

it('names what is missing and never asks for the microphone then', async () => {
  studio.status = { diktat: { available: false } }
  const p = show()
  await p.draw()
  await wait()
  expect(ear.open).toBe(0)
  expect(p.state()).toContain('it still needs a small model for speech')
  expect(p.button('Choose a model')).toBeTruthy()
  p.end()
})

it('starts with one click beside the microphone, and sending right away is a switch', async () => {
  const onTalk = vi.fn()
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  await act(async () => root.render(<><TalkChip onTalk={onTalk} /><SendAfterChip /></>))
  const [talk, send] = host.querySelectorAll('button')
  await act(async () => talk.click())
  expect([talk.getAttribute('aria-label'), onTalk.mock.calls.length]).toEqual(['Talk', 1])
  expect(send.getAttribute('aria-pressed')).toBe('false')
  await act(async () => send.click())
  expect([voicePrefs().send, send.getAttribute('aria-pressed')]).toEqual([true, 'true'])
  act(() => root.unmount())
})
