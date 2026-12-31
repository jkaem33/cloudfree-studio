import type { EstimateKind, Figur, Job, JobArt, Status, StudioImage } from '../api/types'
import { dateFormat, formatList, getLang, numberFormat, t, type MessageKey } from '../i18n'

/*
 * Every text and number here follows the active UI language (src/i18n) at call time.
 * A component that shows these values re-renders on a language switch when it calls
 * useT() or useLang() (or sits below one that does).
 */
const nf1 = () => numberFormat({ maximumFractionDigits: 1, minimumFractionDigits: 1 })
const nf0 = () => numberFormat({ maximumFractionDigits: 0 })
const nf2 = () => numberFormat({ minimumFractionDigits: 1, maximumFractionDigits: 2 })
/**
 * Hour style per language: English reads "7:31 PM" (not "07:31 PM"), German keeps "07:31".
 * Use with dateFormat({ hour: hourStyle(), minute: '2-digit' }).
 */
export const hourStyle = (): '2-digit' | 'numeric' => (getLang() === 'de' ? '2-digit' : 'numeric')
const timeFmt = () => dateFormat({ hour: hourStyle(), minute: '2-digit' })
const dayFmt = () => dateFormat({ day: 'numeric', month: 'short' })
const dayYearFmt = () => dateFormat({ day: 'numeric', month: 'short', year: 'numeric' })
const fullFmt = () =>
  dateFormat({
    day: 'numeric',
    month: 'long',
    year: 'numeric',
    hour: hourStyle(),
    minute: '2-digit',
  })

/** Steps of an image from text when the job or image does not say (the preset's own number). */
export const DEFAULT_STEPS = 8
/** The image model (measured choice, see PRODUCT.md). */
export const IMAGE_MODEL = 'Qwen Image 2.1 Turbo'
/** The model of an image: as stored with it. Old images without one came from the full model when their preset is "final". */
export const modelOf = (img: Pick<StudioImage, 'model_name' | 'preset'>): string =>
  img.model_name || (img.preset === 'final' ? 'Qwen Image 2.1' : IMAGE_MODEL)

/**
 * Measured with the Draw Things Engine on 2026-12-16 at 1216×896 (docs/MANUAL.md), the same value the
 * server starts its timing table with. Used only when the server reports no learned value.
 */
const BASE_SECONDS = 45
const BASE_PIXELS = 1216 * 896

/** A size whose `label` is translated when read ("Landscape" / "Quer"). */
function named<K extends string>(key: K, w: number, h: number, labelKey: MessageKey) {
  return {
    key,
    w,
    h,
    get label(): string {
      return t(labelKey)
    },
  } as const
}
/** A size labelled by its ratio ("4:5"), the same in every language. */
function ratio<K extends string>(key: K, w: number, h: number, label: string) {
  return { key, w, h, label } as const
}

/** Offered sizes. `key` is stored in settings and data and never changes; `label` follows the UI language. */
export const SIZES = [
  named('quer', 1216, 896, 'format.size.quer'),
  named('hoch', 896, 1216, 'format.size.hoch'),
  named('quadrat', 1024, 1024, 'format.size.quadrat'),
  named('breit', 1344, 768, 'format.size.breit'),
  named('story', 768, 1344, 'format.size.story'),
  ratio('vier-fuenf', 960, 1216, '4:5'),
  ratio('drei-zwei', 1344, 896, '3:2'),
  ratio('zwei-drei', 896, 1344, '2:3'),
  ratio('kino', 1664, 704, '21:9'),
  named('iphone', 704, 1536, 'format.size.iphone'),
] as const

/** Size of a format key from the settings ("hoch"), or null for an unknown key. */
export function sizeByKey(key: string | null | undefined) {
  return SIZES.find((s) => s.key === key) ?? null
}

/** Label of a size ("Landscape", "21:9"), or "1216 × 896" for one Studio does not offer (upscaled). */
export function sizeName(w: number, h: number): string {
  return SIZES.find((s) => s.w === w && s.h === h)?.label ?? `${w} × ${h}`
}

/** The offered size whose shape comes closest to a picture or photo. */
export function nearestSize(w: number, h: number) {
  const off = (s: { w: number; h: number }) => Math.abs(Math.log((s.w * h) / (s.h * w)))
  return SIZES.reduce((best, s) => (off(s) < off(best) ? s : best))
}

