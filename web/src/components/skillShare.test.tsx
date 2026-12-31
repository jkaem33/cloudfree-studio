// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { SkillFile } from '../api/share'
import type { Skill } from '../api/types'
import { SkillFromChat } from './SkillFromChat'
import { SkillsPanel } from './Skills'
import { ToastProvider } from './ui'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLElement
let root: Root
let list: Skill[]
let calls: [string, unknown][]
let file: SkillFile | string
let stream: string[]
const dirty = vi.fn()

const skill = (id: string, name: string): Skill => ({ id, name, when: 'When it fits.', text: 'Do it.', enabled: true }) as Skill
const settle = () => act(async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 5)) })
const button = (name: string, inside: ParentNode = host) => [...inside.querySelectorAll<HTMLButtonElement>('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent) === name)
const click = async (name: string, inside?: ParentNode) => {
  const b = button(name, inside)
  if (!b) throw Error(`no button ${name}`)
  act(() => b.click())
  await settle()
}
const type = (el: HTMLTextAreaElement | HTMLInputElement, value: string) => act(() => {
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value')!.set!.call(el, value)
  el.dispatchEvent(new Event('input', { bubbles: true }))
})
const pick = async () => {
  const input = host.querySelector<HTMLInputElement>('.si input[type=file]')!
  Object.defineProperty(input, 'files', { configurable: true, value: [new File(['x'], 'team.zip')] })
  act(() => { input.dispatchEvent(new Event('change', { bubbles: true })) })
  await settle()
}
const saved = () => calls.filter(([c]) => /^(POST|PATCH|PUT) \/api\/skills(\/[^/]+)?$/.test(c) && !c.includes('import'))
const found = () => [...host.querySelectorAll('[data-found]')]

const day = (ago: number) => new Date(Date.now() - ago * 86_400_000).toISOString()

beforeEach(() => {
  dirty.mockClear()
  calls = []
  list = [skill('a', 'Report'), skill('b', 'Letter')]
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  vi.stubGlobal('fetch', async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET'
    const body = typeof init.body === 'string' ? JSON.parse(init.body) : undefined
    calls.push([`${method} ${path}`, body])
    if (path.startsWith('/api/skills/import')) return typeof file === 'string' ? Response.json({ detail: file }, { status: 422 }) : Response.json(file)
    if (path === '/api/skills/usage') return Response.json({ tokens: 40, skills: {
      a: { model: 2, hand: 1, last: day(2), since: day(90) },
      b: { model: 0, hand: 0, last: null, since: day(90) },
    } })
    if (path === '/api/skills/usage/reset') return Response.json({ tokens: 40, skills: {} })
    if (path.endsWith('/skill-draft')) return new Response(stream.join(''), { headers: { 'Content-Type': 'text/event-stream' } })
    if (path === '/api/skills' && method === 'POST') {
      const made = { id: `n${list.length}`, ...body }
      list = [...list, made]
      return Response.json(made)
    }
    if (path === '/api/skills') return Response.json({ skills: list })
    return Response.json({ ...list.find((s) => path.endsWith(s.id)), ...body })
  })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})
const panel = async () => {
  act(() => root.render(<ToastProvider><SkillsPanel onDirty={dirty} /></ToastProvider>))
  await settle()
}

it('shows how often a skill was used, sorts by it, and counts from zero after a question', async () => {
  await panel()
  const rows = () => [...host.querySelectorAll('[data-sid]')]
  expect(rows()[0].textContent).toContain('Used 3 times, last on')
  expect(rows()[1].textContent).toContain('Never used')
  const order = host.querySelector('select')!
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')!.set!.call(order, 'least')
    order.dispatchEvent(new Event('change', { bubbles: true }))
  })
  expect(rows().map((r) => r.getAttribute('data-sid'))).toEqual(['b', 'a'])
  expect(host.textContent).toContain('That list is short.')
  await click('Count from zero')
  expect(calls.some(([c]) => c.endsWith('/reset'))).toBe(false)
  await click('Count from zero', host.querySelector('dialog[open]')!)
  expect(calls.some(([c]) => c === 'POST /api/skills/usage/reset')).toBe(true)
})

it('"Use now" hands a skill on, one that is switched off too', async () => {
  list[1].enabled = false
  const use = vi.fn()
  act(() => root.render(<ToastProvider><SkillsPanel onDirty={dirty} onUse={use} /></ToastProvider>))
  await settle()
  act(() => host.querySelector<HTMLButtonElement>(`[data-sid="${list[1].id}"] button[aria-label*="${list[1].name}"].btn`)!.click())
  expect(use).toHaveBeenCalledWith(list[1])
})

