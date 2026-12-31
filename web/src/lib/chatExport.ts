/**
 * Chat as Markdown: for "Als Markdown laden" and "Ganzen Chat kopieren". Same shape as the
 * server's chat_markdown in the export ZIP (title, then "## You" / "## <model>" per message; older
 * answers without a stored model: "## Answer"). The server's chat_import.py reads the file back:
 * its headings with their time are what separates the messages.
 * Thinking stays out; it is the model's scratch work, not part of the conversation.
 */

import { plainChoices } from './choice'
import { passagePlace } from './knowledgeLinks'
import { dateFormat, formatNumber, t } from '../i18n'

export interface ExportMessage {
  role: 'user' | 'assistant'
  content: string
  created_at?: string
  interrupted?: boolean
  stats?: { finish_reason?: string; model?: string } | null
  documents?: { name: string; kind: string; pages_total: number | null }[]
  /** Only the names: the images themselves stay in data/chat-images (legacy: daten/chatbilder). */
  images?: { name: string }[]
  /** Earlier chats chosen with @. */
  chat_sources?: { title: string }[]
  /** Passages from your folders ([W1] … in the answer). */
  wissen?: { n: number; rel: string; seite?: number | null; zeile?: number | null }[]
}

/** "Lease.pdf (12 pages)" (German "Mietvertrag.pdf (12 Seiten)"), like the server's export. */
function docLabel(d: { name: string; kind: string; pages_total: number | null }): string {
  if (d.kind === 'pptx' && d.pages_total) return `${d.name} (${t('share.slides.count', { count: d.pages_total })})`
  return d.kind === 'pdf' && d.pages_total ? t('shell.export.pages', { name: d.name, count: d.pages_total }) : d.name
}

export interface ExportMeta {
  summary?: string | null
  summary_of?: { title: string } | null
  persona?: string | null
}

/** "31.12.2026, 14:24", in English "Dec 31, 2026, 2:24 PM": like the server's `time_text`. */
function stamp(iso?: string): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  return dateFormat({ dateStyle: 'medium', timeStyle: 'short' }).format(d).replace(/\u202f/g, ' ')
}

export function chatToMarkdown(title: string, messages: ExportMessage[], meta: ExportMeta = {}): string {
  const lines: string[] = [`# ${title.trim() || 'Chat'}`, '']
  if (meta.persona) lines.push(`_${t('shell.export.persona', { name: meta.persona })}_`, '')
  if (meta.summary) {
    const origin = meta.summary_of?.title
    lines.push(`> ${origin ? t('shell.export.continued', { title: origin }) : t('shell.export.continuedUnknown')}`, '>')
    for (const l of meta.summary.trim().split('\n')) lines.push(l ? `> ${l}` : '>')
    lines.push('')
  }
  for (const m of messages) {
    if (m.role !== 'user' && m.role !== 'assistant') continue
    const text = plainChoices((m.content ?? '').trimEnd(), m.role === 'assistant')
    if (!text && !m.documents?.length && !m.images?.length) continue
    const when = stamp(m.created_at)
    lines.push(`## ${m.role === 'user' ? t('shell.export.you') : m.stats?.model || t('chat.answer.heading')}${when ? ` · ${when}` : ''}`, '')
    if (m.documents?.length) lines.push(`_${t('shell.export.attached', { list: m.documents.map(docLabel).join(', ') })}_`, '')
    if (m.images?.length)
      lines.push(`_${t('shell.export.images', { count: m.images.length, list: m.images.map((im) => im.name).join(', ') })}_`, '')
    if (m.chat_sources?.length) lines.push(`_${t('sources.export.chats', { list: m.chat_sources.map((c) => c.title).join('; ') })}_`, '')
    if (m.wissen?.length)
      lines.push(
        `_${t('shell.export.sources', { list: m.wissen.map((p) => `W${p.n} ${p.rel}${passagePlace(p) ? `, ${passagePlace(p)}` : ''}`).join('; ') })}_`,
        '',
      )
    if (text) lines.push(text, '')
    if (m.interrupted) lines.push(`_${t('shell.export.stopped')}_`, '')
    else if (m.stats?.finish_reason === 'length') lines.push(`_${t('shell.export.truncated')}_`, '')
  }
  return lines.join('\n').trimEnd() + '\n'
}

