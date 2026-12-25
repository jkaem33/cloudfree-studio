import { describe, expect, it } from 'vitest'
import { parseMermaid, type Flow, type Sequence } from './mermaid'
import { placeFlow, placeSequence, textWidth, wrap } from './diagram'

const flow = (code: string) => parseMermaid(code) as Flow
const sequence = (code: string) => parseMermaid(code) as Sequence

describe('flowcharts', () => {
  it('gives up quickly on a runaway answer', () => {
    const side = (name: string) => Array.from({ length: 5000 }, (_, i) => name + i).join('&')
    const start = performance.now()
    expect(parseMermaid(`flowchart TD\n${side('a')}-->${side('b')}`)).toBeNull()
    const few = (name: string) => Array.from({ length: 40 }, (_, i) => name + i).join('&')
    expect(parseMermaid(`flowchart TD\n${few('a')}-->${few('b')}`)).toBeNull()
    parseMermaid(`flowchart TD\nA["${'`'.repeat(15_000)}"]`)
    expect(performance.now() - start).toBeLessThan(1000)
  })

  it('does not hang on repeated marks', () => {
    const start = performance.now()
    for (const part of ['""', '"', '"a', '|"', '-', '=', '.-', '-.', '--"', ' ', '<', '<a', '<b>', '`', '&', '((', ':::', 'a-', '\\n', '#quot;']) {
      const run = part.repeat(Math.floor(3000 / part.length))
      for (const line of [`A -->|${run}`, `A --> |${run}| B`, `A -- ${run}`, `A -- ${run} --> B`, `A["${run}`, `A[${run}] --> B`, `A${run}`]) {
        parseMermaid(`flowchart TD\n${line}`)
      }
      for (const line of [`A->>B: ${run}`, `${run}->>B: x`, `note over A${run}: x`, `loop ${run}`]) parseMermaid(`sequenceDiagram\n${line}`)
      parseMermaid(`pie title ${run}\n"${run}" : 3`)
    }
    expect(performance.now() - start).toBeLessThan(3000)
  })

  it('reads quotes in a text and strips nested tags', () => {
    expect(flow('flowchart TD\nA -->|5" x 6" pipe| B').edges[0].text).toBe('5" x 6" pipe')
    expect(flow('flowchart TD\nA -->|"a|b"| B').edges[0].text).toBe('a|b')
    expect(flow('flowchart TD\nA[x<<b>i>y] --> B').nodes[0].text).toBe('xy')
  })

  it('reads shapes, chains, texts and kinds of lines', () => {
    const f = flow(`flowchart LR
      %% a comment
      A[Start] --> B{"Paid (yes/no)?"}
      B -->|Yes| C([Ship])
      B -- No --> D[(Reminder)]
      C & D -.-> E((End))
      E ==> A; A --- C
      A <--> D
      classDef red fill:#f00
      class A red`)
    expect(f.direction).toBe('LR')
    expect(f.nodes.map((n) => [n.id, n.text, n.shape])).toEqual([
      ['A', 'Start', 'box'], ['B', 'Paid (yes/no)?', 'diamond'], ['C', 'Ship', 'round'], ['D', 'Reminder', 'cylinder'], ['E', 'End', 'circle'],
    ])
    expect(f.edges.map((e) => `${e.from} ${e.start ? '<' : ''}${e.line}${e.end ? '>' : ''} ${e.to} ${e.text}`.trim())).toEqual([
      'A solid> B', 'B solid> C Yes', 'B solid> D No', 'C dotted> E', 'D dotted> E', 'E thick> A', 'A solid C', 'A <solid> D',
    ])
  })

  it('reads chains, umlauts, line breaks and texts on the line', () => {
    const f = flow('graph TD\nMüller-Straße["Erst<br/>dann"] --> B -- "noch nicht" --> C\nB -. vielleicht .-> D\nC == sicher ==> D')
    expect(f.nodes[0]).toMatchObject({ id: 'Müller-Straße', text: 'Erst\ndann' })
    expect(f.edges.map((e) => [e.from, e.to, e.text, e.line])).toEqual([
      ['Müller-Straße', 'B', '', 'solid'], ['B', 'C', 'noch nicht', 'solid'], ['B', 'D', 'vielleicht', 'dotted'], ['C', 'D', 'sicher', 'thick'],
    ])
  })

  it('leaves what it does not know as code instead of drawing half of it', () => {
    for (const bad of ['', 'gantt\ntitle x', 'classDiagram\nA <|-- B', 'flowchart TD\nsubgraph one\nA-->B\nend', 'flowchart TD\nA[open --> B', 'flowchart TD\nA ??? B', 'flowchart TD', 'sequenceDiagram\nA->>B: x\nend', 'sequenceDiagram\nloop x\nA->>B: x', 'sequenceDiagram\nwhat is this', 'pie\n"a" : x']) {
      expect(parseMermaid(bad), bad).toBeNull()
    }
  })

  it('places every node in view, none on another, in every direction', () => {
    const code = `
      A[Start] --> B{Valid?}
      B -->|yes| C[Check the amount of the invoice]
      B -->|no| D[Send back]
      D --> A
      C --> E[Pay] --> F[File]
      A --> F
      C --> C
      G --> E`
    for (const direction of ['TD', 'BT', 'LR', 'RL']) {
      const p = placeFlow(flow(`flowchart ${direction}${code}`))
      for (const n of p.nodes) {
        expect(n.x - n.w / 2).toBeGreaterThanOrEqual(0)
        expect(n.y - n.h / 2).toBeGreaterThanOrEqual(0)
        expect(n.x + n.w / 2).toBeLessThanOrEqual(p.width)
        expect(n.y + n.h / 2).toBeLessThanOrEqual(p.height)
        for (const m of p.nodes) {
          if (m === n) continue
          expect(Math.abs(m.x - n.x) >= (m.w + n.w) / 2 || Math.abs(m.y - n.y) >= (m.h + n.h) / 2, `${direction} ${n.id} ${m.id}`).toBe(true)
        }
      }
      const at = Object.fromEntries(p.nodes.map((n) => [n.id, n]))
      const forward = { TD: at.B.y - at.A.y, BT: at.A.y - at.B.y, LR: at.B.x - at.A.x, RL: at.A.x - at.B.x }[direction]
      expect(forward).toBeGreaterThan(0)
      expect(p.edges).toHaveLength(9)
    }
  })

  it('stays quick with the largest chart it draws', () => {
    const lines = Array.from({ length: 79 }, (_, i) => `n${Math.floor(i / 2)} --> n${i + 1}`)
    const start = performance.now()
    expect(placeFlow(flow(`flowchart TD\n${lines.join('\n')}\nn79 --> n0`)).nodes).toHaveLength(80)
    expect(performance.now() - start).toBeLessThan(500)
    expect(flow(`flowchart TD\n${lines.join('\n')}\nn79 --> n80`)).toBeNull()
  })
})

describe('sequence diagrams', () => {
  const code = `sequenceDiagram
    autonumber
    participant C as Customer
    actor S as Shop
    C->>S: Order
    S-->>C: Confirmation
    loop every day
      S->>+S: Check the stock
    end
    alt in stock
      S-)C: Parcel
    else sold out
      S--xC: Cancellation
    end
    Note over C,S: Both sides<br/>keep a copy
    Bank->S: Money`

  it('reads people, messages, notes and frames', () => {
    const s = sequence(code)
    expect(s.people).toEqual([{ id: 'C', name: 'Customer' }, { id: 'S', name: 'Shop' }, { id: 'Bank', name: 'Bank' }])
    expect(s.items.map((i) => (i.kind === 'message' ? `${i.from}>${i.to} ${i.head}${i.dotted ? ' dotted' : ''}` : i.kind))).toEqual([
      'C>S arrow', 'S>C arrow dotted', 'open', 'S>S arrow', 'close', 'open', 'S>C open', 'split', 'S>C cross dotted', 'close', 'note', 'Bank>S none',
    ])
  })

  it('keeps everything in view, one below the other', () => {
    const p = placeSequence(sequence(code))
    let last = 0
    for (const i of p.items) {
      expect(i.y).toBeGreaterThanOrEqual(last)
      last = i.y
      if (i.kind === 'message') continue
      expect(i.x).toBeGreaterThanOrEqual(0)
      expect(i.x + i.w).toBeLessThanOrEqual(p.width)
      expect(i.y + i.h).toBeLessThanOrEqual(p.height)
    }
  })
})

it('reads a pie', () => {
  expect(parseMermaid('pie showData title Costs\n"Rent" : 800\n"Food" : 350.5')).toEqual({ type: 'pie', title: 'Costs', unit: '', labels: ['Rent', 'Food'], series: [{ name: '', values: [800, 350.5] }] })
})

it('breaks long texts, also a word longer than the line', () => {
  for (const text of ['one two three four five six seven eight', 'Donaudampfschifffahrtsgesellschaftskapitän', 'a\nb']) {
    const rows = wrap(text, 80)
    expect(rows.join('').replace(/\s/g, '')).toBe(text.replace(/\s/g, ''))
    for (const r of rows) expect(textWidth(r)).toBeLessThanOrEqual(80)
  }
})
