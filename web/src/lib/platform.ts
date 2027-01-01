// What runs on this computer (2.0): reads `features` of /api/status and the catalog's engine
// builds. No React, no network: unit-tested in platform.test.ts.
//
// Rule for the Mac: an older server sends no `features`, and the Mac's features all say
// "supported". Everything here falls back to "works as before" when a value is missing, so the
// Mac interface stays exactly as it was.

import type { FeatureReason, FeatureState, Features, LlmStatus, Status } from '../api/types'
import type { Model } from '../api/models'
import { formatList, t, tDynamic } from '../i18n'

export type FeatureKey = 'chat' | 'images' | 'upscale' | 'knowledge' | 'dictation' | 'helper' | 'describe'
export const FEATURE_KEYS: readonly FeatureKey[] = ['chat', 'images', 'upscale', 'knowledge', 'dictation', 'helper', 'describe']

/** Reasons the person can fix on the Models page (download an engine or a model). */
const FIXABLE: readonly FeatureReason[] = ['engine_missing', 'model_missing', 'license']

/**
 * Is this the Mac interface (Apple silicon, MLX, Draw Things)? True without `features`
 * (an older server only ran on the Mac), so nothing changes there.
 */
export function isMacUI(status: Pick<Status, 'features'> | null | undefined): boolean {
  const p = status?.features?.platform
  if (!p) return true
  return p.apple_silicon !== false
}

/** "Windows", "Linux", "macOS"; "this system" for anything else. */
export function osName(features: Pick<Features, 'platform'> | null | undefined): string {
  const os = features?.platform?.os ?? 'macos'
  return os === 'macos' || os === 'windows' || os === 'linux' ? t(`platform.os.${os}`) : t('platform.os.unknown')
}

/** The command that starts an installation from source, for this browser's system: the one text that is needed while no server
 *  answers. On Windows the long form, because a plain `.\start.ps1` is refused where scripts are not allowed (docs/INSTALL.md). */
export function startCommand(): string {
  return typeof navigator !== 'undefined' && /Win/.test(navigator.platform || navigator.userAgent) ? 'powershell -ExecutionPolicy Bypass -File .\\start.ps1' : './start.sh'
}

/** The trash of the computer, in the words of its system. German puts "in den" or "im" in front. */
export function binName(features: Pick<Features, 'platform'> | null | undefined): string {
  const os = features?.platform?.os ?? 'macos'
  return t(`platform.bin.${os === 'macos' || os === 'windows' ? os : 'linux'}`)
}

/** Is the feature off on this platform in this version (not something a download fixes)? */
export function offPlatform(f: Pick<FeatureState, 'supported' | 'reason'> | null | undefined): boolean {
  if (!f) return false
  return f.reason === 'platform' || f.supported === false
}

/** Can this computer run the workspace's picture and video tools at all? Always on the Mac; elsewhere where stable-diffusion.cpp exists. */
export function canRender(status: Pick<Status, 'features'> | null | undefined): boolean {
  return isMacUI(status) || !offPlatform(status?.features?.images)
}

/** Can a download on the Models page make this feature work? */
export function fixableOnModelsPage(f: Pick<FeatureState, 'available' | 'reason'> | null | undefined): boolean {
  return !!f && !f.available && !!f.reason && FIXABLE.includes(f.reason)
}

/**
 * Why a feature is not usable, in the UI language; null when it is usable (or unknown).
 * Own texts per feature and reason, then the server's `detail`, then a generic sentence.
 */
export function featureReason(features: Features | null | undefined, key: FeatureKey): string | null {
  const f = features?.[key]
  if (!f || f.available) return null
  const reason = f.reason ?? (f.supported === false ? 'platform' : null)
  if ((key === 'images' || key === 'upscale') && (reason === 'engine_missing' || reason === 'model_missing') && isMacUI({ features: features ?? undefined }))
    return t(`platform.reason.mac.${key}`)
  if (reason) {
    const text = tDynamic(`platform.reason.${key}.${reason}`, { os: osName(features) }, '')
    if (text) return text
  }
  return f.detail?.trim() || t('platform.reason.generic')
}

