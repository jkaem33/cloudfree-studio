// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { LEARN_KEY } from '../lib/learn'
import { LearnArea } from './LearnArea'
import { ToastProvider } from './ui'

vi.mock('../state/studio', async (original) => ({ ...await original<object>(), useStudio: () => ({ status: {}, jobs: [] }) }))

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLElement
let root: Root
let reply: { text: string; truncated?: boolean }
let steps: { instruction: string; text: string }[]
let errors: string[]
const toSound = vi.fn()

const settle = () => act(async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 5)) })
const button = (name: string) => [...host.querySelectorAll<HTMLButtonElement>('button')].filter((x) => (x.getAttribute('aria-label') ?? (x.querySelector('strong') ?? x).textContent) === name).at(-1)
const click = async (name: string) => {
  const b = button(name)
  if (!b) throw Error(`no button ${name}: ${[...host.querySelectorAll('button')].map((x) => x.getAttribute('aria-label') ?? x.textContent)}`)
  act(() => b.click())
  await settle()
}
const material = async (text: string) => {
  const area = host.querySelector('textarea')!
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(area, text)
    area.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await settle()
}
const option = (right: boolean) => [...host.querySelectorAll<HTMLButtonElement>('.learn__option')].find((b) => b.textContent!.includes('yes') === right)!
const choose = async (right: boolean) => { act(() => option(right).click()); await settle() }
const show = (blocked: string | null = null) => act(() => root.render(
  <ToastProvider>
    <LearnArea busy={false} blocked={blocked} read={(file) => file.text()} fail={(e) => errors.push(String(e))} progress={() => {}} toSound={toSound}
      perform={async (task) => { try { await task(new AbortController().signal) } catch (e) { errors.push((e as Error).message) } }} />
  </ToastProvider>,
))

beforeEach(async () => {
  steps = []
  errors = []
  toSound.mockClear()
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  vi.stubGlobal('fetch', async (_: string, init: RequestInit) => {
    steps.push(JSON.parse(String(init.body)))
    return Response.json({ truncated: false, ...reply })
  })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  show()
  await material('# The lease\nIt runs for three years.')
})
afterEach(async () => {
  await material('')
  act(() => root.unmount())
  host.remove()
  localStorage.clear()
  vi.unstubAllGlobals()
})

it('asks the questions, shows the reason and practices the wrong ones again', async () => {
  const q = (question: string) => ({ question, correct: 'yes', wrong: ['no', 'maybe'], why: 'It says so.' })
  reply = { text: JSON.stringify({ questions: [q('One?'), q('Two?')] }) }
  await click('Make a quiz')
  expect(steps[0].text).toContain('three years')
  expect(host.textContent).toContain('Question 1 of 2')
  await choose(false)
  expect(host.querySelector('[role=status]')!.textContent).toBe('Wrong. It says so.')
  expect(option(true).textContent).toContain('Right')
  await choose(true) // a second click changes nothing
  expect(host.querySelector('[role=status]')!.textContent).toBe('Wrong. It says so.')
  await click('Next question')
  await choose(true)
  await click('See the result')
  expect(host.textContent).toContain('1 of 2 right')
  await click('Practice 1 wrong one again')
  expect(host.textContent).toContain('One?')
  expect(host.textContent).toContain('Question 1 of 1')
  // saved under the first line of the text, and opened again after a reload
  expect(JSON.parse(localStorage.getItem(LEARN_KEY)!)[0].name).toBe('The lease · Quiz')
})

it('brings cards back until each was known', async () => {
  reply = { text: '{"cards": [{"front": "Term", "back": "three years"}, {"front": "Notice", "back": "one month"}]}' }
  await click('Make flash cards')
  expect(host.textContent).toContain('2 cards left')
  expect(host.textContent).not.toContain('one month')
  await click('Show the answer')
  await click('Not yet')
  await click('Show the answer')
  await click('I knew it')
  expect(host.textContent).toContain('1 card left')
  expect(host.querySelector('.learn__question')!.textContent).toBe('Term')
  await click('Show the answer')
  await click('I knew it')
  expect(host.textContent).toContain('You knew all 2 cards.')
})

it('hands a summary over to the speech tools, and brings a deleted one back', async () => {
  reply = { text: 'The lease runs for **three years** [1].' }
  await click('Summarize to listen')
  await click('Save as an audio file …')
  expect(toSound).toHaveBeenCalledWith('The lease runs for three years.')
  await click('Delete The lease · Summary')
  expect(host.querySelectorAll('.learn__sets li')).toHaveLength(0)
  expect(JSON.parse(localStorage.getItem(LEARN_KEY)!)).toEqual([])
  // the text it was made from is there again, for another try
  expect(host.querySelector('textarea')!.closest('[hidden]')).toBeNull()
  await click('Undo')
  expect(host.querySelectorAll('.learn__sets li')).toHaveLength(1)
  expect(JSON.parse(localStorage.getItem(LEARN_KEY)!)[0].summary).toBe('The lease runs for **three years** [1].')
})

it('keeps nothing when the answer cannot be used, and says why it cannot start', async () => {
  reply = { text: 'I am sorry.' }
  await click('Make a quiz')
  expect(errors).toEqual(['The chat model gave nothing usable. Try again, or take a shorter text.'])
  expect(localStorage.getItem(LEARN_KEY)).toBeNull()
  await material('x'.repeat(97_001))
  expect(button('Make a quiz')!.disabled).toBe(true)
  expect(host.textContent).toContain('97,001 characters')
  show('Not in this mode.')
  expect(host.textContent).toContain('Not in this mode.')
})

/* What was hard, and putting a wrong entry right */