/** The part of a photo that a picture of this size shows: the middle, as shares of its width and height (server: `fit_cover`). */
export function shownPart(photo: { width: number; height: number }, w: number, h: number) {
  const wider = (photo.width * h) / (photo.height * w)
  return { width: Math.min(1, 1 / wider), height: Math.min(1, wider) }
}

/* ---------- image kinds (LABOR.md 16.12.2026) ---------- */

/** Own photo as starting picture: strength range (1.0 = Qwen takes it as a template). */
export const VORLAGE = { strength: 0.8, min: 0.3, max: 1 } as const

/** Measured guide values at 1216×896 for runs with an input picture (server: RUN_KIND_SECONDS). */
const KIND_SECONDS: Record<EstimateKind, number> = {
  'entwurf-bild': 70,
  'hochskalieren-x2': 15,
  'hochskalieren-x4': 25,
}

/** Expected seconds of a run with an input picture, scaled by size like an image from text. */
export function expectedKind(kind: EstimateKind, w: number, h: number, status?: Status | null): number {
  const base = status?.estimates?.[kind] ?? KIND_SECONDS[kind]
  return base * ((w * h) / BASE_PIXELS)
}

const offered = (w: number, h: number) => SIZES.some((x) => x.w === w && x.h === h)

/** Expected seconds of a change. The server renders a picture of a size of its own at about one megapixel. */
export function expectedChange(kind: 'bearbeiten' | 'retusche', w: number, h: number, status?: Status | null): number {
  const pixels = offered(w, h) ? w * h : BASE_PIXELS
  const base = status?.features?.images?.changes?.[kind]?.seconds ?? expectedKind('entwurf-bild', 1216, 896, status)
  return base * (pixels / BASE_PIXELS)
}

/** Changing all of a picture this large gives a smaller one (server: image_tools.KEEP_SIZE_UP_TO). */
export const shrinksWhenChanged = (w: number, h: number) => w * h > 1.5 * BASE_PIXELS
/** With more around it, a picture of a size of its own always comes out at about one megapixel (image_tools.working_size). */
export const shrinksWithMoreAround = (w: number, h: number) => w * h > 1.1 * BASE_PIXELS && !offered(w, h)

/**
 * The prompt to reuse for new pictures (variants, "Use prompt"): with "@Name"
 * so the server attaches the figure's photo again, and for edits the original scene, never the
 * wrapped instruction ("… Keep everything else …").
 */
export function basePrompt(x: Pick<StudioImage, 'prompt' | 'prompt_raw' | 'prompt_scene'>): string {
  return x.prompt_raw || x.prompt_scene || x.prompt
}

/** Does the text name a figure that has a photo ("@Mia")? Finds names as the server does (templates.MENTION_RE). */
export const namesPhoto = (text: string, figures: Pick<Figur, 'name' | 'vorlage_id'>[] | null | undefined): boolean =>
  [...text.matchAll(/@([A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß0-9_-]{0,31})/g)].some(([, name]) =>
    figures?.some((f) => f.vorlage_id && f.name.toLowerCase() === name.toLowerCase()))

/** What to show for a job or image in tiles and rows: the typed instruction for edits. */
export function shownPrompt(x: Pick<Job, 'prompt' | 'art' | 'anweisung' | 'prompt_raw'>): string {
  if ((x.art === 'bearbeiten' || x.art === 'retusche') && x.anweisung) return x.anweisung
  return x.prompt_raw || x.prompt
}

/** Short label for what a job or image is ("Edited", "2×"). Null for a plain image. */
export function artLabel(art: JobArt | null | undefined, upscale?: number | null, engine?: string | null): string | null {
  switch (art) {
    case 'bearbeiten':
    case 'retusche':
    case 'vorlage':
      return t(`format.art.${art}`)
    case 'werkzeug':
      return t(engine === 'editor' ? 'format.art.editor' : 'format.art.werkzeug')
    case 'hochskalieren':
      return t('format.art.hochskalieren', { factor: upscale ?? 2 })
    default:
      return null
  }
}

/** What a running job of this kind is doing, for its tile ("Editing B-0012"). */
export function artAction(job: Pick<Job, 'art' | 'upscale' | 'source_sheet'>): string | null {
  const from = job.source_sheet ? ` ${job.source_sheet}` : ''
  switch (job.art) {
    case 'bearbeiten':
    case 'retusche':
      return t(`format.action.${job.art}`, { from })
    case 'hochskalieren':
      return t('format.action.hochskalieren', { from, factor: job.upscale ?? 2 })
    case 'vorlage':
      return t('format.action.vorlage')
    default:
      return null
  }
}

