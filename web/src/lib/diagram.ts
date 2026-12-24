/** Where things of a flowchart and of a sequence diagram go. No drawing here (components/Diagram.tsx). */
import type { Flow, FlowEdge, FlowNode, Sequence, SequenceItem } from './mermaid'

export const FONT = 13
export const LINE_HEIGHT = 18
/** Width of a text without a screen: a little generous, so that nothing runs over its box. */
export function textWidth(text: string): number {
  let sum = 0
  for (const ch of text) sum += /[iljtfrI.,:;'|!()[\] ]/.test(ch) ? 4.4 : /[mwMW@%]/.test(ch) ? 11.5 : /[A-ZÄÖÜ&]/.test(ch) ? 9.2 : ch > '\u2e80' ? 13.5 : 7.4
  return sum
}

/** Breaks at spaces; a word longer than the line is cut into pieces. */
export function wrap(text: string, max: number): string[] {
  const out: string[] = []
  for (const part of text.split('\n')) {
    let row = ''
    for (let word of part.split(' ')) {
      if (row && textWidth(`${row} ${word}`) > max) {
        out.push(row)
        row = ''
      }
      while (textWidth(word) > max) {
        let n = word.length - 1
        while (n > 1 && textWidth(word.slice(0, n)) > max) n--
        out.push(word.slice(0, n))
        word = word.slice(n)
      }
      row = row ? `${row} ${word}` : word
    }
    out.push(row)
  }
  return out
}
const widest = (rows: string[]) => Math.max(0, ...rows.map(textWidth))

/* ---------- flowchart ---------- */

export interface PlacedNode extends FlowNode {
  rows: string[]
  x: number
  y: number
  w: number
  h: number
}
export interface PlacedEdge extends FlowEdge {
  points: [number, number][]
  rows: string[]
  /** Middle of the text. */
  at: [number, number]
}
export interface PlacedFlow {
  width: number
  height: number
  /** It runs from side to side (LR, RL). */
  across: boolean
  nodes: PlacedNode[]
  edges: PlacedEdge[]
}

const MARGIN = 12
const GAP = 28
const LEVEL_GAP = 44

function sizeOf(node: FlowNode): { rows: string[]; w: number; h: number } {
  const rows = wrap(node.text, node.shape === 'diamond' ? 130 : 180)
  const w = widest(rows), h = rows.length * LINE_HEIGHT
  if (node.shape === 'diamond') return { rows, w: w * 1.35 + 46, h: h * 1.35 + 36 }
  if (node.shape === 'circle') {
    const d = Math.hypot(w, h) + 20
    return { rows, w: d, h: d }
  }
  return { rows, w: Math.max(48, w + (node.shape === 'box' || node.shape === 'cylinder' ? 28 : 40)), h: h + (node.shape === 'cylinder' ? 30 : 18) }
}

/** One place in a level: a node, or the bend of an edge that passes this level. */
interface Slot {
  key: string
  /** Along the level and across it (in a TB chart: width and height). */
  size: number
  depth: number
  level: number
  at: number
  up: Slot[]
  down: Slot[]
}

/**
 * Levels from the edges (an edge that closes a circle points back), bends for edges over several
 * levels, an order with few crossings, then each level centered over its neighbors.
 */
export function placeFlow(flow: Flow): PlacedFlow {
  const across = flow.direction === 'LR' || flow.direction === 'RL'
  const sizes = new Map(flow.nodes.map((n) => [n.id, sizeOf(n)]))
  const loops = flow.edges.filter((e) => e.from === e.to)

  // edges that would close a circle count the other way round for the levels
  const out = new Map<string, FlowEdge[]>(flow.nodes.map((n) => [n.id, []]))
  for (const e of flow.edges) if (e.from !== e.to) out.get(e.from)!.push(e)
  const back = new Set<FlowEdge>()
  const seen = new Map<string, 'open' | 'done'>()
  const visit = (id: string) => {
    seen.set(id, 'open')
    for (const e of out.get(id)!) {
      if (seen.get(e.to) === 'open') back.add(e)
      else if (!seen.has(e.to)) visit(e.to)
    }
    seen.set(id, 'done')
  }
  for (const n of flow.nodes) if (!seen.has(n.id)) visit(n.id)

  const links = flow.edges.filter((e) => e.from !== e.to).map((e) => (back.has(e) ? { e, a: e.to, b: e.from } : { e, a: e.from, b: e.to }))
  const level = new Map(flow.nodes.map((n) => [n.id, 0]))
  for (let changed = true, round = 0; changed && round <= flow.nodes.length; round++) {
    changed = false
    for (const { a, b } of links) {
      if (level.get(b)! <= level.get(a)!) {
        level.set(b, level.get(a)! + 1)
        changed = true
      }
    }
  }
  const levels: Slot[][] = Array.from({ length: Math.max(...level.values()) + 1 }, () => [])
  const slots = new Map<string, Slot>()
  const add = (key: string, at: number, size: number, depth: number) => {
    const slot: Slot = { key, size, depth, level: at, at: 0, up: [], down: [] }
    levels[at].push(slot)
    slots.set(key, slot)
    return slot
  }
  for (const n of flow.nodes) {
    const { w, h } = sizes.get(n.id)!
    add(n.id, level.get(n.id)!, across ? h : w, across ? w : h)
  }
  /** Slots an edge runs through, from its upper to its lower end. */
  const ways = links.map(({ e, a, b }, i) => {
    const rows = e.text ? wrap(e.text, 140) : []
    const way = [slots.get(a)!]
    const first = level.get(a)! + 1, last = level.get(b)!
    for (let l = first; l < last; l++) way.push(add(`\u0000${i}.${l}`, l, across ? Math.max(12, rows.length * LINE_HEIGHT) : 12, 0))
    way.push(slots.get(b)!)
    for (let k = 1; k < way.length; k++) {
      way[k - 1].down.push(way[k])
      way[k].up.push(way[k - 1])
    }
    return { e, way, rows }
  })

  const mean = (list: Slot[], value: (s: Slot) => number, none: number) => (list.length ? list.reduce((sum, s) => sum + value(s), 0) / list.length : none)
  for (let round = 0; round < 8; round++) {
    const down = round % 2 === 0
    const place = new Map<Slot, number>()
    levels.forEach((l) => l.forEach((s, i) => place.set(s, i)))
    for (const l of down ? levels : levels.toReversed()) {
      const weight = new Map(l.map((s, i) => [s, mean(down ? s.up : s.down, (o) => place.get(o)!, i)]))
      l.sort((x, y) => weight.get(x)! - weight.get(y)!)
      l.forEach((s, i) => place.set(s, i))
    }
  }

  // texts of neighboring edges lie next to each other in the gap between two levels: keep them apart
  const roomy = !across && ways.some((w) => w.rows.length)
  const gap = roomy ? GAP + 12 : GAP
  const need = (a: Slot, b: Slot) => (a.size + b.size) / 2 + gap
  for (const l of levels) {
    let x = 0
    l.forEach((s, i) => {
      x = i ? x + need(l[i - 1], s) : 0
      s.at = x
    })
  }
  for (let round = 0; round < 12; round++) {
    const down = round % 2 === 0
    for (const l of down ? levels : levels.toReversed()) {
      const wish = l.map((s) => mean(down ? s.up : s.down, (o) => o.at, s.at))
      // from the left and from the right with the distances kept, then the middle of both
      const left = [...wish], right = [...wish]
      for (let i = 1; i < l.length; i++) left[i] = Math.max(left[i], left[i - 1] + need(l[i - 1], l[i]))
      for (let i = l.length - 2; i >= 0; i--) right[i] = Math.min(right[i], right[i + 1] - need(l[i], l[i + 1]))
      l.forEach((s, i) => (s.at = (left[i] + right[i]) / 2))
    }
  }

  // room for the texts between the levels
  const start: number[] = []
  let depth = 0
  levels.forEach((l, i) => {
    start[i] = depth
    const texts = ways.filter(({ way }) => way[0].level === i || (way.length > 2 && way.at(-1)!.level === i + 1)).map((w) => (across ? widest(w.rows) : w.rows.length * LINE_HEIGHT))
    depth += Math.max(0, ...l.map((s) => s.depth)) + LEVEL_GAP + (Math.max(0, ...texts) ? Math.max(...texts) + (across ? 16 : 4) : 0)
  })
  const total = (i: number) => Math.max(0, ...levels[i].map((s) => s.depth))
  const low = Math.min(...[...slots.values()].map((s) => s.at - s.size / 2))
  const flip = flow.direction === 'BT' || flow.direction === 'RL'
  const end = start.at(-1)! + total(levels.length - 1)
  const to = (along: number, deep: number): [number, number] => {
    const d = flip ? end - deep : deep
    return across ? [d, along - low] : [along - low, d]
  }
  const middle = (s: Slot) => start[s.level] + total(s.level) / 2

  const nodes = flow.nodes.map((n) => {
    const s = slots.get(n.id)!, size = sizes.get(n.id)!
    const [x, y] = to(s.at, middle(s))
    return { ...n, ...size, x, y }
  })
  // several edges on one side of a node each get a place of their own, in the order of where they go
  const ports = new Map<string, number>()
  const shapes = new Map(flow.nodes.map((n) => [n.id, n.shape]))
  for (const n of flow.nodes) {
    const s = slots.get(n.id)!
    for (const lower of [true, false]) {
      const here = ways.map((w, i) => ({ w, i })).filter(({ w }) => (lower ? w.way[0] : w.way.at(-1)) === s)
      here.sort((a, b) => (lower ? a.w.way[1].at - b.w.way[1].at : a.w.way.at(-2)!.at - b.w.way.at(-2)!.at) || a.i - b.i)
      const apart = Math.min(26, (s.size * 0.7) / here.length)
      here.forEach(({ i }, k) => ports.set(`${i}${lower}`, (k - (here.length - 1) / 2) * apart))
    }
  }
  /** How far the outline is from the middle, `off` beside it. */
  const reach = (s: Slot, off: number) => {
    const shape = shapes.get(s.key), part = Math.min(1, Math.abs(off) / (s.size / 2))
    if (shape === 'diamond') return (s.depth / 2) * (1 - part)
    if (shape === 'circle') return (s.depth / 2) * Math.sqrt(1 - part * part)
    return s.depth / 2
  }
  const edges: PlacedEdge[] = ways.map(({ e, way, rows }, i) => {
    const points = way.flatMap((s, k): [number, number][] => {
      const mid = middle(s)
      const off = ports.get(`${i}${k === 0}`)!
      if (k === 0) return [to(s.at + off, mid + reach(s, off))]
      if (k === way.length - 1) return [to(s.at + off, mid - reach(s, off))]
      return [to(s.at, start[s.level]), to(s.at, start[s.level] + total(s.level))]
    })
    // the text sits in the first gap, a bit nearer to where the ways have parted
    const [p, q] = points
    const at: [number, number] = [p[0] + (q[0] - p[0]) * 0.55, p[1] + (q[1] - p[1]) * 0.55]
    return { ...e, rows, at, points: back.has(e) ? points.toReversed() : points }
  })
  for (const e of loops) {
    const n = nodes.find((x) => x.id === e.from)!
    const x = n.x + n.w / 2, rows = e.text ? wrap(e.text, 140) : []
    edges.push({ ...e, rows, points: [[x, n.y - 8], [x + 24, n.y - 8], [x + 24, n.y + 8], [x, n.y + 8]], at: [x + 30 + widest(rows) / 2, n.y] })
  }

  // everything into view, texts included
  const boxes = [
    ...nodes.map((n) => [n.x - n.w / 2, n.y - n.h / 2, n.x + n.w / 2, n.y + n.h / 2]),
    ...edges.flatMap((e) => [
      ...e.points.map(([x, y]) => [x, y, x, y]),
      [e.at[0] - widest(e.rows) / 2 - 4, e.at[1] - (e.rows.length * LINE_HEIGHT) / 2, e.at[0] + widest(e.rows) / 2 + 4, e.at[1] + (e.rows.length * LINE_HEIGHT) / 2],
    ]),
  ]
  const x0 = Math.min(...boxes.map((b) => b[0])) - MARGIN, y0 = Math.min(...boxes.map((b) => b[1])) - MARGIN
  const shift = ([x, y]: [number, number]): [number, number] => [x - x0, y - y0]
  return {
    width: Math.ceil(Math.max(...boxes.map((b) => b[2])) - x0 + MARGIN),
    height: Math.ceil(Math.max(...boxes.map((b) => b[3])) - y0 + MARGIN),
    across,
    nodes: nodes.map((n) => ({ ...n, x: n.x - x0, y: n.y - y0 })),
    edges: edges.map((e) => ({ ...e, at: shift(e.at), points: e.points.map(shift) })),
  }
}

/* ---------- sequence ---------- */

export type PlacedItem =
  | (Extract<SequenceItem, { kind: 'message' }> & { x1: number; x2: number; y: number; rows: string[] })
  | (Extract<SequenceItem, { kind: 'note' }> & { x: number; y: number; w: number; h: number; rows: string[] })
  | { kind: 'frame'; word: string; text: string; x: number; y: number; w: number; h: number; splits: { y: number; text: string }[] }
export interface PlacedSequence {
  width: number
  height: number
  title: string
  people: { id: string; rows: string[]; x: number; w: number }[]
  /** Height of the boxes with the names; the lifelines start there. */
  head: number
  top: number
  items: PlacedItem[]
}

export function placeSequence(sequence: Sequence): PlacedSequence {
  const people = sequence.people.map((p) => {
    const rows = wrap(p.name, 130)
    return { id: p.id, rows, w: Math.max(72, widest(rows) + 28), x: 0 }
  })
  const index = new Map(people.map((p, i) => [p.id, i]))
  // the columns are as far apart as the texts between them need
  const space = people.map((p, i) => (i ? (people[i - 1].w + p.w) / 2 + 24 : 0))
  const TEXT = 220
  let right = 0
  for (const item of sequence.items) {
    if (item.kind === 'message') {
      const [a, b] = [index.get(item.from)!, index.get(item.to)!].sort((x, y) => x - y)
      const w = Math.min(TEXT, widest(item.text.split('\n'))) + 24
      if (a === b) {
        if (a === people.length - 1) right = Math.max(right, w + 24)
        else space[a + 1] = Math.max(space[a + 1], w + 40)
      } else for (let i = a + 1; i <= b; i++) space[i] = Math.max(space[i], w / (b - a))
    }
  }
  const padding = MARGIN + (sequence.items.some((i) => i.kind === 'open') ? 16 : 0)
  people.forEach((p, i) => (p.x = i ? people[i - 1].x + space[i] : padding + p.w / 2))
  const top = sequence.title ? 30 : MARGIN
  const head = Math.max(...people.map((p) => p.rows.length)) * LINE_HEIGHT + 16
  let y = top + head + 14
  let low = 0, high = people.at(-1)!.x + Math.max(people.at(-1)!.w / 2, right) + padding
  const items: PlacedItem[] = []
  const open: Extract<PlacedItem, { kind: 'frame' }>[] = []
  for (const item of sequence.items) {
    if (item.kind === 'message') {
      const x1 = people[index.get(item.from)!].x, x2 = people[index.get(item.to)!].x
      const rows = item.text ? wrap(item.text, x1 === x2 ? TEXT : Math.max(TEXT, Math.abs(x2 - x1) - 16)) : []
      if (x1 === x2) {
        items.push({ ...item, x1, x2, y: y + 8, rows })
        y += Math.max(36, rows.length * LINE_HEIGHT + 14)
      } else {
        y += rows.length * LINE_HEIGHT + 8
        items.push({ ...item, x1, x2, y, rows })
        y += 14
      }
    } else if (item.kind === 'note') {
      const xs = item.over.map((id) => people[index.get(id)!].x)
      const span = Math.max(...xs) - Math.min(...xs)
      const rows = wrap(item.text, Math.max(160, span))
      const w = Math.max(widest(rows) + 20, span ? span + 40 : 0), h = rows.length * LINE_HEIGHT + 12
      const mid = (Math.max(...xs) + Math.min(...xs)) / 2
      const x = item.side === 'left' ? mid - w - 10 : item.side === 'right' ? mid + 10 : mid - w / 2
      items.push({ ...item, rows, x, y: y + 4, w, h })
      low = Math.min(low, x - MARGIN)
      high = Math.max(high, x + w + MARGIN)
      y += h + 14
    } else if (item.kind === 'open') {
      const frame: PlacedItem = { kind: 'frame', word: item.word, text: item.text, x: 0, y: y + 2, w: 0, h: 0, splits: [] }
      items.push(frame)
      open.push(frame)
      y += LINE_HEIGHT + 14
    } else if (item.kind === 'split') {
      y += 4
      open.at(-1)!.splits.push({ y, text: item.text })
      y += LINE_HEIGHT + 10
    } else {
      const frame = open.pop()!
      const inset = 4 + open.length * 5
      frame.x = inset
      frame.w = -inset // the full width minus both sides, known at the end
      frame.h = y + 4 - frame.y
      y += 12
    }
  }
  for (const item of items) if (item.kind === 'frame') item.w = high - low + 2 * item.w
  const shift = -low
  return {
    width: Math.ceil(high - low),
    height: Math.ceil(y + 8),
    title: sequence.title,
    top,
    head,
    people: people.map((p) => ({ ...p, x: p.x + shift })),
    items: items.map((i) => (i.kind === 'message' ? { ...i, x1: i.x1 + shift, x2: i.x2 + shift } : i.kind === 'note' ? { ...i, x: i.x + shift } : i)),
  }
}
