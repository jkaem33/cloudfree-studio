// Pure logic of the model manager and the onboarding: grouping, states, sizes, progress.
// No React, no network: everything here is unit-tested (models.test.ts).

import type { FitLevel, Hardware, Model, ModelFit, ModelEvent, ModelJob, ModelJobError, ModelRole, PresetName, Recommendations } from '../api/models'
import type { Status } from '../api/types'
import { formatList, numberFormat, t, tDynamic } from '../i18n'
import { models as enModels } from '../i18n/en/models'
import { canUseForImages } from './platform'

/**
 * Display name of the chat model that answers ("Qwen3.6 35B-A3B"); null while none is chosen:
 * the server then still reports its default, which may not even be installed.
 */
export function chatModelName(status: Pick<Status, 'llm' | 'models'> | null | undefined): string | null {
  if (!status || (status.models && !status.models.active_chat)) return null
  return status.llm.model || null
}

/** Free space the server keeps on top of a download (model_download.DISK_MARGIN_BYTES). */
export const DISK_MARGIN_BYTES = 512 * 1024 * 1024
/** Below this much free space the page warns (a large model is about 20–25 GB). */
export const LOW_DISK_BYTES = 25e9

const GIB = 1024 ** 3

/**
 * Download, file and disk sizes in decimal units, as the Finder, Hugging Face, setup and the
 * documentation count them: "20 GB", "67 MB", "1.3 GB". Under 10 GB/MB one decimal, above none.
 */
export const formatBytes = (n: number | null | undefined) => sized(n, 1000)

/** Memory in binary units, as Macs and PCs are sold ("32 GB" is 32 × 1024³ bytes). */
export const formatMemory = (n: number | null | undefined) => sized(n, 1024)

function sized(n: number | null | undefined, KB: number): string {
  const MB = KB ** 2
  const GB = KB ** 3
  if (n == null || !Number.isFinite(n) || n < 0) return '–'
  const one = numberFormat({ maximumFractionDigits: 1, minimumFractionDigits: 0 })
  const zero = numberFormat({ maximumFractionDigits: 0 })
  if (n >= GB) return `${(n >= 10 * GB ? zero : one).format(n / GB)} GB`
  if (n >= MB) return `${(n >= 10 * MB ? zero : one).format(n / MB)} MB`
  if (n >= KB) return `${zero.format(n / KB)} KB`
  return `${zero.format(n)} B`
}

/** Memory as the Mac names it: 34359738368 → "32 GB" (binary, whole numbers). */
export function formatRam(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(n) || n <= 0) return '–'
  return `${numberFormat({ maximumFractionDigits: 0 }).format(Math.round(n / GIB))} GB`
}

export function formatPercent(p: number | null | undefined): string {
  const v = Math.max(0, Math.min(1, p ?? 0))
  return numberFormat({ style: 'percent', maximumFractionDigits: 0 }).format(v)
}

/** "about 4 min", "about 1 h 20 min"; under a minute its own sentence. */
export function etaText(seconds: number | null | undefined): string | null {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return null
  if (seconds < 60) return t('models.progress.etaShort')
  const minutes = Math.round(seconds / 60)
  const time =
    minutes < 60
      ? t('common.unit.minutes', { n: minutes })
      : minutes % 60 === 0
        ? t('common.count.hours', { count: minutes / 60 })
        : t('common.unit.hoursMinutes', { h: Math.floor(minutes / 60), m: minutes % 60 })
  return t('models.progress.eta', { time })
}

