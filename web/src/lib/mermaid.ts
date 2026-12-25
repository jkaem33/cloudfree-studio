/**
 * The part of Mermaid that language models write most: flowcharts, sequence diagrams and pies.
 * Read here instead of with the mermaid package: that one is several times as large as the whole
 * page and builds HTML from the text. What this file does not know returns null, and the block
 * stays code; nothing is drawn with parts missing.
 */
import { chartNumber, type ChartSpec } from './chart'

export type NodeShape = 'box' | 'round' | 'circle' | 'diamond' | 'hexagon' | 'cylinder' | 'slant'
export interface FlowNode {
  id: string
  text: string
  shape: NodeShape
}
export interface FlowEdge {
  from: string
  to: string
  text: string
  line: 'solid' | 'dotted' | 'thick'
  /** Arrow heads at the end and at the start. */
  end: boolean
  start: boolean
}
export interface Flow {
  kind: 'flow'
  direction: 'TB' | 'BT' | 'LR' | 'RL'
  nodes: FlowNode[]
  edges: FlowEdge[]
}
export type SequenceItem =
  | { kind: 'message'; from: string; to: string; text: string; dotted: boolean; head: 'arrow' | 'open' | 'cross' | 'none' }
  | { kind: 'note'; over: string[]; side: 'over' | 'left' | 'right'; text: string }
  /** loop, alt, opt …; `else` and `and` split the frame. */
  | { kind: 'open'; word: string; text: string }
  | { kind: 'split'; text: string }
  | { kind: 'close' }
export interface Sequence {
  kind: 'sequence'
  title: string
  people: { id: string; name: string }[]
  items: SequenceItem[]
}

const NODES_MAX = 80
const ITEMS_MAX = 200
/** Far above what such a diagram needs; it keeps a runaway answer from blocking the page. */
const CODE_MAX = 20_000

/** "Text<br/>below", #quot; and quotes as Mermaid writes them. */
function label(raw: string): string {
  let text = raw
    .trim()
    .slice(0, 2000)
    .replace(/^(["`]{1,3})([\s\S]*)\1$/, '$2')
    .replace(/<br\s*\/?>|\\n/gi, '\n')
  // Again until nothing is left: "<<b>i>" would become "<i>"
  for (let before = ''; before !== text;) {
    before = text
    text = text.replace(/<\/?[a-z][^>]*>/gi, '')
  }
  return text
    .replace(/&quot;|#quot;/g, '"')
    .replace(/&lt;|#lt;/g, '<')
    .replace(/&gt;|#gt;/g, '>')
    .replace(/&amp;|#amp;/g, '&')
    .replace(/[^\S\n]+/g, ' ')
    .slice(0, 300)
    .trim()
}

export function parseMermaid(code: string): Flow | Sequence | ChartSpec | null {
  if (code.length > CODE_MAX) return null
  const lines = code
    .replace(/^\s*---\n[\s\S]*?\n---\s*\n/, '') // front matter
    .split('\n')
    .map((l) => l.replace(/(^|\s)%%.*$/, '').trim())
    .filter(Boolean)
  const head = lines[0] ?? ''
  if (/^(flowchart|graph)\b/i.test(head)) return parseFlow(lines)
  if (/^sequenceDiagram\b/i.test(head)) return parseSequence(lines.slice(1))
  if (/^pie\b/i.test(head)) return parsePie(lines)
  return null
}

function parsePie(lines: string[]): ChartSpec | null {
  let title = lines[0].replace(/^pie\s*/i, '').replace(/^showData\s*/i, '').replace(/^title\s*/i, '')
  const labels: string[] = [], values: number[] = []
  for (const l of lines.slice(1)) {
    const named = /^title\s+(.+)$/i.exec(l)
    if (named) {
      title = named[1]
      continue
    }
    if (/^showData$/i.test(l)) continue
    const slice = /^"([^"]*)"\s*:\s*(\S+)$/.exec(l)
    const value = slice && chartNumber(slice[2])
    if (!slice || value == null) return null
    labels.push(label(slice[1]))
    values.push(value)
  }
  return labels.length ? { type: 'pie', title: label(title), unit: '', labels, series: [{ name: '', values }] } : null
}

/* ---------- flowchart ---------- */

/** Opening bracket, closing bracket, shape; the longest opening bracket comes first. */
const SHAPES: [string, string, NodeShape][] = [
  ['(((', ')))', 'circle'], ['([', '])', 'round'], ['[(', ')]', 'cylinder'], ['[[', ']]', 'box'], ['((', '))', 'circle'],
  ['{{', '}}', 'hexagon'], ['[/', '/]', 'slant'], ['[\\', '\\]', 'slant'], ['[', ']', 'box'], ['(', ')', 'round'],
  ['{', '}', 'diamond'], ['>', ']', 'box'],
]
const LINK = /^\s*(<)?(--+|==+|-\.+-?)(>|x(?=[\s|])|o(?=[\s|]))?/
/** "|text|" after a link. A quoted part may contain the bar. Without that case in the first pattern, a quote has only one meaning. */
const PIPED = /^\s*\|((?:"[^"]*"|[^|"])*)\|/
/** The same with an odd quote in the text: up to the next bar. */
const PIPED_ODD = /^\s*\|([^|]*)\|/
/** "-- text -->", "-. text .->", "== text ==>" */
const TEXT_LINK = /^\s*(<)?(--|-\.|==)\s*((?:"[^"]*"|[^\s"|>-])(?:"[^"]*"|(?!--|\.-|==)[^"|])*?)\s*(--+|\.+-|==+)(>|x(?=\s)|o(?=\s))?/