/** Why the chat model runs on the processor although the engine is made for a graphics card; null: it does not. */
export function cpuReasonText(llm: LlmStatus | null | undefined): string | null {
  return llm?.cpu_reason ? tDynamic(`platform.cpu.${llm.cpu_reason}`, {}, t('platform.cpu.no_device')) : null
}

/** The state word of a feature for the overview: "Ready", "Not on Windows in this version", … */
export function featureStateText(features: Features | null | undefined, key: FeatureKey): string {
  const f = features?.[key]
  if (!f) return t('platform.state.not_ready')
  if (f.available) return t('platform.state.ready')
  const reason = f.reason ?? (f.supported === false ? 'platform' : 'not_ready')
  return tDynamic(`platform.state.${reason}`, { os: osName(features) }, t('platform.state.not_ready'))
}

/** Features that are off on this platform (the onboarding names them once). */
export function platformOff(features: Features | null | undefined): FeatureKey[] {
  if (!features) return []
  return FEATURE_KEYS.filter((k) => offPlatform(features[k]))
}

/** "dictation, the helper model, and image descriptions": a list inside a sentence. */
export function featureList(keys: readonly FeatureKey[]): string {
  return formatList(keys.map((k) => tDynamic(`platform.featureInline.${k}`, undefined, k)))
}

/* ---------- the dictation chip ---------- */

export type DictationMode = 'hidden' | 'ready' | 'missing' | 'platform' | 'notApproved'

/**
 * How the composer shows the microphone: `ready` when Whisper is there and the browser can
 * record, `missing` (the same microphone, a click leads to the Models page) when only the model or
 * its engine is not here yet, `platform` and `notApproved` (a disabled chip that says why) when this
 * version has no dictation on this system or the Enterprise policy does not list its model, else hidden.
 */
export function dictationMode(status: Pick<Status, 'features' | 'diktat'> | null | undefined, canRecord: boolean): DictationMode {
  if (status?.diktat?.available && canRecord) return 'ready'
  if (!isMacUI(status) && offPlatform(status?.features?.dictation)) return 'platform'
  const why = status?.features?.dictation?.reason
  if (why === 'not_approved') return 'notApproved'
  return canRecord && (why === 'model_missing' || why === 'engine_missing') ? 'missing' : 'hidden'
}

/* ---------- image tools ---------- */

export interface ImageAbilities {
  img2img: boolean
  edit: boolean
  inpaint: boolean
  references: boolean
}

/** What the active image model can do; everything true when the server does not say (Mac). */
export function imageAbilities(features: Features | null | undefined): ImageAbilities {
  const i = features?.images
  return {
    img2img: i?.img2img !== false,
    edit: i?.edit !== false,
    inpaint: i?.inpaint !== false,
    references: i?.references !== false,
  }
}

/**
 * "Change …" in the viewer: `full` (instruction, optionally in a marked area), `mask` (only a
 * marked area, e.g. Z-Image Turbo) or `none` (the model cannot change images at all).
 */
export function editMode(features: Features | null | undefined): 'full' | 'mask' | 'none' {
  const a = imageAbilities(features)
  if (a.edit) return 'full'
  return a.inpaint ? 'mask' : 'none'
}

/**
 * Why an upscaling factor cannot run on Windows/Linux, or null. Only reasons a person can act on
 * or that stay (platform, engine or model missing): a running engine check does not block the menu.
 */
export function upscaleProblem(features: Features | null | undefined, factor: 2 | 4): string | null {
  const u = features?.upscale
  // the Mac keeps its menu as it was (Draw Things reports problems on the job itself)
  if (!u || isMacUI({ features })) return null
  if (u.factors?.[String(factor) as '2' | '4'] !== false) return null
  if (u.reason === 'not_ready' || u.reason === 'hardware') return null
  if (u.available === false && !u.reason) return null
  // short: it stands as the hint of a menu item
  if (u.reason === 'model_missing') return t('platform.tools.upscaleNeedsModel')
  if (u.reason === 'engine_missing') return t('platform.tools.upscaleNeedsEngine')
  if (u.reason === 'platform' || u.supported === false) return t('platform.tools.upscaleNotHere', { os: osName(features) })
  return t('platform.tools.upscaleUnavailable')
}