it('shows skills of a file first and saves them with a click, both or in place of the own one', async () => {
  file = {
    skills: [
      { name: 'Report', when: 'New.', text: 'Other text.', problems: [], source: 'team.zip: report/SKILL.md' },
      { name: 'Letter', when: 'When it fits.', text: 'Do it.', problems: [], source: 'team.zip: letter/SKILL.md' },
      { name: 'Long', when: 'Often.', text: 'x'.repeat(9000), problems: ['text_long'], source: 'team.zip: long/SKILL.md' },
    ],
    left_out: ['run.py'], left_out_count: 1,
  }
  await panel()
  await pick()
  expect(saved()).toEqual([])
  expect(dirty).toHaveBeenLastCalledWith(true)
  const [report, letter, long] = found()
  expect(report.textContent).toContain('From team.zip: report/SKILL.md')
  expect(report.querySelector('pre')!.textContent).toBe('Other text.')
  expect(letter.textContent).toContain('You already have exactly this skill.')
  expect(long.textContent).toContain('The instruction is too long: 9,000 characters, at most 8,000 fit.')
  expect(host.textContent).toContain('1 other file in team.zip is not used: run.py.')

  await click('Save 1 skill')
  expect(saved().map(([, body]) => body)).toEqual([{ name: 'Report (2)', when: 'New.', text: 'Other text.', enabled: false, imported: true }])
  // what is too long stays until the person shortens it
  expect(found()).toHaveLength(1)
  await click('Edit “Long” before saving')
  const form = host.querySelector<HTMLFormElement>('.si form')!
  expect(form.querySelector('input[type=checkbox]')).toBeNull()
  type(form.querySelectorAll('textarea')[1], 'Short.')
  act(() => form.requestSubmit())
  await settle()
  const on = [...host.querySelectorAll('label')].find((l) => l.textContent?.startsWith('Switch them on right away.'))!
  act(() => on.click())
  await click('Save 1 skill')
  expect(saved().at(-1)![1]).toMatchObject({ name: 'Long', text: 'Short.', enabled: true, imported: true })
  expect(dirty).toHaveBeenLastCalledWith(false)
})

it('replaces an own skill only when asked to', async () => {
  file = { skills: [{ name: 'report', when: 'New.', text: 'Other text.', problems: [], source: 'SKILL.md' }], left_out: [], left_out_count: 0 }
  await panel()
  await pick()
  act(() => found()[0].querySelectorAll<HTMLInputElement>('input[type=radio]')[1].click())
  await click('Save 1 skill')
  expect(saved()).toHaveLength(1)
  expect(saved()[0][0]).toMatch(/\/api\/skills\/a$/)
  expect(saved()[0][1]).toEqual({ when: 'New.', text: 'Other text.', enabled: false, imported: true })
})

it('names the file it could not read', async () => {
  file = 'There is no SKILL.md in it.'
  await panel()
  await pick()
  expect(host.querySelector('.si [role=alert]')!.textContent).toContain('team.zip: There is no SKILL.md in it.')
  expect(found()).toHaveLength(0)
})

it('adds a template once', async () => {
  await panel()
  await click('Add “Proofread”')
  expect(saved()[0][1]).toMatchObject({ name: 'Proofread', enabled: true })
  await click('Added: Proofread')
  expect(saved()).toHaveLength(1)
})

const event = (name: string, data: unknown) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`
const fromChat = async (onClose = vi.fn(), onSaved = vi.fn()) => {
  act(() => root.render(<ToastProvider><SkillFromChat chatId="c1" onClose={onClose} onSaved={onSaved} /></ToastProvider>))
  await settle()
  return { onClose, onSaved }
}

it('fills the form from a chat and saves only with the click', async () => {
  stream = [event('token', 'name: Follow up'), event('done', { skill: { name: 'Follow up', when: 'After an offer.', text: 'Write briefly.', problems: [] }, foreign: true })]
  const { onClose, onSaved } = await fromChat()
  expect(calls.map(([c]) => c)).toEqual(['POST /api/chats/c1/skill-draft'])
  expect(host.querySelector<HTMLInputElement>('form input.input')!.value).toBe('Follow up')
  expect(host.querySelector('[role=note]')!.textContent).toContain('text from documents')

  // closing asks first: what was written is not saved yet
  await click('Close')
  expect(onClose).not.toHaveBeenCalled()
  await click('Keep editing')
  act(() => host.querySelector<HTMLFormElement>('form')!.requestSubmit())
  await settle()
  expect(saved()[0][1]).toEqual({ name: 'Follow up', when: 'After an offer.', text: 'Write briefly.', enabled: true })
  expect(onSaved).toHaveBeenCalled()
  expect(onClose).toHaveBeenCalled()
})

it('says that writing was stopped, and starts again when asked', async () => {
  stream = [event('done', { skill: null, foreign: false })]
  await fromChat()
  expect(host.querySelector('[role=alert]')!.textContent).toContain('Stopped.')
  stream = [event('error', { detail: 'The chat model is busy.' })]
  await click('Write it again')
  expect(host.querySelector('[role=alert]')!.textContent).toContain('The chat model is busy.')
})