/** Match a Hub repository or a name against the local catalog without a network request. */
export function hubRepository(model: Model) {
  return model.source?.repo || model.license.url?.match(/^https:\/\/huggingface\.co\/([^/?#]+\/[^/?#]+)/i)?.[1] || ''
}

export function catalogMatches(models: Model[], input: string) {
  const query = input.trim().toLowerCase().replace(/^https:\/\/huggingface\.co\//, '').split(/[?#]/)[0]
  if (!query) return []
  const repo = query.split('/').slice(0,2).join('/')
  const key = query.replace(/[^a-z0-9]/g, '')
  return models.filter(m => {
    if (m.retired || !m.supported || m.role === 'engine' || m.id.startsWith('hf-')) return false
    const origin = hubRepository(m).toLowerCase()
    if (repo.includes('/')) return origin === repo
    return key.length >= 2 && [m.name,m.id,origin].some(x => x.toLowerCase().replace(/[^a-z0-9]/g,'').includes(key))
  })
}

/* ---------- groups ---------- */

export type GroupId = 'chat' | 'image' | 'video' | 'extras' | 'engines'
export const GROUP_IDS: readonly GroupId[] = ['chat', 'image', 'video', 'extras', 'engines']

export function groupOf(m: Pick<Model, 'role'>): GroupId {
  if (m.role === 'chat') return 'chat'
  if (m.role === 'image' || m.role === 'control') return 'image'
  if (m.role === 'video') return 'video'
  if (m.role === 'engine') return 'engines'
  return 'extras'
}

/**
 * The catalog in five groups. Order inside a group stays put while models download (no rows
 * jumping under the pointer): recommended first, then by size, then by name.
 */
export function groupModels(list: Model[]): { id: GroupId; models: Model[] }[] {
  const out = GROUP_IDS.map((id) => ({ id, models: [] as Model[] }))
  for (const m of list) out[GROUP_IDS.indexOf(groupOf(m))].models.push(m)
  for (const g of out) {
    g.models.sort(
      (a, b) =>
        Number(b.recommended) - Number(a.recommended) || a.size_bytes - b.size_bytes || a.name.localeCompare(b.name) || a.id.localeCompare(b.id),
    )
  }
  return out
}

/**
 * Rows that stand open on the Models page: what is on this computer or on its way, what Studio
 * recommends, and what the person added from Hugging Face. The rest waits behind a disclosure.
 */
export function showsFirst(m: Pick<Model, 'id' | 'install' | 'recommended' | 'active' | 'state'>): boolean {
  return m.recommended || m.active || m.install !== 'missing' || m.state !== 'not_installed' || m.id.startsWith('hf-')
}

/* ---------- states ---------- */

/** A check found files that do not match the catalog. */
export function isDamaged(m: Pick<Model, 'job'>): boolean {
  return m.job?.kind === 'verify' && m.job.state === 'failed' && m.job.error?.code === 'verify_failed'
}

export function isBusy(m: Pick<Model, 'state'>): boolean {
  return m.state === 'queued' || m.state === 'downloading' || m.state === 'verifying' || m.state === 'installing'
}

export function canUseForChat(m: Model): boolean {
  return m.compatibility?.level !== 'incompatible' && m.roles.includes('chat') && m.state === 'installed' && !m.active && m.supported && m.requires.every((r) => r.installed)
}

/** The state shown in words; installed splits into checked, not checked and damaged. */
export function stateLabel(m: Model): string {
  if (m.retired && !isBusy(m)) return t('models.state.retired')
  if (isDamaged(m)) return t('models.state.damaged')
  if (m.state === 'failed' && m.job?.kind === 'verify') return t('models.state.checkFailed')
  if (m.state === 'installed') return m.verified ? t('models.state.verified') : t('models.state.notVerified')
  return tDynamic(`models.state.${m.state}`, undefined, m.state)
}

export type Tone = 'ok' | 'wait' | 'err' | 'neutral' | 'busy'

export function stateTone(m: Model): Tone {
  if (m.retired && !isBusy(m)) return 'wait'
  if (isDamaged(m) || m.state === 'failed') return 'err'
  if (m.state === 'installed') return m.verified ? 'ok' : 'neutral'
  if (m.state === 'paused' || m.state === 'partial') return 'wait'
  if (isBusy(m)) return 'busy'
  return 'neutral'
}

export function fitTone(fit: FitLevel | null | undefined): Tone {
  switch (fit) {
    case 'good':
      return 'ok'
    case 'tight':
    case 'partial':
    case 'cpu':
      return 'wait'
    case 'too_large':
    case 'unsupported':
      return 'err'
    default:
      return 'neutral'
  }
}

export function fitLabel(fit: FitLevel | null | undefined): string | null {
  if (!fit) return null
  return tDynamic(`models.fit.${fit}`, undefined, fit)
}

export function fitReason(m: Pick<Model, 'fit'>): string | null {
  const f = m.fit
  if (!f?.reason) return null
  return tDynamic(`models.reason.${f.reason}`, { need: f.needed_bytes ? formatMemory(f.needed_bytes) : '–' }, '')
}

/** The graphics card Studio plans models for, or null. Built-in graphics and the card of an Intel Mac do not count (server: `memory_budget`). */
export function graphicsCard(hw: Pick<Hardware, 'gpus' | 'budget'>) {
  if (hw.budget.kind !== 'discrete') return null
  return [...hw.gpus].sort((a, b) => (b.vram_bytes ?? 0) - (a.vram_bytes ?? 0))[0] ?? null
}

/**
 * What a model needs next to what this computer has: on a Mac the shared memory, on a PC the memory
 * of the graphics card for a model that fits there, otherwise the memory it really runs in.
 */
export function memoryNeed(fit: ModelFit | null | undefined, hw: Pick<Hardware, 'ram_bytes' | 'gpus' | 'budget'> | null | undefined) {
  const needed = fit?.needed_bytes, ram = hw?.ram_bytes
  if (!fit || !hw || !needed || !ram || fit.fit === 'unsupported') return null
  const vram = graphicsCard(hw)?.vram_bytes ?? 0
  const graphics = !!vram && fit.fit === 'good'
  const total = graphics ? vram : fit.fit === 'partial' ? ram + vram : ram
  return { needed, total, graphics, share: Math.min(1, needed / total) }
}

export type ActionId =
  | 'download'
  | 'downloadEngine'
  | 'downloadRest'
  | 'pause'
  | 'resume'
  | 'cancel'
  | 'retry'
  | 'downloadAgain'
  | 'verify'
  | 'remove'
  | 'useForChat'
  | 'useForImages'

/**
 * Buttons for a row, most important first. The first one is the row's main action;
 * `remove` is always last (a danger action, after a gap).
 */
export function actionsFor(m: Model): ActionId[] {
  // no longer used by Studio: never downloaded or checked again, only moved to the Trash
  if (m.compatibility?.level === 'incompatible' && m.state === 'not_installed') return []
  // The chosen chat or image model stays; dictation and knowledge simply go without theirs afterwards
  const removable = (!m.active || m.role === 'dictation' || m.role === 'embedding') && !isBusy(m)
  if (m.retired) return m.install !== 'missing' && removable ? ['remove'] : []
  const out: ActionId[] = []
  switch (m.state) {
    case 'not_installed':
      if (m.supported) out.push('download')
      break
    case 'partial':
      if (m.supported) out.push('downloadRest')
      break
    case 'queued':
      out.push('pause', 'cancel')
      break
    case 'downloading':
      out.push('pause', 'cancel')
      break
    case 'verifying':
    case 'installing':
      if (m.job?.kind === 'download') out.push('pause')
      if (m.job?.importing) out.push('cancel')
      break
    case 'paused':
      out.push('resume', 'cancel')
      break
    case 'failed':
      if (isDamaged(m)) out.push('downloadAgain')
      else if (m.job?.kind === 'verify') out.push('verify')
      else out.push('retry', 'cancel')
      break
    case 'installed':
      if (m.supported && m.requires.some((r) => !r.installed)) out.push('downloadEngine')
      if (canUseForChat(m)) out.push('useForChat')
      // stable-diffusion.cpp (Windows/Linux): several image models, one renders
      if (canUseForImages(m)) out.push('useForImages')
      // An unpacked engine has no file left that could be compared with its checksum
      if (m.checkable !== false) out.push('verify')
      break
  }
  // "Cancel" removes half-loaded files; files that were already finished go to the Trash
  if ((m.install === 'complete' || m.state === 'partial') && removable) out.push('remove')
  return out
}

/** Bytes the next download needs (with the server's margin) vs. free space. */
export function lacksSpace(m: Pick<Model, 'missing_bytes'>, free: number | null | undefined): boolean {
  if (free == null) return false
  return m.missing_bytes + DISK_MARGIN_BYTES > free
}

/* ---------- licenses ---------- */

/** Hugging Face calls every license without a standard name "other": say what that means. */
export function licenseName(name: string): string {
  if (/^other$/i.test(name.trim())) return t('models.license.own')
  return name.startsWith('other: ') ? t('models.license.ownNamed', { name: name.slice(7) }) : name
}

/** What to say before the terms are accepted; null: a permissive license without conditions on use. */
export function licenseNotice(m: Pick<Model, 'id' | 'license'>): string | null {
  if (m.id.startsWith('hf-')) return t('models.license.community')
  return m.license.restricted ? t('models.license.restricted') : null
}

/* ---------- progress ---------- */

/** Fraction 0..1 of a job, or null when unknown (indeterminate bar). */
export function jobFraction(job: Pick<ModelJob, 'progress' | 'bytes_done' | 'bytes_total'> | null | undefined): number | null {
  if (!job) return null
  if (typeof job.progress === 'number' && Number.isFinite(job.progress)) return Math.max(0, Math.min(1, job.progress))
  if (job.bytes_total > 0) return Math.max(0, Math.min(1, job.bytes_done / job.bytes_total))
  return null
}

/** "1.2 GB of 20.4 GB · 14 MB/s · about 22 min left" (parts left out when unknown). */
export function progressLine(m: Model): string {
  const job = m.job
  if (!job) return ''
  if (m.state === 'queued') return t('models.progress.waiting')
  if (m.state === 'paused') return t('models.progress.of', { done: formatBytes(job.bytes_done), total: formatBytes(job.bytes_total) })
  if (job.phase === 'unpack') return t('models.progress.unpacking')
  if (job.importing) {
    return t('models.progress.importing', { file: job.file ?? '–', done: formatBytes(job.bytes_done), total: formatBytes(job.bytes_total) })
  }
  if (job.phase === 'check') return t('models.progress.preparing')
  if (job.phase === 'verify' || job.kind === 'verify') {
    return job.file ? t('models.progress.checking', { file: job.file }) : t('models.progress.checkingAll')
  }
  const parts = [t('models.progress.of', { done: formatBytes(job.bytes_done), total: formatBytes(job.bytes_total) })]
  if (job.speed_bps) parts.push(t('models.progress.speed', { speed: formatBytes(job.speed_bps) }))
  const eta = etaText(job.eta_seconds)
  if (eta) parts.push(eta)
  return parts.join(' · ')
}

/** A job error in the UI language (the server's text is the fallback for unknown codes). */
export function jobErrorText(err: ModelJobError | null | undefined): string | null {
  if (!err) return null
  const code = String(err.code)
  if (code === 'verify_failed') {
    const files = Array.isArray(err.files) ? err.files : []
    const shown = files.slice(0, 5)
    return t('models.error.verify_failed', { count: files.length || 1, files: shown.length ? formatList(shown) : '–' })
  }
  if (code in enModels.error && code !== 'verify_failed') {
    const vars: Record<string, string> = {}
    if (typeof err.file === 'string') vars.file = err.file
    if (err.status != null) vars.status = String(err.status)
    const text = tDynamic(`models.error.${code}`, vars, err.message)
    // a placeholder the server did not fill would show as "{file}": take its own text then
    if (!/\{\w+\}/.test(text)) return text
  }
  return err.message || null
}

/** Merge an SSE "models" event into the list (state, install, verified, job). */
export function applyEvent(list: Model[], ev: ModelEvent): Model[] {
  let hit = false
  const next = list.map((m) => {
    if (m.id !== ev.id) return m
    hit = true
    const install = ev.install ?? m.install
    return { ...m, state: ev.state, install, verified: ev.verified, job: ev.job, missing_bytes: install === 'complete' ? 0 : m.missing_bytes }
  })
  return hit ? next : list
}

/* ---------- onboarding ---------- */

export const PRESET_NAMES: readonly PresetName[] = ['recommended', 'without_extras', 'minimal']

export interface SetProgress {
  /** every model of the set is installed */
  done: boolean
  /** something is queued, downloading or checking */
  running: boolean
  /** a download stopped (paused after a restart, or failed) */
  stopped: boolean
  failed: boolean
  bytesDone: number
  bytesTotal: number
  fraction: number
  /** ids that are installed */
  installed: string[]
}

/** Progress of a set of models (the onboarding's preset), weighted by size. */
export function setProgress(list: Model[], ids: string[]): SetProgress {
  const byId = new Map(list.map((m) => [m.id, m]))
  let bytesDone = 0
  let bytesTotal = 0
  let running = false
  let stopped = false
  let failed = false
  const installed: string[] = []
  for (const id of ids) {
    const m = byId.get(id)
    if (!m) continue
    bytesTotal += m.size_bytes
    if (m.state === 'installed') {
      bytesDone += m.size_bytes
      installed.push(id)
      continue
    }
    if (isBusy(m)) running = true
    if (m.state === 'paused' || m.state === 'partial') stopped = true
    if (m.state === 'failed') {
      stopped = true
      failed = true
    }
    const present = m.job?.kind === 'download' ? m.job.bytes_done : m.size_bytes - m.missing_bytes
    bytesDone += Math.max(0, Math.min(m.size_bytes, present || 0))
  }
  const known = ids.filter((id) => byId.has(id))
  return {
    done: known.length > 0 && installed.length === known.length,
    running,
    stopped,
    failed,
    bytesDone,
    bytesTotal,
    fraction: bytesTotal > 0 ? Math.min(1, bytesDone / bytesTotal) : 0,
    installed,
  }
}

/**
 * Download order of a set: engines first, then the chat model (so chatting works early), the
 * image model, then extras. The server queues needed engines itself; this only orders clicks.
 */
export function downloadOrder(rec: Recommendations, name: PresetName, list: Model[]): string[] {
  const p = rec.presets[name]
  const want = [...p.engines, p.chat, p.image, ...p.extras].filter((x): x is string => !!x)
  const rest = p.ids.filter((id) => !want.includes(id))
  const byId = new Map(list.map((m) => [m.id, m]))
  return [...new Set([...want, ...rest])].filter((id) => {
    const m = byId.get(id)
    return !m || (m.state !== 'installed' && !isBusy(m))
  })
}

/** Should the first-run onboarding open? Only on a fresh install, until finished or set aside. */
export function shouldOnboard(status: { needs_setup?: boolean } | null | undefined, onboardingDone: boolean, setAside: boolean): boolean {
  return !!status?.needs_setup && !onboardingDone && !setAside
}

/** Role words of a model: "Helper model · Chat". */
export function roleText(m: Pick<Model, 'roles'>): string {
  return formatList(m.roles.map((r: ModelRole) => tDynamic(`models.role.${r}`, undefined, r)))
}

export function backendText(b: string | null | undefined): string {
  if (!b) return ''
  return tDynamic(`models.backend.${b}`, undefined, b)
}
