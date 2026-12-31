import { describe, expect, it, vi } from 'vitest'
import { InterruptGate, SpeechGate, isEcho, nextSpeech, plainSpeech, readable, speechText, talk, type Answer, type TalkState, type TalkTools } from './talk'

const notes = { code: 'The code is in the chat.', table: 'The table is in the chat.' }
const QUESTION = '```choice\n{"question": "Tea or coffee?", "options": ["Tea", "Coffee"]}\n```'

describe('listening', () => {
  const run = (levels: [number, number][], gate = new SpeechGate()) => {
    let ms = 0, state = 'wait'
    for (const [level, count] of levels) for (let i = 0; i < count; i++) state = gate.hear(level, (ms += 50))
    return state
  }
  it('waits for a voice and notices when it has finished', () => {
    expect(run([[0.004, 20]])).toBe('wait')
    expect(run([[0.004, 20], [0.1, 20]])).toBe('speaking')
    expect(run([[0.004, 20], [0.1, 20], [0.004, 10]])).toBe('speaking')
    expect(run([[0.004, 20], [0.1, 20], [0.004, 25]])).toBe('done')
  })
  it('gives up after half a minute without a voice, and a bang is none', () => {
    expect(run([[0.004, 601]])).toBe('silence')
    expect(run([[0.004, 100], [0.3, 1], [0.004, 60], [0.3, 1], [0.004, 60], [0.3, 1], [0.004, 60]])).toBe('wait')
  })
  it('follows the noise of the room', () => {
    expect(run([[0.02, 400]])).toBe('wait')
    expect(run([[0.02, 400], [0.2, 20]])).toBe('speaking')
  })
  it('does not take the loudspeaker for a voice', () => {
    const quiet = new InterruptGate(), loud = new InterruptGate()
    const last = (gate: InterruptGate, voice: number) => {
      let state = ''
      for (let ms = 0; ms < 2000; ms += 50) state = gate.hear(ms < 1200 ? 0.05 : voice, ms)
      return state
    }
    expect(last(quiet, 0.06)).toBe('no')
    expect(last(loud, 0.2)).toBe('yes')
  })
})

