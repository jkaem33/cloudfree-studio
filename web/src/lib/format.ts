import type { Job, Preset, Status, StudioImage } from '../api/types'

const nf1 = new Intl.NumberFormat('de-DE', { maximumFractionDigits: 1, minimumFractionDigits: 1 })
const nf0 = new Intl.NumberFormat('de-DE', { maximumFractionDigits: 0 })
const timeFmt = new Intl.DateTimeFormat('de-DE', { hour: '2-digit', minute: '2-digit' })
const dayFmt = new Intl.DateTimeFormat('de-DE', { day: 'numeric', month: 'short' })
const dayYearFmt = new Intl.DateTimeFormat('de-DE', { day: 'numeric', month: 'short', year: 'numeric' })
const fullFmt = new Intl.DateTimeFormat('de-DE', {
  day: 'numeric',
  month: 'long',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})

export const PRESET_LABEL: Record<Preset, string> = { entwurf: 'Entwurf', final: 'Final' }
export const PRESET_STEPS: Record<Preset, number> = { entwurf: 8, final: 40 }
/** The image model behind each preset (measured choice, see PRODUCT.md). */
export const MODEL_LABEL: Record<Preset, string> = { entwurf: 'Qwen Image 2.1 Turbo', final: 'Qwen Image 2.1' }

/**
 * Measured with the Draw Things Engine on 2026-12-16 at 1216×896 (README), the same seeds the
 * server starts its timing table with. Used only when the server reports no learned value.
 */
const BASE_SECONDS: Record<Preset, number> = { entwurf: 45, final: 257 }
const BASE_PIXELS = 1216 * 896

export const SIZES = [
  { w: 1216, h: 896, label: 'Quer' },
  { w: 896, h: 1216, label: 'Hoch' },
  { w: 1024, h: 1024, label: 'Quadrat' },
  { w: 1344, h: 768, label: 'Breit' },
  { w: 768, h: 1344, label: 'Story' },
] as const

export function parseDate(s: string | null | undefined): Date | null {
  if (!s) return null
  const d = new Date(s)
  return Number.isNaN(d.getTime()) ? null : d
}

function sameDay(a: Date, b: Date) {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate()
}

/** "Heute, 14:12" · "Gestern" · "12. Dez." */
export function chatDate(s: string | null | undefined, now = new Date()): string {
  const d = parseDate(s)
  if (!d) return ''
  if (sameDay(d, now)) return `Heute, ${timeFmt.format(d)}`
  const y = new Date(now)
  y.setDate(now.getDate() - 1)
  if (sameDay(d, y)) return 'Gestern'
  return d.getFullYear() === now.getFullYear() ? dayFmt.format(d) : dayYearFmt.format(d)
}

export function fullDate(s: string | null | undefined): string {
  const d = parseDate(s)
  return d ? fullFmt.format(d) : '–'
}

/** Remaining time as clock: "1:42", "12:05" */
export function clock(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  const m = Math.floor(s / 60)
  return `${m}:${String(s % 60).padStart(2, '0')}`
}

/** Rough duration: "45 s", "4 min", "1 h 5 min" */
export function approx(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  if (s < 90) return `${s} s`
  const m = Math.round(s / 60)
  if (m < 60) return `${m} min`
  return `${Math.floor(m / 60)} h ${m % 60} min`
}

/** Exact duration: "44,8 s", "3 min 59 s" */
export function duration(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return '–'
  if (seconds < 60) return `${nf1.format(seconds)} s`
  const m = Math.floor(seconds / 60)
  const s = Math.round(seconds % 60)
  return s ? `${m} min ${s} s` : `${m} min`
}

export function decimal(n: number) {
  return nf1.format(n)
}
export function integer(n: number) {
  return nf0.format(n)
}

export function sizeLabel(w: number, h: number): string {
  return `${w} × ${h}`
}

