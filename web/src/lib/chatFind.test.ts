// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { bestRange, termRanges } from './chatSearch'
import { FIND_ALL, FIND_NOW, clearPaint, findAll, findHits, hitBoxes, paint } from './chatFind'

const page = (html: string) => {
  const el = document.createElement('div')
  el.innerHTML = html
  return el
}
const texts = (html: string, query: string) => findHits(page(html), query).map((h) => h.range.toString())

describe('findAll', () => {
  it('makes no difference between upper and lower case and accents, and answers in the original characters', () => {
    expect(findAll('Belém, BELEM und belem', 'belém')).toEqual([[0, 5], [7, 12], [17, 22]])
    expect(findAll('aaaa', 'aa')).toEqual([[0, 2], [2, 4]])
    expect(findAll('Text', '  ')).toEqual([])
    // decomposed letters are longer in the original than when folded
    const text = 'Cafe\u0301 und Tee'
    const [[from, to]] = findAll(text, 'café')
    expect(text.slice(from, to).normalize('NFC')).toBe('Café')
  })
})

describe('findHits', () => {
  it('finds a text that runs across bold words, but not across paragraphs', () => {
    expect(texts('<p>Der <b>Zug ab</b> Rossio</p>', 'zug ab rossio')).toEqual(['Zug ab Rossio'])
    expect(texts('<p>Zug ab</p><p>Rossio</p>', 'ab rossio')).toEqual([])
  })
  it('leaves out buttons, measurements, what only the screen reader reads and notes of Studio', () => {
    const html = '<h2 class="sr-only">Sintra</h2><p>Sintra</p><button>Sintra</button><div class="msg__foot">Sintra</div><aside class="answer-extra">Sintra</aside>'
    expect(texts(html, 'sintra')).toEqual(['Sintra'])
  })
  it('leaves out what is closed or not shown', () => {
    const area = page('<div class="msg-turn"><details><summary>Sintra call</summary><pre>Sintra result</pre></details><p>Sintra</p></div>')
    document.body.append(area)
    expect(findHits(area, 'sintra')).toHaveLength(2)
    area.querySelector('details')!.open = true
    expect(findHits(area, 'sintra')).toHaveLength(3)
    const hidden = area.querySelector('p')! as HTMLElement & { checkVisibility: () => boolean }
    hidden.checkVisibility = () => false
    hidden.style.display = 'contents' // no box, but its text is there
    expect(findHits(area, 'sintra')).toHaveLength(3)
    hidden.style.display = 'none'
    expect(findHits(area, 'sintra')).toHaveLength(2)
    area.remove()
  })
  it('knows in which message a hit stands', () => {
    const el = page('<div class="msg-turn" id="a"><p>eins</p></div><div class="msg-turn" id="b"><p>eins</p></div>')
    expect(findHits(el, 'eins').map((h) => h.turn?.id)).toEqual(['a', 'b'])
  })
})

it('takes the place where the words stand together, not the first one', () => {
  const area = page('<p>Meine Miete ist hoch.</p><p>'+'Etwas anderes. '.repeat(14)+'</p><p>Die Kaution und die Miete sind bezahlt.</p>')
  const ranges = termRanges(area, ['miete', 'kaution'])
  expect(ranges).toHaveLength(3)
  expect(bestRange(ranges, ['miete', 'kaution'])!.startContainer.textContent).toContain('bezahlt')
  expect(bestRange([], ['miete'])).toBeUndefined()
})

describe('painting', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('uses the Highlight API and never touches the messages', () => {
    const painted = new Map<string, { ranges: Range[]; priority: number }>()
    vi.stubGlobal('CSS', { highlights: painted })
    vi.stubGlobal('Highlight', class { ranges: Range[]; priority = 0; constructor(...ranges: Range[]) { this.ranges = ranges } })
    const el = page('<p>eins zwei eins</p>')
    const before = el.innerHTML
    const hits = findHits(el, 'eins')
    paint(hits, 1)
    expect(painted.get(FIND_ALL)?.ranges).toHaveLength(2)
    expect(painted.get(FIND_NOW)?.ranges).toEqual([hits[1].range])
    expect(painted.get(FIND_NOW)?.priority).toBeGreaterThan(painted.get(FIND_ALL)!.priority)
    expect(el.innerHTML).toBe(before)
    clearPaint()
    expect(painted.size).toBe(0)
  })
  it('gives boxes to a browser without it', () => {
    const area = page('')
    area.getBoundingClientRect = () => ({ top: 100, left: 50 }) as DOMRect
    const range = { getClientRects: () => [{ top: 130, left: 60, width: 40, height: 18 }] } as unknown as Range
    expect(hitBoxes([{ range, turn: null }], 0, area)).toEqual([{ top: 30, left: 10, width: 40, height: 18, now: true }])
  })
})
