import { describe, expect, it } from 'vitest'
import cases from '../../../server/tests/choice_blocks.json'
import { asksChoice, parseChoice, plainChoices, settleChoice } from './choice'

const QUESTION = '{"question": "Tea or coffee?", "options": ["Tea", "Coffee"]}'

describe('questions with buttons as text, the same cases as on the server', () => {
  for (const one of cases as { name: string; text: string; plain?: string; own?: boolean }[]) {
    it(one.name, () => {
      expect(plainChoices(one.text, !one.own)).toBe(one.plain ?? one.text)
      if (!one.own) expect(asksChoice(one.text)).toBe(one.plain !== undefined)
    })
  }

  it('hostile text takes no time', () => {
    const start = performance.now()
    for (const text of [`\`\`\`choice\n${' '.repeat(1_000_000)}x`, '```choice\n'.repeat(200_000), '{\n'.repeat(500_000), '`'.repeat(1_000_000) + ' x'])
      for (const whole of [`"options"\n${text}`, `${text}\n"options"`]) {
        expect(plainChoices(whole) === whole).toBe(true)
        settleChoice(whole, true)
      }
    expect(performance.now() - start).toBeLessThan(10_000)
  })
})

describe('an answer that is still being written', () => {
  const seen = (whole: string) => Array.from({ length: whole.length }, (_, n) => settleChoice(whole.slice(0, n + 1), true))
  /** What the person sees of the block: its JSON as code, waiting, or the buttons. */
  const look = (text: string) => {
    const code = text.split('```choice\n')[1]
    return code === undefined ? (/[{"]/.test(text) ? 'json' : 'nothing') : parseChoice(code.replace(/\n?`*$/, '')) ? 'buttons' : 'wait'
  }

  it.each([['a json block', `Well:\n\n\`\`\`json\n${QUESTION}\n\`\`\``], ['a block without a language', `Well:\n\n\`\`\`\n${QUESTION}\n\`\`\``], ['bare JSON', `Well:\n\n${QUESTION}`],
    ['JSON over several lines', `Well:\n\n${JSON.stringify(JSON.parse(QUESTION), null, 2)}`]])('never shows the JSON of a question: %s', (_, whole) => {
    const steps = seen(whole).map(look)
    expect(steps).not.toContain('json')
    expect(steps.filter((s, i) => s !== steps[i - 1])).toEqual(['nothing', 'wait', 'buttons'])
    expect(settleChoice(whole, true)).toBe(settleChoice(whole))
  })

  it('shows any other JSON and code as it comes', () => {
    for (const whole of ['```json\n{"name": "Tea", "price": 3}\n```', '{"questions": [1, 2]}', '```python\nprint({})\n```', 'A set: {1, 2}'])
      expect(settleChoice(whole.slice(0, 16), true), whole).toBe(whole.slice(0, 16))
    // complete, and more than a question
    const more = `\`\`\`json\n${QUESTION.replace(/\}$/, ', "answer": "Tea"}')}`
    expect(settleChoice(more, true)).toBe(more)
    // the text goes on: it was not the end
    const goesOn = `${QUESTION}\nThis is the JSON you wanted.`
    expect(settleChoice(goesOn, true)).toBe(goesOn)
  })
})