/** "2 images and 1 video", for what lies in the trash. */
export const imagesAndVideos = (images: number, videos: number): string =>
  formatList([images && t('common.count.images', { count: images }), videos && t('common.count.videos', { count: videos })].filter((x) => x !== 0))

export function parseDate(s: string | null | undefined): Date | null {
  if (!s) return null
  const d = new Date(s)
  return Number.isNaN(d.getTime()) ? null : d
}

function sameDay(a: Date, b: Date) {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate()
}

/** "Today, 2:12 PM" · "Yesterday" · "Dec 12" (German: "Heute, 14:12" · "Gestern" · "12. Dez.") */
export function chatDate(s: string | null | undefined, now = new Date()): string {
  const d = parseDate(s)
  if (!d) return ''
  if (sameDay(d, now)) return t('common.time.todayAt', { time: timeFmt().format(d) })
  const y = new Date(now)
  y.setDate(now.getDate() - 1)
  if (sameDay(d, y)) return t('common.time.yesterday')
  return d.getFullYear() === now.getFullYear() ? dayFmt().format(d) : dayYearFmt().format(d)
}

export function fullDate(s: string | null | undefined): string {
  const d = parseDate(s)
  return d ? fullFmt().format(d) : t('common.time.unknownDate')
}

/** Remaining time as clock: "1:42", "12:05" */
export function clock(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, two = (n: number) => String(n).padStart(2, '0')
  return h ? `${h}:${two(m)}:${two(s % 60)}` : `${m}:${two(s % 60)}`
}

/** Rough duration: "45 s", "4 min", "1 h 5 min" */
export function approx(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  if (s < 90) return t('common.unit.seconds', { n: s })
  const m = Math.round(s / 60)
  if (m < 60) return t('common.unit.minutes', { n: m })
  return m % 60 ? t('common.unit.hoursMinutes', { h: Math.floor(m / 60), m: m % 60 }) : t('common.unit.hours', { n: m / 60 })
}

/** A time nobody measured, no more exact than it is: "15 min", "1 h 30 min", "9 h". */
export function roughly(seconds: number): string {
  const m = seconds / 60, step = m < 10 ? 1 : m < 60 ? 5 : m < 300 ? 30 : 60
  return approx(Math.max(1, Math.round(m / step)) * step * 60)
}

/** Exact duration: "44.8 s" (German "44,8 s"), "3 min 59 s" */
export function duration(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return t('common.time.unknownDate')
  if (seconds < 60) return t('common.unit.seconds', { n: nf1().format(seconds) })
  const m = Math.floor(seconds / 60)
  const s = Math.round(seconds % 60)
  return s ? t('common.unit.minutesSeconds', { m, s }) : t('common.unit.minutes', { n: m })
}

/** One decimal: "6.8" (German "6,8"). */
export function decimal(n: number) {
  return nf1().format(n)
}
/** img2img strength as set on the slider: "0.55", "0.4", "1.0" (German "0,55"). */
export function strengthText(n: number) {
  return nf2().format(n)
}
/** Whole number with grouping: "1,234" (German "1.234"). */
export function integer(n: number) {
  return nf0().format(n)
}

export function sizeLabel(w: number, h: number): string {
  return `${w} × ${h}`
}

/** Expected seconds of an image from text at a size: learned value from the server if given, else the measured base. */
export function expectedSeconds(w: number, h: number, status?: Status | null, byPhoto = false): number {
  // with a photo to go by, another installed model may have to do it
  const base = (byPhoto ? status?.features?.images?.changes?.referenz?.seconds : null) ?? status?.estimates?.entwurf ?? BASE_SECONDS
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
  const steps = job.steps ?? DEFAULT_STEPS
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
      // the countdown ran out between two server updates: never show "0:00 left"
      overdue: left === 0 && progress < 1,
    }
  }

  const expected = job.expected_seconds ?? expectedSeconds(job.width, job.height)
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

/** One line for a running job: "Step 5 of 8", "Loading model …". */
export function progressLine(p: JobProgress): string {
  switch (p.kind) {
    case 'unloading':
      return t('format.progress.unloading')
    case 'loading-model':
      return t('format.progress.loadingModel')
    case 'saving':
      return t('format.progress.saving')
    case 'steps':
      return p.step ? t('format.progress.step', { step: p.step, steps: p.steps }) : t('format.progress.starting')
    default:
      return t('format.progress.stepApprox', { step: p.step ?? 0, steps: p.steps })
  }
}