/** Expected seconds for a preset and size: learned value from the server if given, else the measured base. */
export function expectedSeconds(preset: Preset, w: number, h: number, status?: Status | null): number {
  const base = status?.estimates?.[preset] ?? BASE_SECONDS[preset]
  return base * ((w * h) / BASE_PIXELS)
}

export function shortPrompt(prompt: string, max = 60): string {
  const p = prompt.trim().replace(/\s+/g, ' ')
  return p.length > max ? `${p.slice(0, max - 1).trimEnd()}…` : p
}

export type ProgressKind = 'unloading' | 'loading-model' | 'steps' | 'saving' | 'estimate'

export interface JobProgress {
  kind: ProgressKind
  /** 0…1. Real when kind is 'steps' or 'saving', an estimate when 'estimate'. */
  progress: number
  /** Current step; null while nothing is sampled yet. */
  step: number | null
  steps: number
  /** Seconds left, counted down from the last update; null when unknown. */
  remaining: number | null
  /** true when the numbers are an estimate and not real engine steps. */
  estimated: boolean
  overdue: boolean
}

/**
 * Progress of a running job. Real engine steps win (job.step, job.progress, job.phase).
 * Without them (older server) the estimate from timing.json is anchored on the last update,
 * so client and server clocks never need to agree.
 */
export function jobProgress(job: Job, receivedAt: number, now: number): JobProgress {
  const steps = job.steps ?? PRESET_STEPS[job.preset]
  const sinceUpdate = Math.max(0, (now - receivedAt) / 1000)
  // whole seconds, so every place that shows this job counts down in step
  const left = job.remaining_seconds != null ? Math.max(0, job.remaining_seconds - Math.floor(sinceUpdate)) : null

  // the text model is being unloaded before the image engine starts
  if (job.state === 'laedt_modell') {
    return { kind: 'unloading', progress: 0, step: null, steps, remaining: left, estimated: true, overdue: false }
  }
  if (job.phase === 'laedt_modell') {
    return { kind: 'loading-model', progress: 0, step: null, steps, remaining: left, estimated: true, overdue: false }
  }
  if (job.phase === 'speichert') {
    return { kind: 'saving', progress: 1, step: steps, steps, remaining: 0, estimated: false, overdue: false }
  }
  if (job.step != null) {
    const step = Math.min(steps, Math.max(0, job.step))
    const progress = Math.min(1, Math.max(0, job.progress ?? step / steps))
    return {
      kind: 'steps',
      progress,
      step,
      steps,
      remaining: left,
      estimated: job.estimated === true,
      // the countdown ran out between two server updates: never show "noch 0:00"
      overdue: left === 0 && progress < 1,
    }
  }

  const expected = job.expected_seconds ?? expectedSeconds(job.preset, job.width, job.height)
  let base = job.progress ?? null
  if (base == null) {
    const started = parseDate(job.started_at)
    base = started ? Math.max(0, (receivedAt - started.getTime()) / 1000 / expected) : 0
  }
  const raw = base + sinceUpdate / expected
  const progress = Math.min(0.99, Math.max(0, raw))
  const remaining = left ?? Math.max(0, expected * (1 - raw))
  const step = Math.min(steps, Math.max(1, Math.ceil(progress * steps)))
  return { kind: 'estimate', progress, step, steps, remaining, estimated: true, overdue: raw >= 1 }
}

/** One line for a running job: "Schritt 5 von 8", "Modell wird geladen …". */
export function progressLine(p: JobProgress): string {
  switch (p.kind) {
    case 'unloading':
      return 'Qwen wird aus dem Speicher entladen …'
    case 'loading-model':
      return 'Modell wird geladen …'
    case 'saving':
      return 'Wird gespeichert …'
    case 'steps':
      return p.step ? `Schritt ${p.step} von ${p.steps}` : 'Startet …'
    default:
      return `Schritt ~${p.step} von ${p.steps}`
  }
}

