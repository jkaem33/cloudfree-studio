/**
 * Chat as Markdown: for "Als Markdown laden" and "Ganzen Chat kopieren". Same shape as the
 * server's chat_markdown in the export ZIP (title, then "## Du" / "## Qwen" per message).
 * Thinking stays out; it is Qwen's scratch work, not part of the conversation.
 */

import { passagePlace } from './wissenLinks'

export interface ExportMessage {
  role: 'user' | 'assistant'
  content: string
  created_at?: string
  interrupted?: boolean
  stats?: { finish_reason?: string } | null
  documents?: { name: string; kind: string; pages_total: number | null }[]
  /** Only the names: the images themselves stay in daten/chatbilder. */
  images?: { name: string }[]
  /** Passages from your folders ([W1] … in the answer). */
  wissen?: { n: number; rel: string; seite?: number | null; zeile?: number | null }[]
}

/** "Mietvertrag.pdf (12 Seiten)", like the server's export. */
function docLabel(d: { name: string; kind: string; pages_total: number | null }): string {
  return d.kind === 'pdf' && d.pages_total ? `${d.name} (${d.pages_total} ${d.pages_total === 1 ? 'Seite' : 'Seiten'})` : d.name
}

export interface ExportMeta {
  summary?: string | null
  summary_of?: { title: string } | null
  persona?: string | null
}

function stamp(iso?: string): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  return d.toLocaleString('de-DE', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' })
}

export function chatToMarkdown(title: string, messages: ExportMessage[], meta: ExportMeta = {}): string {
  const lines: string[] = [`# ${title.trim() || 'Chat'}`, '']
  if (meta.persona) lines.push(`_Persona: ${meta.persona}_`, '')
  if (meta.summary) {
    lines.push(`> Fortsetzung von „${meta.summary_of?.title ?? 'einem früheren Chat'}“. Zusammenfassung:`, '>')
    for (const l of meta.summary.trim().split('\n')) lines.push(l ? `> ${l}` : '>')
    lines.push('')
  }
  for (const m of messages) {
    if (m.role !== 'user' && m.role !== 'assistant') continue
    const text = (m.content ?? '').trimEnd()
    if (!text) continue
    const when = stamp(m.created_at)
    lines.push(`## ${m.role === 'user' ? 'Du' : 'Qwen'}${when ? ` · ${when}` : ''}`, '')
    if (m.documents?.length) lines.push(`_Angehängt: ${m.documents.map(docLabel).join(', ')}_`, '')
    if (m.images?.length) lines.push(`_${m.images.length === 1 ? 'Bild' : 'Bilder'}: ${m.images.map((im) => im.name).join(', ')}_`, '')
    if (m.wissen?.length) lines.push(`_Fundstellen: ${m.wissen.map((p) => `W${p.n} ${p.rel}${passagePlace(p) ? `, ${passagePlace(p)}` : ''}`).join('; ')}_`, '')
    lines.push(text)
    if (m.interrupted) lines.push('', '_(Abgebrochen)_')
    else if (m.stats?.finish_reason === 'length') lines.push('', '_(Antwort gekürzt)_')
    lines.push('')
  }
  return lines.join('\n').trimEnd() + '\n'
}

/** File name for the download: the title without characters macOS or the browser dislike. */
export function markdownFileName(title: string, now = new Date()): string {
  const base =
    title
      .replace(/[\\/:*?"<>|]+/g, ' ')
      .replace(/\s+/g, ' ')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 80) || 'Chat'
  const day = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
  return `${base} (${day}).md`
}

export function downloadText(name: string, text: string, type = 'text/markdown;charset=utf-8'): void {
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

// ---- "Merk dir das" --------------------------------------------------------------------

const REMEMBER_RE = /^\s*(?:bitte\s+|und\s+)?merk(?:e)?\s+dir(?:\s+bitte)?(?:\s*(?:,|:|–|-)\s*|\s+)(?:(?:dass|das|folgendes)\b\s*(?:,|:|–|-)?\s*)?/i

/**
 * "Merk dir, dass ich in Hamburg wohne" → "Ich wohne in Hamburg"-ish draft for a note.
 * Returns null when the message is not a request to remember something.
 */
export function rememberDraft(text: string): string | null {
  const m = REMEMBER_RE.exec(text)
  if (!m) return null
  const dass = /\bdass\s*(?:,|:|–|-)?\s*$/i.test(m[0])
  let rest = text.slice(m[0].length).trim()
  rest = rest.replace(/^(?:bitte\s+)/i, '').replace(/[.!]+$/, '').trim()
  if (!rest) return null
  if (dass) {
    // „…, dass ich in Hamburg wohne“ → „Ich wohne in Hamburg“: Verb vom Ende nach vorn.
    // Nur bei einfachen Sätzen; sonst bleibt der Nebensatz stehen und du prüfst ihn selbst.
    const words = rest.split(/\s+/)
    const verb = words[words.length - 1]
    if (
      words.length >= 3 &&
      /^(ich|wir)$/i.test(words[0]) &&
      /^[a-zäöüß]+$/.test(verb) &&
      !/[,;]|\s(?:und|oder|aber|weil|wenn|dass|sowie)\s/i.test(rest) &&
      !isSeparableVerb(verb)
    ) {
      rest = [words[0], verb, ...words.slice(1, -1)].join(' ')
    } else {
      rest = `Dass ${rest}`
    }
  }
  return clip(rest.charAt(0).toUpperCase() + rest.slice(1))
}

// trennbare Vorsilben: „aufstehe“ hieße vorn „stehe … auf“; das rät Studio nicht
const SEPARABLE = /^(?:ab|an|auf|aus|bei|dabei|ein|fest|fort|her|herein|heraus|hin|los|mit|nach|vor|vorbei|weg|weiter|zu|zurück|zusammen|um|teil|statt)(?=[a-zäöüß]{3,})/

function isSeparableVerb(word: string): boolean {
  return SEPARABLE.test(word.toLowerCase())
}

/** Notizen dürfen höchstens 500 Zeichen lang sein (Server). */
export const NOTE_MAX = 500

function clip(text: string): string {
  if (text.length <= NOTE_MAX) return text
  const cut = text.slice(0, NOTE_MAX - 1)
  const space = cut.lastIndexOf(' ')
  return `${(space > NOTE_MAX * 0.6 ? cut.slice(0, space) : cut).trimEnd()}…`
}

/** Entwurf für „Als Notiz merken“ an einer eigenen Nachricht: eine Zeile, höchstens 500 Zeichen. */
export function noteDraftFrom(content: string): string {
  return clip(content.replace(/\s+/g, ' ').trim())
}

/** "12k" for 12 345 tokens; under 1000 the exact number. */
export function tokensShort(n: number): string {
  if (n < 1000) return String(n)
  const k = n / 1024
  return `${k >= 10 ? Math.round(k) : Math.round(k * 10) / 10}k`.replace('.', ',')
}