function parseFlow(lines: string[]): Flow | null {
  const head = /^(?:flowchart|graph)(?:\s+(TB|TD|BT|LR|RL))?\s*;?\s*(.*)$/i.exec(lines[0])
  if (!head) return null
  const direction = ((head[1] ?? 'TB').toUpperCase().replace('TD', 'TB') as Flow['direction'])
  const nodes = new Map<string, FlowNode>()
  const edges: FlowEdge[] = []

  /** One node at the start of `text`; what follows it. */
  const node = (text: string): { id: string; rest: string } | null => {
    const id = /^\s*([\p{L}\p{N}_](?:[\p{L}\p{N}_]|[.-](?=[\p{L}\p{N}_]))*)/u.exec(text)
    if (!id) return null
    let rest = text.slice(id[0].length)
    const known = nodes.get(id[1])
    if (!known) nodes.set(id[1], { id: id[1], text: id[1], shape: 'box' })
    const shape = SHAPES.find(([open]) => rest.startsWith(open))
    if (shape) {
      const [open, close, kind] = shape
      const quoted = new RegExp('^\\s*"[^"]*"\\s*').exec(rest.slice(open.length))
      const end = quoted ? open.length + quoted[0].length : rest.indexOf(close, open.length)
      if (end < 0 || !rest.startsWith(close, end)) return null
      nodes.set(id[1], { id: id[1], text: label(rest.slice(open.length, end)) || id[1], shape: kind })
      rest = rest.slice(end + close.length)
    }
    return { id: id[1], rest: rest.replace(/^:::[\w-]+/, '') }
  }
  /** "A & B" */
  const group = (text: string): { ids: string[]; rest: string } | null => {
    const ids: string[] = []
    for (;;) {
      const next = node(text)
      if (!next) return null
      ids.push(next.id)
      if (nodes.size > NODES_MAX || ids.length > ITEMS_MAX) return null
      const and = /^\s*&/.exec(next.rest)
      if (!and) return { ids, rest: next.rest }
      text = next.rest.slice(and[0].length)
    }
  }

  const body = [head[2], ...lines.slice(1)].flatMap((l) => splitStatements(l)).filter(Boolean)
  for (const statement of body) {
    if (/^(classDef|class|style|linkStyle|click|accTitle|accDescr)\b/.test(statement)) continue
    if (/^(subgraph|end|direction)\b/.test(statement)) return null
    let left = group(statement)
    if (!left) return null
    while (left.rest.trim()) {
      const rest: string = left.rest
      const named = TEXT_LINK.exec(rest)
      const plain: RegExpExecArray | null = named ? null : LINK.exec(rest)
      const found = named ?? plain
      if (!found) return null
      let after = rest.slice(found[0].length)
      let text = named ? label(named[3]) : ''
      const piped = PIPED.exec(after) ?? PIPED_ODD.exec(after)
      if (piped) {
        text = label(piped[1])
        after = after.slice(piped[0].length)
      }
      const stroke = found[2]
      const right = group(after)
      if (!right) return null
      for (const from of left.ids) {
        for (const to of right.ids) {
          edges.push({
            from, to, text,
            line: stroke.startsWith('=') ? 'thick' : stroke.startsWith('-.') ? 'dotted' : 'solid',
            end: (named ? named[5] : plain![3]) === '>',
            start: !!found[1],
          })
        }
      }
      if (edges.length > ITEMS_MAX) return null
      left = right
    }
  }
  return nodes.size && nodes.size <= NODES_MAX && edges.length <= ITEMS_MAX ? { kind: 'flow', direction, nodes: [...nodes.values()], edges } : null
}

