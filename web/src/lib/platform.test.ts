import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Features, FeatureState } from '../api/types'
import type { Model } from '../api/models'
import { setLang } from '../i18n'
import { actionsFor } from './models'
import {
  abilitiesText,
  buildKind,
  buildText,
  canUseForImages,
  dictationMode,
  editMode,
  engineGroups,
  featureList,
  featureReason,
  featureStateText,
  fixableOnModelsPage,
  imageAbilities,
  installedBuild,
  isMacUI,
  osName,
  platformOff,
  startCommand,
  upscaleProblem,
} from './platform'

const ok: FeatureState = { supported: true, available: true, reason: null, detail: null }
const notHere: FeatureState = { supported: false, available: false, reason: 'platform', detail: 'Not here (server text)' }
const noModel: FeatureState = { supported: true, available: false, reason: 'model_missing', detail: 'srv' }

/** A 32 GB Mac with everything installed: what the server sends there. */
function macFeatures(): Features {
  return {
    platform: { os: 'macos', arch: 'arm64', key: 'macos-arm64', apple_silicon: true },
    chat: { ...ok, backend: 'mlx' },
    images: { ...ok, engine: 'drawthings', model: null, img2img: true, edit: true, inpaint: true, references: true },
    upscale: { ...ok, factors: { '2': true, '4': true } },
    knowledge: { ...ok, backend: 'llamacpp' },
    dictation: ok,
    helper: ok,
    describe: ok,
  }
}

/** Windows with an NVIDIA card, Z-Image Turbo installed, no upscaler, no embedding model yet. */
function windowsFeatures(over: Partial<Features> = {}): Features {
  return {
    platform: { os: 'windows', arch: 'x64', key: 'windows-x64', apple_silicon: false },
    chat: { ...ok, backend: 'llamacpp' },
    images: { ...ok, engine: 'sdcpp', model: 'z-image-turbo-sdcpp', img2img: true, edit: false, inpaint: true, references: false },
    upscale: { supported: true, available: false, reason: 'model_missing', detail: 'srv', factors: { '2': false, '4': false } },
    knowledge: { supported: true, available: false, reason: 'model_missing', detail: 'srv', backend: null },
    dictation: noModel,
    helper: noModel,
    describe: noModel,
    ...over,
  }
}

function model(over: Partial<Model> = {}): Model {
  return {
    id: 'm',
    name: 'Model',
    variant: 'Q4',
    role: 'image',
    roles: ['image'],
    format: 'sdcpp',
    backend: 'sdcpp',
    bundle: 'optional',
    required: false,
    vision: false,
    description: '',
    license: { id: 'apache-2.0', name: 'Apache License 2.0', url: 'https://example.invalid', requires_acceptance: false, accepted: false, accepted_at: null },
    size_bytes: 1e9,
    remaining_bytes: 0, missing_bytes: 0,
    min_ram_gb: 8,
    recommended_ram_gb: 16,
    platforms: ['windows-x64', 'linux-x64'],
    supported: true,
    fit: { fit: 'good', reason: 'fits_vram', needed_bytes: 6e9 },
    recommended: false,
    requires: [{ id: 'sd.cpp-windows-x64-vulkan', installed: true }],
    install: 'complete',
    verified: true,
    state: 'installed',
    job: null,
    active: false,
    files: [],
    path: 'models/sdcpp/x',
    source: null,
    ...over,
  }
}

function engine(id: string, backend: string, over: Partial<Model> = {}): Model {
  return model({ id, backend, role: 'engine', roles: ['engine'], format: 'binary', fit: null, requires: [], ...over })
}

afterEach(() => setLang('en', { persist: false }))