/** Remaining time for a running job: "0:32 left", "~1:42 left". */
export function remainingLine(p: JobProgress): string | null {
  if (p.kind === 'saving') return null
  if (p.kind === 'steps' && p.remaining === 0) return t('format.progress.almostDone')
  if (p.overdue) return t('format.progress.overdue')
  if (p.remaining == null) return null
  return t(p.estimated ? 'format.progress.leftApprox' : 'format.progress.left', { time: clock(p.remaining) })
}

/** Clock time so many seconds from now: "2:32 PM" / "14:32", rounded up to the next full minute (never too early). */
export function clockAt(secondsFromNow: number, now: number = Date.now()): string {
  const at = new Date(now + Math.max(0, secondsFromNow) * 1000)
  if (at.getSeconds() > 0 || at.getMilliseconds() > 0) at.setMinutes(at.getMinutes() + 1, 0, 0)
  return timeFmt().format(at)
}

/** From this much time left a running job says when it is done, not how long it takes. */
export const CLOCK_FROM_SECONDS = 120

/** "done around 2:32 PM" for a long run; a short one keeps its countdown ("0:42 left"). */
export function finishLine(p: JobProgress, now: number = Date.now()): string | null {
  if (p.kind === 'saving' || p.overdue || p.remaining == null || p.remaining < CLOCK_FROM_SECONDS) return remainingLine(p)
  return t('format.progress.doneAt', { time: clockAt(p.remaining, now) })
}

/** The fanless Air throttles under load: "Chip warm · 6.8 s/step" once the steps clearly slowed. */
export function chipLine(job: Pick<Job, 'chip_warm' | 'seconds_per_step'>): string | null {
  if (!job.chip_warm || !job.seconds_per_step) return null
  return t('format.progress.chipWarm', { seconds: nf1().format(job.seconds_per_step) })
}

/** Waiting jobs in the order the server runs them: normal ones by their place, "Compute later" (spaeter) last. */
export function queueCompare(a: Job, b: Job): number {
  const later = Number(!!a.spaeter) - Number(!!b.spaeter)
  if (later !== 0) return later
  const d = (a.order ?? Number.POSITIVE_INFINITY) - (b.order ?? Number.POSITIVE_INFINITY)
  if (d !== 0 && !Number.isNaN(d)) return d
  return a.created_at < b.created_at ? -1 : a.created_at > b.created_at ? 1 : 0
}

export interface QueueSchedule {
  /** Seconds from now until each waiting job (not "Compute later") is done. */
  finishIn: Map<string, number>
  /** Seconds until running plus normal waiting jobs are all done; null when nothing waits. */
  allIn: number | null
}

/**
 * When the queue is done: the running job's remaining time, then each waiting job's expected
 * duration (learned from real runs, so a warm chip is in it) one after the other. "Compute
 * later" has no time: it waits for power, night or a cool-down.
 */
export function queueSchedule(runningLeft: number, waiting: Job[], status?: Status | null): QueueSchedule {
  const finishIn = new Map<string, number>()
  let t = Math.max(0, runningLeft)
  let any = false
  for (const job of [...waiting].sort(queueCompare)) {
    if (job.spaeter) continue
    t += job.expected_seconds ?? expectedSeconds(job.width, job.height, status)
    finishIn.set(job.id, t)
    any = true
  }
  return { finishIn, allIn: any ? t : null }
}

/** Gallery views in the sidebar. Filtering happens on the server, over the whole gallery. */
export type GalleryFilter = 'alle' | 'favoriten' | 'papierkorb'

/** Does a (live-arriving) image belong into the view? Mirrors the server's filters. */
export function matchesView(img: StudioImage, f: GalleryFilter, q = '', projekt: string | null = null, sterne = 0): boolean {
  if (f === 'papierkorb') return false
  if (projekt && img.projekt_id !== projekt) return false
  if (f === 'favoriten' && !img.favorit) return false
  if ((img.sterne ?? 0) < sterne) return false
  const terms = foldSearch(q).split(/\s+/).filter(Boolean)
  if (!terms.length) return true
  const text = [img.prompt, img.sheet ?? '', img.anweisung ?? '', ...(img.figuren ?? [])].join(' ')
  const hay = foldSearch(text)
  const plain = plainSearch(text)
  return terms.every((t) => hay.includes(t) || plain.includes(t))
}

/** Same folding as the server: lower case, ä -> ae, ß -> ss, no accents. */
export function foldSearch(s: string): string {
  return s
    .toLowerCase()
    .replace(/ä/g, 'ae')
    .replace(/ö/g, 'oe')
    .replace(/ü/g, 'ue')
    .replace(/ß/g, 'ss')
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
}