/** File name for the download: the title without characters macOS or the browser dislike. */
export function markdownFileName(title: string, now = new Date()): string {
  const clean = title
    .replace(/[\\/:*?"<>|]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
  const cut = clean.length > 80 ? clean.slice(0, 80).replace(/\s\S*$/, '') : clean // not in the middle of a word
  const base = cut.replace(/[ .…,;–-]+$/, '') || 'Chat'
  const day = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
  return `${base} (${day}).md`
}

export function downloadText(name: string, text: BlobPart, type = 'text/markdown;charset=utf-8'): void {
  const url = URL.createObjectURL(new Blob([text], { type }))
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.rel = 'noopener'
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

/**
 * Download a server file through a real link with `download` (like the ZIP export): the
 * browser saves it under the server's file name, the Mac app opens its save panel.
 */
export function downloadLink(href: string): void {
  const a = document.createElement('a')
  a.href = href
  a.download = ''
  a.rel = 'noopener'
  document.body.appendChild(a)
  a.click()
  a.remove()
}

// ---- "Remember this" ("Merk dir das") -------------------------------------------------

const REMEMBER_RE = /^\s*(?:bitte\s+|und\s+)?merk(?:e)?\s+dir(?:\s+bitte)?(?:\s*(?:,|:|–|-)\s*|\s+)(?:(?:dass|das|folgendes)\b\s*(?:,|:|–|-)?\s*)?/i

/** English: "Remember that I live in Hamburg", "Please remember: …", "Remember this: …". */
const REMEMBER_EN_RE = /^\s*(?:please\s+|and\s+)?remember(?:\s+please)?(?:\s+(?:that|this)\b\s*(?:,|:|–|-)?|\s*(?:,|:|–|-))\s*/i

/** Without the dots at its end. A pattern would try each run of dots in the text, and each part of it. */
function withoutDots(text: string): string {
  let end = text.length
  while (end && '.!'.includes(text[end - 1])) end--
  return text.slice(0, end)
}

/**
 * "Merk dir, dass ich in Hamburg wohne" → "Ich wohne in Hamburg", the draft for a note;
 * "Remember that I live in Hamburg" → "I live in Hamburg".
 * Returns null when the message is not a request to remember something.
 */
export function rememberDraft(text: string): string | null {
  const en = REMEMBER_EN_RE.exec(text)
  if (en) {
    const rest = withoutDots(text.slice(en[0].length).replace(/^(?:please\s+)/i, '')).trim()
    return rest ? clip(rest.charAt(0).toUpperCase() + rest.slice(1)) : null
  }
  const m = REMEMBER_RE.exec(text)
  if (!m) return null
  const dass = /\bdass\s*(?:,|:|–|-)?\s*$/i.test(m[0])
  let rest = text.slice(m[0].length).trim()
  rest = withoutDots(rest.replace(/^(?:bitte\s+)/i, '')).trim()
  if (!rest) return null
  // half a sentence ("dass ich …", "wo ich …") is no note: a whole one, or the person's own words behind words that make it whole
  if (dass) rest = mainClause(rest) ?? `Denk daran, dass ${rest}`
  else if (/^(?:wo|wie|was|wann|wer|warum|wohin|woher|welche[rsnm]?|ob)\s/i.test(rest)) rest = `Denk daran, ${rest.charAt(0).toLowerCase()}${rest.slice(1)}`
  return clip(rest.charAt(0).toUpperCase() + rest.slice(1))
}

// Forms at the end of a clause that do not end like the others of "ich", "wir" and "meine Tochter"
const VERBS = {
  ich: /(?:e|^(?:bin|kann|muss|darf|will|soll|mag|weiß|war|hab))$/,
  wir: /(?:n|^sind)$/,
  one: /(?:t|^(?:kann|muss|darf|will|soll|mag|weiß|war|hatte))$/,
}
// "aufstehe" stands apart in a main clause ("stehe … auf"). Only these: "antworte" and "umarme" stay whole
const SEPARABLE = /^(ab|an|auf|aus|bei|ein|fest|fort|her|hin|los|mit|nach|teil|vor|weg|weiter|zu|zurück|zusammen|um)(?=((?:arbeite|bau|bereit|bild|biet|bleib|bring|denk|ess|fahr|fang|führ|geb|geh|halt|hol|hör|kauf|kenn|komm|lad|lass|lauf|leg|lehn|les|mach|meld|nehm|nutz|pack|pass|probier|räum|richt|ruf|ruh|sag|schalt|schau|schlaf|schließ|schreib|seh|setz|sprech|spiel|steh|steig|stell|such|teil|trag|treff|trink|wach|wasch|werf|zahl|zieh)(?:e|en|t)$))/
const PREFIX = /^(?:ab|an|auf|aus|bei|dabei|ein|fest|fort|gut|her|herein|heraus|hin|los|mit|nach|vor|vorbei|weg|weiter|zu|zurück|zusammen|um|teil|statt)(?=[a-zäöüß]{3,})/
const ARTICLE = /^(?:(?:k|m|d|s)?ein|unser|der|die|das|den|dem|dies|jede|viel|alle|zwei|drei)[a-zäöüß]*$/

/**
 * "ich Vegetarier bin und in Köln wohne" → "ich bin Vegetarier und wohne in Köln": in each part the verb moves from the
 * end to behind the subject. Null when a part does not look like one of the few forms this knows: a wrong guess would
 * put words into the person's mouth.
 */
function mainClause(clause: string): string | null {
  if (/[;:()"„“]|\b(?:weil|wenn|dass|ob|falls|damit|obwohl|sobald|bevor|nachdem)\b/i.test(clause)) return null
  const said = clause.split(/(,?\s+(?:und|aber|oder|sowie)\s+)/)
  const out: string[] = []
  let words: string[] = []
  let verbs: RegExp | null = null
  for (let i = 0; i < said.length; i += 2) {
    if (said[i].includes(',')) return null
    words.push(...said[i].trim().split(/\s+/))
    const verb = words[words.length - 1]
    // "Hunde und Katzen mag": the first part has no verb of its own
    const own = subject(words)
    const forms: RegExp | null = own ? own.verbs : verbs
    const next = said[i + 2]?.trim().split(/\s+/) ?? []
    if (!forms || !words[0]) return null
    if (!forms.test(verb) || !/^[a-zäöüß]+$/.test(verb)) {
      if (!next.length || said[i + 1].includes(',')) return null
      words.push(said[i + 1].trim())
      continue
    }
    // "gern alte und neue Filme mag": "alte" looks like a verb, but the word after "und" shows that it is none
    if (/^[a-zäöüß]+e[nmrs]?$/.test(next[0] ?? '') && /^[A-ZÄÖÜ]/.test(next[1] ?? '') && !ARTICLE.test(next[0])) return null
    const apart = SEPARABLE.exec(verb)
    if (!apart && PREFIX.test(verb) && !/^(?:antwort|umarm|beicht|einig|angl|abonn)/.test(verb)) return null
    const before = words.slice(0, own?.words ?? 0)
    out.push([...before, apart ? apart[2] : verb, ...words.slice(before.length, -1), ...(apart ? [apart[1]] : [])].join(' '))
    if (next.length) out.push(said[i + 1])
    verbs = forms
    words = []
  }
  return out.join('')
}

/** Who a part is about, with the verb forms that go with it; null if it says nobody or if where the name ends is not clear. */
function subject(words: string[]): { words: number; verbs: RegExp } | null {
  if (/^ich$/i.test(words[0])) return { words: 1, verbs: VERBS.ich }
  if (/^wir$/i.test(words[0])) return { words: 1, verbs: VERBS.wir }
  if (!/^(?:mein|unser)e?$/i.test(words[0]) || !/^[A-ZÄÖÜ]/.test(words[1] ?? '')) return null
  // "meine Schwester Anna in Köln wohnt": Anna belongs to the subject; "meine Tochter Ida heißt": Ida does not
  const rest = words.slice(2, -1)
  return rest.length > 1 && /^[A-ZÄÖÜ]/.test(rest[0]) && words[words.length - 1] !== 'heißt' ? null : { words: 2, verbs: VERBS.one }
}

/** Notes may be at most 500 characters long (server limit). */
export const NOTE_MAX = 500

function clip(text: string): string {
  if (text.length <= NOTE_MAX) return text
  const cut = text.slice(0, NOTE_MAX - 1)
  const space = cut.lastIndexOf(' ')
  return `${(space > NOTE_MAX * 0.6 ? cut.slice(0, space) : cut).trimEnd()}…`
}

/** Draft for "Remember as a note" on an own message: one line, at most 500 characters. */
export function noteDraftFrom(content: string): string {
  return clip(content.replace(/\s+/g, ' ').trim())
}

/** "12k" for 12 345 tokens, "3.4k" / "3,4k" (decimal mark of the UI language); under 1000 the exact number. */
export function tokensShort(n: number): string {
  if (n < 1000) return String(n)
  const k = n / 1024
  return `${formatNumber(k >= 10 ? Math.round(k) : Math.round(k * 10) / 10, { maximumFractionDigits: 1, useGrouping: false })}k`
}