/** Remaining time for a running job: "noch 0:32", "noch ~1:42". */
export function remainingLine(p: JobProgress): string | null {
  if (p.kind === 'saving') return null
  if (p.kind === 'steps' && p.remaining === 0) return 'gleich fertig'
  if (p.overdue) return 'dauert länger als geschätzt'
  if (p.remaining == null) return null
  return p.estimated ? `noch ~${clock(p.remaining)}` : `noch ${clock(p.remaining)}`
}

export type GalleryFilter = 'alle' | Preset

export function filterImages(images: StudioImage[], f: GalleryFilter) {
  return f === 'alle' ? images : images.filter((i) => i.preset === f)
}

export function isActive(job: Job) {
  return job.state === 'wartet' || job.state === 'laedt_modell' || job.state === 'druckt'
}

export function randomSeed(): number {
  const a = new Uint32Array(1)
  crypto.getRandomValues(a)
  return a[0]
}

/** "Qwen3.6 wird geladen · 23 s (beim ersten Laden bis ~1 min)" – chat and prompt helper. */
export function loadingText(seconds: number): string {
  return `Qwen3.6 wird geladen · ${seconds} s (beim ersten Laden bis ~1 min)`
}

/** Compact step line for tight rows: "5/8", "lädt", "speichert". */
export function stepShort(p: JobProgress): string {
  switch (p.kind) {
    case 'unloading':
      return 'Qwen entlädt'
    case 'loading-model':
      return 'lädt Modell'
    case 'saving':
      return 'speichert'
    case 'steps':
      return p.step ? `${p.step}/${p.steps}` : 'startet'
    default:
      return `~${p.step}/${p.steps}`
  }
}

/* ---------- image engine ---------- */

/** Studio's one image engine (draw-things-cli). */
export const ENGINE_NAME = 'Draw Things Engine'

/** Name of the running engine: the server's label, else the known name. */
export function engineName(e: { label?: string | null } | null | undefined): string {
  return e?.label?.trim() || ENGINE_NAME
}

/**
 * Engine id or stored label of a job or image to a display label. Older images say
 * "Bild-Engine v26.1128.0"; an engine Studio no longer knows keeps its stored label as given.
 */
export function engineLabel(engine: string | null | undefined, label?: string | null): string | null {
  // "drawthings", "Draw Things Engine", and from before engine ids existed "Bild-Engine vX"
  if ([engine, label].some((v) => v && /^bild-engine|draw.?things/i.test(v))) return ENGINE_NAME
  return label?.trim() || engine || null
}

/**
 * The engine's own problem text without the generic headline: the server starts it with
 * "Bild-Engine nicht bereit – ", while the UI already names the engine above it.
 * Missing models only when there is no text, because the text already names them.
 */
export function engineProblem(e: { detail: string | null; models_missing: string[] } | null | undefined): string | null {
  if (!e) return null
  const text = (e.detail ?? '').replace(/^\s*(Bild-Engine|Draw Things Engine)\s+nicht bereit\s*[–—:-]\s*/i, '').trim()
  if (text) return text
  if (e.models_missing.length) return `Fehlt: ${e.models_missing.join(', ')}`
  return null
}

/* ---------- chat list groups ---------- */

/** Sentence-case group for the chat list: Heute, Gestern, Diese Woche, Älter. */
export function chatGroup(s: string | null | undefined, now = new Date()): string {
  const d = parseDate(s)
  if (!d) return 'Älter'
  const startOfDay = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime()
  const days = Math.round((startOfDay(now) - startOfDay(d)) / 86400000)
  if (days <= 0) return 'Heute'
  if (days === 1) return 'Gestern'
  if (days < 7) return 'Diese Woche'
  return 'Älter'
}

export const CHAT_GROUPS = ['Heute', 'Gestern', 'Diese Woche', 'Älter'] as const

/** Sort key for "newest first" that survives a hand-edited or old date ("gestern"): those sink. */
export function dateValue(s: string | null | undefined): number {
  return parseDate(s)?.getTime() ?? 0
}