const stored = () => JSON.parse(localStorage.getItem(LEARN_KEY)!)[0]
const reload = async () => { act(() => root.unmount()); root = createRoot(host); show(); await settle() }
const field = async (label: string, value: string) => {
  const area = [...host.querySelectorAll('.learn__edit label')].find((x) => x.textContent!.startsWith(label))!.querySelector('textarea')!
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(area, value)
    area.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await settle()
}
const quiz = (...questions: string[]) => ({ text: JSON.stringify({ questions: questions.map((question) => ({ question, correct: 'yes', wrong: ['no', 'maybe'], why: 'It says so.' })) }) })

it('remembers what was hard and offers only that the next time', async () => {
  reply = quiz('One?', 'Two?', 'Three?')
  await click('Make a quiz')
  for (const right of [true, false, true]) { await choose(right); await click(host.textContent!.includes('Question 3') ? 'See the result' : 'Next question') }
  expect(stored().last).toMatchObject({ right: 2, count: 3 })
  expect(stored().questions.map((q: { hard?: boolean }) => !!q.hard)).toEqual([false, true, false])
  await reload()
  expect(host.querySelector('.learn__set')!.textContent).toContain('last time 2 of 3 known · 1 still hard')
  await click('The lease · Quiz')
  expect(host.textContent).toContain('Last time you knew 2 of 3')
  await click('Practice only the hard one')
  expect([host.querySelector('.learn__question')!.textContent, host.querySelector('.learn__count')!.textContent]).toEqual(['Two?', 'Question 1 of 1'])
  await choose(true)
  await click('See the result')
  expect(stored().questions.some((q: { hard?: boolean }) => q.hard)).toBe(false)
  // a part of it says nothing about all of it
  expect(stored().last).toMatchObject({ right: 2, count: 3 })
  expect(button('Practice only the hard one')).toBeUndefined()
})

it('counts a card as known only at the first try', async () => {
  reply = { text: '{"cards": [{"front": "Term", "back": "three years"}, {"front": "Notice", "back": "one month"}]}' }
  await click('Make flash cards')
  for (const known of ['Not yet', 'I knew it', 'I knew it']) { await click('Show the answer'); await click(known) }
  expect(host.textContent).toContain('You knew all 2 cards. 1 of them at the first try.')
  expect(stored().last).toMatchObject({ right: 1, count: 2 })
  expect(stored().cards).toEqual([{ front: 'Term', back: 'three years', hard: true }, { front: 'Notice', back: 'one month' }])
})

it('changes a wrong question and takes one out of the set, with a way back', async () => {
  reply = quiz('One?', 'Two?')
  await click('Make a quiz')
  await choose(false)
  await click('Change this question')
  await field('Right answer', '')
  expect(button('Save the changes')!.disabled).toBe(true)
  await field('Right answer', 'yes, always')
  await field('Wrong answer 2', '')
  await click('Save the changes')
  // it is asked again, and the answer to the wrong version does not count
  expect(host.querySelector('.learn__count')!.textContent).toBe('Question 1 of 2')
  expect(stored().questions[0]).toMatchObject({ question: 'One?', why: 'It says so.' })
  expect([...stored().questions[0].options].sort()).toEqual(['no', 'yes, always'])
  expect(stored().questions[0].options[stored().questions[0].right]).toBe('yes, always')
  expect(stored().questions[0].hard).toBeUndefined()

  await click('Delete this question')
  expect(host.querySelector('.learn__question')!.textContent).toBe('Two?')
  expect(stored().questions).toHaveLength(1)
  await click('Undo')
  expect(host.querySelector('.learn__question')!.textContent).toBe('One?')
  expect(stored().questions.map((q: { question: string }) => q.question)).toEqual(['One?', 'Two?'])
  // without its last question the set is gone, and it can come back too
  await click('Delete this question')
  await click('Delete this question')
  expect(host.querySelectorAll('.learn__sets li')).toHaveLength(0)
  await click('Undo')
  expect(stored().questions.map((q: { question: string }) => q.question)).toEqual(['Two?'])
})

it('keeps two cards that ask the same apart', async () => {
  reply = { text: '{"cards": [{"front": "die Bank", "back": "bench"}, {"front": "das Geldhaus", "back": "bank"}]}' }
  await click('Make flash cards')
  await click('Show the answer')
  await click('I knew it')
  await click('Change this card')
  await field('Front', 'die Bank')
  await click('Save the changes')
  await click('Show the answer')
  await click('Not yet')
  const both = [{ front: 'die Bank', back: 'bench' }, { front: 'die Bank', back: 'bank', hard: true }]
  expect(stored().cards).toEqual(both)
  await click('Delete this card')
  expect(stored().cards).toEqual([both[0]])
  await click('Undo')
  expect(stored().cards).toEqual(both)
})

it('asks before what was typed into a question goes', async () => {
  reply = quiz('One?')
  await click('Make a quiz')
  await click('Change this question')
  const confirm = vi.fn(() => false)
  vi.stubGlobal('confirm', confirm)
  // nothing was changed yet: there is nothing to ask
  await click('Cancel')
  await click('Change this question')
  expect(confirm).not.toHaveBeenCalled()
  await field('Question', 'Two?')
  for (const way of ['Back to your material', 'The lease · Quiz', 'Cancel', 'Delete The lease · Quiz']) await click(way)
  expect(confirm).toHaveBeenCalledTimes(4)
  expect(host.querySelector<HTMLTextAreaElement>('.learn__edit textarea')!.value).toBe('Two?')
  confirm.mockReturnValue(true)
  await click('The lease · Quiz')
  expect(host.querySelector('.learn__edit')).toBeNull()
  expect(stored().questions[0].question).toBe('One?')
})