describe('Mac stays as it was', () => {
  it('an older server without features is a Mac', () => {
    expect(isMacUI(null)).toBe(true)
    expect(isMacUI({})).toBe(true)
    expect(isMacUI({ features: macFeatures() })).toBe(true)
    expect(isMacUI({ features: windowsFeatures() })).toBe(false)
  })

  it('every tool keeps its full abilities without features or on the Mac', () => {
    expect(imageAbilities(undefined)).toEqual({ img2img: true, edit: true, inpaint: true, references: true })
    expect(imageAbilities(macFeatures())).toEqual({ img2img: true, edit: true, inpaint: true, references: true })
    expect(editMode(undefined)).toBe('full')
    expect(editMode(macFeatures())).toBe('full')
    expect(upscaleProblem(undefined, 2)).toBeNull()
    expect(upscaleProblem(macFeatures(), 4)).toBeNull()
    const noUpscaler = { ...macFeatures(), upscale: { supported: true, available: false, reason: 'model_missing' as const, detail: null, factors: { '2': false, '4': false } } }
    expect(upscaleProblem(noUpscaler, 2)).toBeNull()
  })

  it('the Mac dictation chip: ready with Whisper, offers a model without, hidden where the browser cannot record', () => {
    expect(dictationMode({ diktat: { model: 'w', state: 'unloaded', available: true }, features: macFeatures() }, true)).toBe('ready')
    expect(dictationMode({ diktat: { model: 'w', state: 'fehlt', available: false }, features: { ...macFeatures(), dictation: noModel } }, true)).toBe('missing')
    expect(dictationMode({ diktat: { model: 'w', state: 'fehlt', available: false } }, true)).toBe('hidden')
    expect(dictationMode({ diktat: { model: 'w', state: 'unloaded', available: true } }, false)).toBe('hidden')
  })

  it('a model the Enterprise policy leaves out is not approved, not missing', () => {
    const off = { supported: true, available: false, reason: 'not_approved' as const, detail: null }
    const features = { ...macFeatures(), dictation: off, helper: off, describe: off, images: { ...macFeatures().images, ...off } }
    expect(dictationMode({ diktat: { model: 'w', state: 'fehlt', available: false }, features }, true)).toBe('notApproved')
    for (const [lang, words, state] of [['en', 'not approved in the Enterprise mode', 'Not approved'], ['de', 'nicht freigegeben', 'Nicht freigegeben']] as const) {
      setLang(lang, { persist: false })
      for (const key of ['dictation', 'helper', 'describe', 'images'] as const) {
        expect(featureReason(features, key)).toContain(words)
        expect(featureStateText(features, key)).toBe(state)
        expect(fixableOnModelsPage(features[key])).toBe(false)
      }
    }
  })

  it('one build per engine program: the engine list stays flat', () => {
    expect(engineGroups([engine('llama.cpp-macos-arm64', 'llamacpp'), engine('drawthings-engine', 'drawthings')])).toBeNull()
  })

  it('no feature is off on the Mac', () => {
    expect(platformOff(macFeatures())).toEqual([])
    expect(platformOff(undefined)).toEqual([])
  })
})