/* ---------- engines and image models on the Models page ---------- */

export type BuildKind = 'cuda' | 'vulkan' | 'cpu' | 'metal' | 'rocm' | 'unknown'

/** The build of an engine entry from its id: "llama.cpp-windows-x64-cuda-12.4" → cuda. */
export function buildKind(id: string): BuildKind {
  const s = id.toLowerCase()
  if (/cuda/.test(s)) return 'cuda'
  if (/vulkan/.test(s)) return 'vulkan'
  if (/rocm|hip/.test(s)) return 'rocm'
  if (/-cpu$|cpu/.test(s)) return 'cpu'
  if (/metal|macos/.test(s)) return 'metal'
  return 'unknown'
}

/** "NVIDIA CUDA", "Vulkan (graphics card)", "Processor only (CPU)". */
export function buildText(kind: BuildKind): string {
  return tDynamic(`platform.engine.variant.${kind}`, undefined, kind)
}

/** Order of engine programs on the Models page. */
const ENGINE_ORDER = ['llamacpp', 'sdcpp', 'drawthings']
/** Order of builds inside one program: fastest first. */
const BUILD_ORDER: BuildKind[] = ['cuda', 'rocm', 'vulkan', 'metal', 'cpu', 'unknown']

export interface EngineGroup {
  backend: string
  models: Model[]
}

/**
 * The engines by program, when one program has several builds (Windows and Linux: CPU, Vulkan,
 * CUDA). Null when every program has one build (the Mac): then the list stays as it was.
 * Inside a program: recommended first, then CUDA, Vulkan, CPU, then by id.
 */
export function engineGroups(engines: Model[]): EngineGroup[] | null {
  const by = new Map<string, Model[]>()
  for (const m of engines) {
    const key = m.backend || 'other'
    by.set(key, [...(by.get(key) ?? []), m])
  }
  if (![...by.values()].some((list) => list.length > 1)) return null
  const rank = (b: string) => (ENGINE_ORDER.includes(b) ? ENGINE_ORDER.indexOf(b) : ENGINE_ORDER.length)
  return [...by.entries()]
    .sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b))
    .map(([backend, models]) => ({
      backend,
      models: [...models].sort(
        (a, b) =>
          Number(b.recommended) - Number(a.recommended) ||
          BUILD_ORDER.indexOf(buildKind(a.id)) - BUILD_ORDER.indexOf(buildKind(b.id)) ||
          a.id.localeCompare(b.id),
      ),
    }))
}

/** Heading of an engine program group; the backend name itself for unknown ones. */
export function engineGroupTitle(backend: string): string {
  return tDynamic(`platform.models.engineGroup.${backend}`, undefined, backend)
}

/** Can this installed sd.cpp image model become the one that renders? */
export function canUseForImages(m: Model): boolean {
  return (
    m.role === 'image' &&
    m.backend === 'sdcpp' &&
    m.state === 'installed' &&
    !m.active &&
    m.supported &&
    m.requires.every((r) => r.installed)
  )
}

/** "start from a photo, change a marked area" for the abilities a model has. */
export function abilitiesText(a: Partial<ImageAbilities>): string {
  const keys = (['img2img', 'edit', 'inpaint', 'references'] as const).filter((k) => a[k])
  return formatList(keys.map((k) => t(`platform.engine.ability.${k}`)))
}

/** The installed engine build of a program ("sdcpp" → the sd.cpp entry that is installed). */
export function installedBuild(models: Model[], backend: string): Model | null {
  const list = models.filter((m) => m.role === 'engine' && m.backend === backend && m.install === 'complete')
  return list.find((m) => m.recommended) ?? list[0] ?? null
}