/** Statements of a line, split at ";" outside quotes ("#quot;" keeps its own). */
function splitStatements(text: string): string[] {
  return (text.match(/(?:"[^"]*"|#\w+;|&\w+;|[^;"])+/g) ?? []).map((s) => s.trim())
}

/* ---------- sequence ---------- */

const ARROWS: [string, boolean, 'arrow' | 'open' | 'cross' | 'none'][] = [
  ['<<-->>', true, 'arrow'], ['<<->>', false, 'arrow'], ['-->>', true, 'arrow'], ['->>', false, 'arrow'], ['--x', true, 'cross'], ['-x', false, 'cross'],
  ['--)', true, 'open'], ['-)', false, 'open'], ['-->', true, 'none'], ['->', false, 'none'],
]

function parseSequence(lines: string[]): Sequence | null {
  const people = new Map<string, { id: string; name: string }>()
  const items: SequenceItem[] = []
  let title = '', depth = 0
  const person = (raw: string) => {
    const id = raw.trim()
    if (!people.has(id)) people.set(id, { id, name: label(id) })
    return id
  }
  for (const text of lines) {
    let m: RegExpExecArray | null
    if (/^(autonumber|activate|deactivate|links?|accTitle|accDescr)\b/.test(text)) continue
    if ((m = /^title:?\s+(.+)$/i.exec(text))) title = label(m[1])
    else if ((m = /^(?:create\s+)?(?:participant|actor)\s+(.+?)(?:\s+as\s+(.+))?$/i.exec(text))) people.set(m[1].trim(), { id: m[1].trim(), name: label(m[2] ?? m[1]) })
    else if ((m = /^note\s+(over|left of|right of)\s+([^:]+):\s*(.*)$/i.exec(text))) {
      const over = m[2].split(',').map(person)
      items.push({ kind: 'note', over, side: m[1].toLowerCase().split(' ')[0] as 'over' | 'left' | 'right', text: label(m[3]) })
    } else if ((m = /^(loop|alt|opt|par|critical|break)\b\s*(.*)$/i.exec(text))) {
      depth++
      items.push({ kind: 'open', word: m[1].toLowerCase(), text: label(m[2]) })
    } else if ((m = /^(?:else|and|option)\b\s*(.*)$/i.exec(text)) && depth) items.push({ kind: 'split', text: label(m[1]) })
    else if (/^end$/i.test(text)) {
      if (--depth < 0) return null
      items.push({ kind: 'close' })
    } else {
      const colon = text.indexOf(':')
      const call = colon < 0 ? text : text.slice(0, colon)
      const arrow = ARROWS.find(([sign]) => call.includes(sign))
      if (!arrow) return null
      const [sign, dotted, head] = arrow
      const at = call.indexOf(sign)
      const from = call.slice(0, at).trim(), to = call.slice(at + sign.length).replace(/^\s*[+-]/, '').trim()
      if (!from || !to) return null
      items.push({ kind: 'message', from: person(from), to: person(to), text: colon < 0 ? '' : label(text.slice(colon + 1)), dotted, head })
    }
  }
  return depth === 0 && people.size && people.size <= 12 && items.length && items.length <= ITEMS_MAX ? { kind: 'sequence', title, people: [...people.values()], items } : null
}