describe('what is read aloud', () => {
  const all = (content: string, final = true) => {
    const said: string[] = []
    for (let from = 0, piece; (piece = nextSpeech(content, from, final, notes)); from = piece.to) if (piece.text) said.push(piece.text)
    return said
  }
  it('starts with the first sentence as soon as it is complete', () => {
    expect(nextSpeech('Hello there', 0, false, notes)).toBeNull()
    expect(nextSpeech('Hello there. How', 0, false, notes)?.text).toBe('Hello there.')
    expect(all('Hello there. How are you? Fine.')).toEqual(['Hello there.', 'How are you? Fine.'])
  })
  it('does not stop at short forms and numbers', () => {
    expect(all('Das sind z. B. 3.5 Liter von Dr. Huber.')).toEqual(['Das sind z. B. 3.5 Liter von Dr. Huber.'])
  })
  it('leaves out marks, links and sources', () => {
    expect(plainSpeech('## **Bold** and *soft*, see [the page](https://a.example/x) [W1] `run` 🙂')).toBe('Bold and soft, see the page run')
    expect(plainSpeech('- one\n- two')).toBe('one two')
    expect(plainSpeech('one\r\r  - two\u2028***\r\t2. three\r ---\rfour')).toBe('one two 2. three four')
    expect(plainSpeech('snake_case_name stays')).toBe('snake_case_name stays')
  })
  it('takes a source mark out with its brackets and the space before it', () => {
    for (const mark of ['[W1]', '[1]', '[W1, W3]', '[W2; W4]', '[^2]', '([W1])', '([W1], [W2])', '[1](https://a.example/x)', '[W1][W2]', '[1] [2]'])
      expect(plainSpeech(`It costs 840 euros ${mark}. Really.`)).toBe('It costs 840 euros. Really.')
    expect(plainSpeech('In [2024] it was less (see [W1]).')).toBe('In [2024] it was less (see).')
  })
  it('keeps a date and a year at the start of a line or sentence, and the numbers of a list', () => {
    expect(speechText('14. März 2027: Umzug\n1989. Danach kam viel.\n1. Mehl\n2) Zucker\n- 3. Oktober'))
      .toBe('14. März 2027: Umzug\n\n1989. Danach kam viel.\n1. Mehl\n\n2) Zucker\n\n3. Oktober')
    expect(all('Der Termin steht fest. 14. März 2027 ist der Umzug.')).toEqual(['Der Termin steht fest.', '14. März 2027 ist der Umzug.'])
    expect(all('Wann war das? 1989. Danach kam viel.')).toEqual(['Wann war das?', '1989. Danach kam viel.'])
    expect(all('Einkaufen:\n1. Mehl\n2. Zucker\n')).toEqual(['Einkaufen:', '1. Mehl, 2. Zucker'])
  })
  it('does not cut a date in bold, and leaves no asterisks of what it cuts', () => {
    for (const date of ['**14. März 2027**', '*14. März 2027*', '14\\. März 2027', '[14. März 2027](https://a.example/x)'])
      expect(all(`Am ${date} ist der Umzug.`)).toEqual(['Am 14. März 2027 ist der Umzug.'])
    expect(all('Am 13./14. März und 15.–16. Mai ist zu.')).toEqual(['Am 13./14. März und 15.–16. Mai ist zu.'])
    expect(all('**Achtung! Das ist wichtig** und eilt. *Hinweis: Frag nach.* Gut.')).toEqual(['Achtung!', 'Das ist wichtig und eilt. Hinweis: Frag nach. Gut.'])
    for (const text of ['5 * 3 * 2 = 30, 2**3 = 8', 'alle *.txt', 'ein 5* Hotel']) expect(plainSpeech(text)).toBe(text)
  })
  it('takes lists of numbers and places in a list for what they are, not for sources', () => {
    for (const text of ['The list [1, 2, 3] has three.', 'The range is [0; 5].', 'Take list[0] first.'])
      expect(plainSpeech(text)).toBe(text)
    expect(plainSpeech('Take `list[1]` and `[1]` first[1], then [2][W1, 3].')).toBe('Take list[1] and [1] first, then.')
  })
  it('keeps the lines of a finished answer, the words of code and tables, and lists a question', () => {
    expect(speechText('## Rent\n\nIt is **840 euros** [W1].\n- heating [1]\n- water\n\n---\n| Item | Cost |\n|---|---|\n| Heat | 70 [W2] |'))
      .toBe('Rent\n\nIt is 840 euros.\nheating\n\nwater\n\nItem, Cost\n\nHeat, 70')
    // a line of a paragraph goes on in the next one
    expect(speechText('A long\nsentence.\n- Really?\n- Yes')).toBe('A long\nsentence.\nReally?\nYes')
    // and so does one of an entry
    expect(speechText('- one two\n  three four\n- five\n  six.\n- seven\nThe end')).toBe('one two\nthree four\n\nfive\nsix.\nseven\n\nThe end')
    // but not a title and the text under it
    expect(speechText('1. **Rent**\n   It is 840 euros\n2. Heat  \n   you pay the city.')).toBe('1. Rent\n\nIt is 840 euros\n\n2. Heat\n\nyou pay the city.')
    expect(speechText('Your mail:\n```text\nDear Ann, see list[1]\n```\nDone.')).toBe('Your mail:\nDear Ann, see list[1]\nDone.')
    expect(speechText(`Sure.\n${QUESTION}`)).toBe('Sure.\nTea or coffee?\n\nTea\n\nCoffee')
    expect(speechText('👍')).toBe('👍')
  })
  it('reads a question with buttons as its list, once the answer is complete', () => {
    const whole = `Sure. ${'Very well. '.repeat(3)}\n${QUESTION}`
    for (const text of [whole, whole.replace('choice', 'json'), whole.replace(/```(choice)?/g, '')]) {
      let at = 0
      const said: string[] = []
      for (let n = 1; n <= text.length; n++) {
        const soFar = readable(text.slice(0, n), false)
        for (let piece; (piece = nextSpeech(soFar, at, false, notes)); at = piece.to) if (piece.text) said.push(piece.text)
      }
      expect(said.join(' ')).toBe('Sure. Very well. Very well. Very well.')
      for (let piece; (piece = nextSpeech(readable(text, true), at, true, notes)); at = piece.to) if (piece.text) said.push(piece.text)
      expect(said.at(-1)).toBe('Tea or coffee? Tea, Coffee')
    }
    // of an answer with something else in a block nothing is lost
    expect(readable('Look:\n```json\n{"a": 1}\n```\nDone', false)).toBe('Look:\n```json\n{"a": 1}\n```\nDone')
  })
  it('reads a link with brackets in its address', () => {
    expect(plainSpeech('See [the bank](https://a.example/Bank_(river)) and ![a photo](data:image/png;base64,AAAA) here')).toBe('See the bank and here')
  })
  it('gets through endless marks, short forms and brackets in no time', () => {
    const begin = Date.now()
    expect(nextSpeech('.'.repeat(1_000_000), 0, false, notes)).toBeNull()
    expect(nextSpeech('a. '.repeat(400_000), 0, false, notes)).toBeNull()
    expect(nextSpeech('.'.repeat(1_000_000) + ' Next', 0, false, notes)?.to).toBe(1_000_000)
    for (const part of ['[', '![', '[a](', '[1](', '([1]', '[1, ', '[W1, ', ' (', '*', '**a ', '.* ', '`[1]']) plainSpeech(part.repeat(400_000))
    for (const part of ['|', '```\n', '- a [1]\n', '| \n', ' ']) speechText(part.repeat(300_000))
    // line ends that are no "\n": each one is the start of a line
    for (const part of ['\r', '\u2028', '-\r\r', '- \u2029 ', '*\r\r_ ']) {
      speechText(`Hello${part.repeat(300_000)}a`)
      nextSpeech(`Hello${part.repeat(300_000)}a`, 0, true, notes)
    }
    expect(Date.now() - begin).toBeLessThan(12_000)
  })
  it('only mentions code and tables, and waits until they are complete', () => {
    const text = 'Try this:\n```py\nprint(1)\n```\nDone.\n| a | b |\n|---|---|\n| 1 | 2 |\n\nThat is all.'
    expect(all(text)).toEqual(['Try this:', notes.code, 'Done.', notes.table, 'That is all.'])
    expect(all('Try this:\n```py\nprint(1).\nx', false)).toEqual(['Try this:'])
  })
  it('recognizes its own voice', () => {
    expect(isEcho('the sun is shining', 'Today the sun is shining again.')).toBe(true)
    expect(isEcho('stop please tell me about rain', 'Today the sun is shining again.')).toBe(false)
  })
})

/** A computer without microphone and loudspeaker. `heard`: what is said, one entry per turn. */
function computer(heard: (string | null)[], answers: (Answer | Error)[], extra: Partial<TalkTools> = {}) {
  const sent: string[] = [], read: string[] = [], states: TalkState[] = []
  const never = (signal: AbortSignal) => new Promise<void>((_, no) => signal.addEventListener('abort', () => no(Error('off'))))
  let current: string | null = ''
  const tools: TalkTools = {
    ear: {
      hear: async () => { current = heard.length ? heard.shift()! : null; return current === null ? null : new Blob(['x']) },
      interrupted: never,
    },
    write: async () => current ?? '',
    send: (text) => {
      sent.push(text)
      const answer = answers.shift()!
      return () => { if (answer instanceof Error) throw answer; return answer }
    },
    stopAnswer: vi.fn(async () => {}),
    voice: async (text) => async () => { read.push(text) },
    key: never,
    byVoice: () => true,
    echo: vi.fn(),
    notes,
    errorText: (err) => (err as Error).message,
    ...extra,
  }
  return { tools, sent, read, states, show: (s: TalkState) => void states.push(s) }
}

describe('the conversation', () => {
  it('sends what was said, reads the answer and listens again until nobody speaks', async () => {
    const c = computer(['Hello', 'And now?', null], [{ text: 'Hi. Nice.', done: true }, { text: 'Rain.', done: true }])
    expect(await talk(c.tools, new AbortController().signal, c.show)).toBe('silence')
    expect(c.sent).toEqual(['Hello', 'And now?'])
    expect(c.read).toEqual(['Hi.', 'Nice.', 'Rain.'])
    expect(c.states.map((s) => s.phase).slice(0, 5)).toEqual(['listen', 'understand', 'think', 'speak', 'speak'])
  })
  it('asks again and gives up after three times without a word', async () => {
    const c = computer(['', '', ''], [])
    expect(await talk(c.tools, new AbortController().signal, c.show)).toBe('unclear')
    expect(c.states.filter((s) => s.note === 'again')).toHaveLength(2)
  })
  it('stops the answer when the person speaks over it, and answers that', async () => {
    let cut = () => {}
    const c = computer(['Tell me a story', 'Stop, what is the time', null], [{ text: 'Once upon a time.', done: true }, { text: 'Noon.', done: true }])
    const plain = c.tools.voice
    c.tools.voice = async (text, signal) => text.startsWith('Once')
      ? (s) => new Promise((_, no) => { s.addEventListener('abort', () => no(Error('off'))); cut() })
      : plain(text, signal)
    c.tools.ear.interrupted = (signal) => new Promise((ok, no) => { cut = ok; signal.addEventListener('abort', () => no(Error('off'))) })
    expect(await talk(c.tools, new AbortController().signal, c.show)).toBe('silence')
    expect(c.sent).toEqual(['Tell me a story', 'Stop, what is the time'])
    expect(c.tools.stopAnswer).toHaveBeenCalledTimes(1)
    expect(c.read).toEqual(['Noon.'])
  })
  it('reads on when the interruption was only its own loudspeaker', async () => {
    let cut: (() => void) | undefined
    const c = computer(['Tell me a story', 'upon a time', null], [{ text: 'Once upon a time. The end.', done: true }])
    const plain = c.tools.voice
    let first = true
    c.tools.voice = async (text, signal) => {
      if (!first) return plain(text, signal)
      first = false
      return (s) => new Promise((_, no) => { s.addEventListener('abort', () => no(Error('off'))); cut?.() })
    }
    let on = true
    c.tools.byVoice = () => on
    c.tools.echo = vi.fn(() => { on = false })
    c.tools.ear.interrupted = (signal) => new Promise((ok, no) => { cut = ok; signal.addEventListener('abort', () => no(Error('off'))) })
    expect(await talk(c.tools, new AbortController().signal, c.show)).toBe('silence')
    expect(c.tools.echo).toHaveBeenCalledTimes(1)
    expect(c.tools.stopAnswer).not.toHaveBeenCalled()
    expect(c.read).toEqual(['Once upon a time.', 'The end.'])
  })
  it('goes on listening when only the voice fails, and ends when the answer fails', async () => {
    const c = computer(['Hello', null], [{ text: 'Hi.', done: true }], { voice: async () => { throw Error('no memory') } })
    expect(await talk(c.tools, new AbortController().signal, c.show)).toBe('silence')
    expect(c.states.at(-1)).toMatchObject({ phase: 'listen', note: 'mute', detail: 'no memory' })
    const d = computer(['Hello'], [Error('chat full')])
    await expect(talk(d.tools, new AbortController().signal, d.show)).rejects.toThrow('chat full')
  })
  it('ends without an error when the person stops it', async () => {
    const ctrl = new AbortController()
    const c = computer(['Hello'], [{ text: 'Still thinking', done: false }])
    const over = talk(c.tools, ctrl.signal, c.show)
    setTimeout(() => ctrl.abort(), 30)
    expect(await over).toBeNull()
  })
})