describe('Windows and Linux', () => {
  it('names the operating system in the UI language', () => {
    expect(osName(windowsFeatures())).toBe('Windows')
    expect(osName({ platform: { os: 'linux', arch: 'x64', key: 'linux-x64', apple_silicon: false } })).toBe('Linux')
    expect(osName({ platform: { os: 'other', arch: 'x64', key: 'other-x64', apple_silicon: false } })).toBe('this system')
    setLang('de', { persist: false })
    expect(osName({ platform: { os: 'other', arch: 'x64', key: 'other-x64', apple_silicon: false } })).toBe('diesem System')
  })

  it('dictation: ready with Whisper, offers a model without, a dimmed chip where it does not exist', () => {
    const missing = { model: 'w', state: 'fehlt' as const, available: false }
    expect(dictationMode({ diktat: { model: 'w', state: 'unloaded', available: true }, features: windowsFeatures({ dictation: ok }) }, true)).toBe('ready')
    expect(dictationMode({ diktat: missing, features: windowsFeatures() }, true)).toBe('missing')
    expect(dictationMode({ diktat: missing, features: windowsFeatures() }, false)).toBe('hidden')
    const status = { diktat: missing, features: windowsFeatures({ dictation: notHere }) }
    expect(dictationMode(status, true)).toBe('platform')
    expect(featureReason(status.features, 'dictation')).toBe('Dictation is not available on Windows in this version.')
    setLang('de', { persist: false })
    expect(featureReason(status.features, 'dictation')).toBe('Diktieren ist in dieser Version unter Windows nicht verfügbar.')
  })

  it('names the model that dictation, titles and image descriptions need', () => {
    const f = windowsFeatures()
    expect(featureReason(f, 'dictation')).toContain('“Whisper Small”')
    expect(featureReason(f, 'helper')).toContain('“Qwen3.5 4B” (GGUF)')
    expect(featureReason(f, 'describe')).toContain('“Qwen3.5 4B” (GGUF)')
    expect(featureReason(windowsFeatures({ helper: { ...noModel, reason: 'engine_missing' } }), 'helper')).toContain('llama.cpp')
  })

  it('reasons per feature, with the OS where it matters; null when usable', () => {
    const f = windowsFeatures({
      images: { supported: true, available: false, reason: 'engine_missing', detail: 'srv', engine: 'sdcpp', model: null, img2img: true, edit: true, inpaint: true, references: true },
    })
    expect(featureReason(f, 'chat')).toBeNull()
    expect(featureReason(f, 'images')).toBe('Images need the stable-diffusion.cpp engine, the program that runs the image model. Download it on the Models page.')
    expect(featureReason(f, 'knowledge')).toContain('Qwen3 Embedding 0.6B')
    expect(featureReason(windowsFeatures({ chat: { supported: false, available: false, reason: 'platform', detail: null, backend: null } }), 'chat')).toBe(
      'Chat is not available on Windows in this version.',
    )
  })

  it('names a missing image model on the Mac without the engine of other systems', () => {
    const f = macFeatures()
    for (const reason of ['engine_missing', 'model_missing'] as const) {
      const text = featureReason({ ...f, images: { ...f.images, available: false, reason, detail: '/a/path not found' } }, 'images')
      expect(text).toBe('No image model is ready yet. Add one on the Models page, together with its engine.')
    }
    // a damaged or unchecked engine keeps its own reason
    expect(featureReason({ ...f, images: { ...f.images, available: false, reason: 'not_ready', detail: 'Checksum' } }, 'images')).toBe('Checksum')
  })

  it('falls back to the server text, then to a generic sentence', () => {
    const f = windowsFeatures({
      images: { supported: true, available: false, reason: 'not_ready', detail: 'sd-cli: GLIBC_2.39 not found', engine: 'sdcpp', model: null, img2img: true, edit: true, inpaint: true, references: true },
    })
    expect(featureReason(f, 'images')).toBe('sd-cli: GLIBC_2.39 not found')
    const g = windowsFeatures({ helper: { supported: true, available: false, reason: null, detail: null } })
    expect(featureReason(g, 'helper')).toBe('Not available right now.')
    expect(featureReason(undefined, 'images')).toBeNull()
  })

  it('state words for the overview', () => {
    const f = windowsFeatures({ dictation: notHere })
    expect(featureStateText(f, 'chat')).toBe('Ready')
    expect(featureStateText(f, 'dictation')).toBe('Not on Windows in this version')
    expect(featureStateText(f, 'knowledge')).toBe('Model not installed')
    setLang('de', { persist: false })
    expect(featureStateText(f, 'dictation')).toBe('In dieser Version nicht unter Windows')
  })

  it('only downloads count as fixable on the Models page', () => {
    const f = windowsFeatures({ dictation: notHere })
    expect(fixableOnModelsPage(f.knowledge)).toBe(true)
    expect(fixableOnModelsPage(f.dictation)).toBe(false)
    expect(fixableOnModelsPage(f.chat)).toBe(false)
    expect(fixableOnModelsPage({ available: false, reason: 'not_ready' })).toBe(false)
    expect(fixableOnModelsPage(undefined)).toBe(false)
  })

  it('lists what this version does not have here', () => {
    expect(platformOff(windowsFeatures())).toEqual([])
    const off = platformOff(windowsFeatures({ dictation: notHere, helper: notHere, describe: notHere }))
    expect(off).toEqual(['dictation', 'helper', 'describe'])
    expect(featureList(off)).toBe('dictation, the helper model, and image descriptions')
    setLang('de', { persist: false })
    expect(featureList(off)).toBe('Diktieren, das Helfer-Modell und Bildbeschreibungen')
  })

  it('Z-Image Turbo: change only a marked area, no reference photos', () => {
    const f = windowsFeatures()
    expect(editMode(f)).toBe('mask')
    expect(imageAbilities(f).references).toBe(false)
    expect(editMode(windowsFeatures({ images: { ...f.images, edit: false, inpaint: false } }))).toBe('none')
    expect(abilitiesText(imageAbilities(f))).toBe('start from a photo and change a marked area')
  })

  it('upscaling without the model: a reason per factor; a running check does not block', () => {
    const f = windowsFeatures()
    expect(upscaleProblem(f, 2)).toBe('Needs Real-ESRGAN (Models page)')
    const ready = windowsFeatures({ upscale: { ...ok, factors: { '2': true, '4': true } } })
    expect(upscaleProblem(ready, 2)).toBeNull()
    const checking = windowsFeatures({ upscale: { supported: true, available: false, reason: 'not_ready', detail: null, factors: { '2': false, '4': false } } })
    expect(upscaleProblem(checking, 4)).toBeNull()
    const off = windowsFeatures({ upscale: { supported: false, available: false, reason: 'platform', detail: null, factors: { '2': false, '4': false } } })
    expect(upscaleProblem(off, 4)).toBe('Not on Windows in this version')
    setLang('de', { persist: false })
    expect(upscaleProblem(f, 4)).toBe('Braucht Real-ESRGAN (Seite „Modelle“)')
  })
})