function plainSearch(s: string): string {
  return s.toLowerCase().replace(/ß/g, 'ss').normalize('NFKD').replace(/[\u0300-\u036f]/g, '')
}

export function filterImages(images: StudioImage[], f: GalleryFilter, q = '') {
  return f === 'alle' && !q.trim() ? images : images.filter((i) => matchesView(i, f, q))
}

export function isActive(job: Job) {
  return job.state === 'wartet' || job.state === 'laedt_modell' || job.state === 'druckt'
}

export function randomSeed(): number {
  const a = new Uint32Array(1)
  crypto.getRandomValues(a)
  return a[0]
}

/**
 * "Gemma 3 is loading · 23 s (up to ~1 min the first time)" – chat and prompt helper.
 * name: the chat model (null: "The chat model").
 * vision: it loads with its image encoder because the chat has images.
 * helper: the small helper model loads in about a second.
 */
export function loadingText(seconds: number, opts: { name?: string | null; vision?: boolean; helper?: string | null } = {}): string {
  if (opts.helper) return t('format.loading.helper', { name: opts.helper, seconds })
  const name = opts.name || t('format.loading.noName')
  if (opts.vision) return t('format.loading.vision', { name, seconds })
  return t('format.loading.chat', { name, seconds })
}

/** Compact step line for tight rows: "5/8", "loading model", "saving". */
export function stepShort(p: JobProgress): string {
  switch (p.kind) {
    case 'unloading':
      return t('format.short.unloading')
    case 'loading-model':
      return t('format.short.loadingModel')
    case 'saving':
      return t('format.short.saving')
    case 'steps':
      return p.step ? `${p.step}/${p.steps}` : t('format.short.starting')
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
 * "Image engine not ready – " (older or German: "Bild-Engine nicht bereit – "), while the
 * UI already names the engine above it.
 * Missing models only when there is no text, because the text already names them.
 */
export function engineProblem(e: { detail: string | null; models_missing: string[] } | null | undefined): string | null {
  if (!e) return null
  const text = (e.detail ?? '')
    .replace(/^\s*(Bild-Engine|Image engine|Draw Things Engine)\s+(nicht bereit|not ready)\s*[–—:-]\s*/i, '')
    .trim()
  if (text) return text
  if (e.models_missing.length) return t('format.engine.missing', { models: e.models_missing.join(', ') })
  return null
}

/* ---------- chat list groups ---------- */

/** Stable ids of the chat list groups, newest first. */
export const CHAT_GROUP_IDS = ['today', 'yesterday', 'thisWeek', 'older'] as const
export type ChatGroupId = (typeof CHAT_GROUP_IDS)[number]

/** Group id for the chat list (use this to compare; it does not change with the language). */
export function chatGroupId(s: string | null | undefined, now = new Date()): ChatGroupId {
  const d = parseDate(s)
  if (!d) return 'older'
  const startOfDay = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime()
  const days = Math.round((startOfDay(now) - startOfDay(d)) / 86400000)
  if (days <= 0) return 'today'
  if (days === 1) return 'yesterday'
  if (days < 7) return 'thisWeek'
  return 'older'
}

/** Heading of a chat list group in the UI language: "Today", "Yesterday", "This week", "Older". */
export function chatGroupLabel(id: ChatGroupId): string {
  return t(`common.time.${id}`)
}

/** Sentence-case group label for the chat list (translated). Compare with CHAT_GROUPS, or better use chatGroupId. */
export function chatGroup(s: string | null | undefined, now = new Date()): string {
  return chatGroupLabel(chatGroupId(s, now))
}

/**
 * Group labels in the UI language, in order. Each element is read at access time, so it
 * always matches chatGroup(). New code: CHAT_GROUP_IDS with chatGroupId/chatGroupLabel.
 */
export const CHAT_GROUPS: readonly string[] = Object.defineProperties(
  [] as string[],
  Object.fromEntries([
    ...CHAT_GROUP_IDS.map((id, i) => [String(i), { get: () => chatGroupLabel(id), enumerable: true }]),
    ['length', { value: CHAT_GROUP_IDS.length, writable: false }],
  ]),
)

/** Sort key for "newest first" that survives a hand-edited or old date ("gestern"): those sink. */
export function dateValue(s: string | null | undefined): number {
  return parseDate(s)?.getTime() ?? 0
}