describe('engine builds and image models on the Models page', () => {
  it('reads the build from the catalog id', () => {
    expect(buildKind('llama.cpp-windows-x64-cuda-12.4')).toBe('cuda')
    expect(buildKind('sd.cpp-windows-x64-cuda12')).toBe('cuda')
    expect(buildKind('sd.cpp-linux-x64-vulkan')).toBe('vulkan')
    expect(buildKind('llama.cpp-linux-arm64-cpu')).toBe('cpu')
    expect(buildKind('llama.cpp-macos-arm64')).toBe('metal')
    expect(buildKind('llama.cpp-macos-x64-cpu')).toBe('cpu')
    expect(buildKind('drawthings-engine')).toBe('unknown')
    expect(buildText('vulkan')).toBe('Vulkan (graphics card)')
    setLang('de', { persist: false })
    expect(buildText('cpu')).toBe('Nur Prozessor (CPU)')
  })

  it('groups the builds by program: llama.cpp, then stable-diffusion.cpp; recommended, then CUDA, Vulkan, CPU', () => {
    const list = [
      engine('sd.cpp-windows-x64-cpu', 'sdcpp'),
      engine('llama.cpp-windows-x64-vulkan', 'llamacpp'),
      engine('sd.cpp-windows-x64-vulkan', 'sdcpp', { recommended: true }),
      engine('llama.cpp-windows-x64-cpu', 'llamacpp'),
      engine('sd.cpp-windows-x64-cuda12', 'sdcpp'),
      engine('llama.cpp-windows-x64-cuda-12.4', 'llamacpp', { recommended: true }),
      engine('llama.cpp-windows-x64-cuda-13.5', 'llamacpp'),
    ]
    const groups = engineGroups(list)!
    expect(groups.map((g) => g.backend)).toEqual(['llamacpp', 'sdcpp'])
    expect(groups[0].models.map((m) => m.id)).toEqual([
      'llama.cpp-windows-x64-cuda-12.4',
      'llama.cpp-windows-x64-cuda-13.5',
      'llama.cpp-windows-x64-vulkan',
      'llama.cpp-windows-x64-cpu',
    ])
    expect(groups[1].models.map((m) => m.id)).toEqual(['sd.cpp-windows-x64-vulkan', 'sd.cpp-windows-x64-cuda12', 'sd.cpp-windows-x64-cpu'])
  })

  it('the installed build of a program, recommended first', () => {
    const list = [
      engine('sd.cpp-linux-x64-cpu', 'sdcpp'),
      engine('sd.cpp-linux-x64-vulkan', 'sdcpp', { install: 'missing', state: 'not_installed' }),
      engine('llama.cpp-linux-x64-vulkan', 'llamacpp', { recommended: true }),
      engine('llama.cpp-linux-x64-cpu', 'llamacpp'),
    ]
    expect(installedBuild(list, 'sdcpp')?.id).toBe('sd.cpp-linux-x64-cpu')
    expect(installedBuild(list, 'llamacpp')?.id).toBe('llama.cpp-linux-x64-vulkan')
    expect(installedBuild(list, 'drawthings')).toBeNull()
  })

  it('"Use for images" only for an installed, not active sd.cpp image model with its engine', () => {
    const m = model({ id: 'flux.2-klein-4b-sdcpp' })
    expect(canUseForImages(m)).toBe(true)
    expect(actionsFor(m)).toEqual(['useForImages', 'verify', 'remove'])
    expect(canUseForImages(model({ active: true }))).toBe(false)
    expect(canUseForImages(model({ state: 'not_installed', install: 'missing' }))).toBe(false)
    expect(canUseForImages(model({ requires: [{ id: 'sd.cpp-windows-x64-vulkan', installed: false }] }))).toBe(false)
    // Draw Things has exactly one image model: never offered on the Mac
    expect(canUseForImages(model({ backend: 'drawthings' }))).toBe(false)
    expect(actionsFor(model({ backend: 'drawthings' }))).toEqual(['verify', 'remove'])
  })
})

it('names a start command that Windows does not refuse', () => {
  const on = (platform: string) => vi.spyOn(navigator, 'platform', 'get').mockReturnValue(platform)
  on('MacIntel')
  expect(startCommand()).toBe('./start.sh')
  on('Win32')
  expect(startCommand()).toBe('powershell -ExecutionPolicy Bypass -File .\\start.ps1')
  vi.restoreAllMocks()
})
