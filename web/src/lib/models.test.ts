import { afterEach, describe, expect, it } from 'vitest'
import type { Model, ModelJob, Recommendations } from '../api/models'
import type { Status } from '../api/types'
import { setLang } from '../i18n'
import { loadingText } from './format'
import {
  actionsFor,
  applyEvent,
  canUseForChat,
  chatModelName,
  loadedModelName,
  shortModelName,
  PRESET_NAMES,
  downloadOrder,
  etaText,
  fitLabel,
  fitReason,
  fitTone,
  formatBytes,
  formatMemory,
  formatPercent,
  formatRam,
  groupModels,
  isDamaged,
  jobErrorText,
  jobFraction,
  lacksSpace,
  graphicsCard,
  heldBack,
  memoryNeed,
  nextPace,
  noImages,
  progressLine,
  purposeState,
  quickChat,
  roughTime,
  runsHere,
  setProgress,
  shouldOnboard,
  shownPresets,
  stateLabel,
  stateTone,
  suggestedModels,
} from './models'

describe('chatModelName', () => {
  const llm = { model: 'Gemma 3 12B', state: 'ready' } as Status['llm']
  it('names the active model, and nothing while none is chosen', () => {
    const models = (active_chat: string | null) => ({ active_chat }) as Status['models']
    expect(chatModelName({ llm, models: models('gemma') })).toBe('Gemma 3 12B')
    // the server reports its default model although none is installed
    expect(chatModelName({ llm, models: models(null) })).toBeNull()
    expect(chatModelName(null)).toBeNull()
    // another model answers for once: that one is in the memory
    expect(loadedModelName({ llm: { ...llm, guest: 'Other 4B' }, models: models('gemma') })).toBe('Other 4B')
    expect(loadedModelName({ llm: { ...llm, guest: null }, models: models('gemma') })).toBe('Gemma 3 12B')
  })
  it('keeps the size where there is little room: only it tells the models of a family apart', () => {
    expect(['Qwen3.5 9B', 'Qwen3.6 35B-A3B', 'Gemma 3 12B', 'Llama-3.2-3B-Instruct', 'Mistral'].map(shortModelName))
      .toEqual(['Qwen3.5 9B', 'Qwen3.6 35B', 'Gemma 12B', 'Llama-3.2-3B-Instruct', 'Mistral'])
  })
  it('stands in the loading line, else “The chat model”', () => {
    expect(loadingText(5, { name: 'Gemma 3 12B' })).toBe('Gemma 3 12B is loading · 5 s (up to ~1 min the first time)')
    expect(loadingText(5)).toBe('The chat model is loading · 5 s (up to ~1 min the first time)')
    setLang('de', { persist: false })
    expect(loadingText(5)).toContain('Das Chatmodell wird geladen')
    setLang('en', { persist: false })
  })
})

function job(over: Partial<ModelJob> = {}): ModelJob {
  return {
    kind: 'download',
    state: 'running',
    phase: 'download',
    file: 'a.bin',
    bytes_done: 1_200_000_000,
    bytes_total: 20_400_000_000,
    progress: 0.0588,
    speed_bps: 14_700_000,
    eta_seconds: 1320,
    error: null,
    started_at: null,
    finished_at: null,
    ...over,
  }
}

function model(over: Partial<Model> = {}): Model {
  return {
    id: 'm',
    name: 'Model',
    variant: 'Q4',
    role: 'chat',
    roles: ['chat'],
    format: 'gguf',
    backend: 'llamacpp',
    bundle: 'optional',
    required: false,
    vision: false,
    description: '',
    license: { id: 'apache-2.0', name: 'Apache License 2.0', url: 'https://example.invalid', requires_acceptance: false, accepted: false, accepted_at: null },
    size_bytes: 1_000_000_000,
    remaining_bytes: 1_000_000_000, missing_bytes: 1_000_000_000,
    min_ram_gb: 8,
    recommended_ram_gb: 16,
    platforms: ['macos-arm64'],
    supported: true,
    fit: { fit: 'good', reason: 'fits_unified', needed_bytes: 2e9 },
    recommended: false,
    requires: [],
    install: 'missing',
    verified: false,
    state: 'not_installed',
    job: null,
    active: false,
    files: [{ path: 'a.bin', size: 1e9, state: 'missing', present_bytes: 0, verified: false }],
    path: 'models/m',
    source: null,
    ...over,
  }
}

afterEach(() => setLang('en', { persist: false }))

describe('sizes and times', () => {
  it('formats sizes in the binary units the rest of Studio uses', () => {
    expect(formatBytes(20_429_166_969)).toBe('20 GB')
    expect(formatBytes(67_407_872)).toBe('67 MB')
    expect(formatBytes(1_280_835_840)).toBe('1.3 GB')
    expect(formatBytes(633_956_569_088)).toBe('634 GB')
    // The recommended set of a Mac with 32 GB: setup and README say 49 GB as well.
    expect(formatBytes(48_762_235_114)).toBe('49 GB')
    expect(formatMemory(34_359_738_368)).toBe('32 GB')
    expect(formatBytes(5_300_000)).toBe('5.3 MB')
    expect(formatBytes(null)).toBe('–')
  })

  it('uses the German decimal mark in German', () => {
    setLang('de', { persist: false })
    expect(formatBytes(1_280_835_840)).toBe('1,3 GB')
    expect(formatPercent(0.456)).toMatch(/^46\s?%$/)
  })

  it('names memory like the Mac does', () => {
    expect(formatRam(34_359_738_368)).toBe('32 GB')
    expect(formatRam(null)).toBe('–')
  })

  it('says remaining time in words', () => {
    expect(etaText(30)).toBe('under a minute left')
    expect(etaText(1320)).toBe('about 22 min left')
    expect(etaText(4800)).toBe('about 1 h 20 min left')
    expect(etaText(7200)).toBe('about 2 hours left')
    expect(etaText(null)).toBeNull()
  })
})

describe('groups', () => {
  it('sorts the catalog into chat, image, extras and engines; recommended first, then by size', () => {
    const list = [
      model({ id: 'big', size_bytes: 9e9 }),
      model({ id: 'small', size_bytes: 1e9 }),
      model({ id: 'rec', size_bytes: 20e9, recommended: true }),
      model({ id: 'wan', role: 'video', roles: ['video'] }),
      model({ id: 'img', role: 'image', roles: ['image'] }),
      model({ id: 'helper', role: 'helper', roles: ['helper', 'chat'] }),
      model({ id: 'whisper', role: 'dictation', roles: ['dictation'] }),
      model({ id: 'llama', role: 'engine', roles: ['engine'], fit: null }),
    ]
    const g = groupModels(list)
    expect(g.map((x) => x.id)).toEqual(['chat', 'image', 'video', 'voice', 'knowledge', 'engines'])
    expect(g[0].models.map((m) => m.id)).toEqual(['rec', 'helper', 'small', 'big'])
    expect(g[2].models[0].id).toBe('wan')
    expect(g[3].models.map((m) => m.id)).toEqual(['whisper'])
    expect(g[5].models[0].id).toBe('llama')
  })

  it('suggests a model where the catalog recommends none: what runs best here, moves a picture, speaks the language', () => {
    const video = (id: string, name: string, fit: 'good' | 'too_large' | 'cpu', over: Partial<Model> = {}) =>
      model({ id, name, role: 'video', roles: ['video'], fit: { fit, reason: '' }, ...over })
    const all = [
      video('t2v', 'Wan T2V', 'good', { size_bytes: 1 }), video('ti2v', 'Wan TI2V', 'good', { size_bytes: 9 }), video('huge', 'H3 I2V', 'too_large'),
      video('lips', 'Wav2Lip', 'good', { backend: 'wav2lip', size_bytes: 0 }),
      model({ id: 'kerstin', name: 'Kerstin · Deutsch', role: 'tts', roles: ['tts'] }), model({ id: 'lessac', name: 'Lessac · English', role: 'tts', roles: ['tts'] }),
      model({ id: 'pic', role: 'image', roles: ['image'], recommended: true }), model({ id: 'pic2', role: 'image', roles: ['image'] }),
    ]
    expect(suggestedModels(all, 'de')).toEqual(['ti2v', 'kerstin'])
    expect(suggestedModels(all, 'en')).toEqual(['ti2v', 'lessac'])
    expect(suggestedModels([video('slow', 'Wan', 'cpu')], 'en')).toEqual(['slow'])
    expect(suggestedModels([video('huge', 'H3', 'too_large')], 'en')).toEqual([])
    // without a graphics card the picture that is done first, not the model in use or the smaller one
    const image = (id: string, guide_seconds: number, over: Partial<Model>) => model({ id, role: 'image', roles: ['image'], fit: { fit: 'cpu', reason: 'cpu_only' }, guide_seconds, ...over })
    expect(suggestedModels([image('nine', 540, { active: true, size_bytes: 1 }), image('four', 240, { size_bytes: 2 })], 'en')).toEqual(['four'])
  })

  it('says how a model runs here, and warns only where a better choice stands beside it', () => {
    const on = (fit: Model['fit'], over: Partial<Model> = {}) => runsHere(model({ fit, ...over }))
    const cpu = { fit: 'cpu', reason: 'cpu_only' } as const
    expect(on({ fit: 'good', reason: 'fits_unified' })).toEqual({ tone: 'ok', text: 'Runs well here' })
    expect(on({ fit: 'cpu', reason: 'cpu_small' })).toEqual({ tone: 'ok', text: 'Runs here without a graphics card too' })
    expect(on(cpu)).toEqual({ tone: 'wait', text: 'Runs slowly here' })
    expect(on(cpu, { role: 'image', guide_seconds: 540 })).toEqual({ tone: 'neutral', text: 'One image takes about 9 min here' })
    expect(on(cpu, { role: 'video', guide_seconds: 10800 })).toEqual({ tone: 'neutral', text: 'One clip takes about 3 h here' })
    expect(on(cpu, { role: 'upscale' })!.tone).toBe('neutral')
    expect(on(null)).toBeNull()
  })

  it('says for every purpose whether it works here', () => {
    const image = (over: Partial<Model>) => model({ role: 'image', roles: ['image'], ...over })
    expect(purposeState([image({})], 'image').state).toBe('missing')
    // an upscaler alone makes no picture
    expect(purposeState([model({ role: 'upscale', roles: ['upscale'], state: 'installed' })], 'image').state).toBe('missing')
    expect(purposeState([image({ state: 'downloading', job: job({ progress: 0.4 }) })], 'image')).toEqual({ state: 'loading', percent: 0.4 })
    expect(purposeState([image({ state: 'installed' })], 'image').state).toBe('ready')
    expect(purposeState([model({ role: 'helper', roles: ['helper', 'chat'], state: 'installed' })], 'chat').state).toBe('ready')
  })
})

describe('states and actions', () => {
  it('offers download for a model that is not installed', () => {
    expect(actionsFor(model())).toEqual(['download'])
    expect(actionsFor(model({ supported: false }))).toEqual([])
    // an unpacked engine cannot be checked, so no button pretends to
    expect(actionsFor(model({ state: 'installed', install: 'complete' }))).toContain('verify')
    expect(actionsFor(model({ state: 'installed', install: 'complete', checkable: false }))).not.toContain('verify')
  })

  it('pauses or cancels a running download, resumes a paused one', () => {
    expect(actionsFor(model({ state: 'downloading', job: job(), install: 'partial' }))).toEqual(['pause', 'cancel'])
    expect(actionsFor(model({ state: 'paused', job: job({ state: 'paused' }), install: 'partial' }))).toEqual(['resume', 'cancel'])
    expect(actionsFor(model({ state: 'queued', job: job({ state: 'queued' }) }))).toEqual(['pause', 'cancel'])
  })

  it('a failed download can be retried, a damaged model downloaded again', () => {
    const failed = model({ state: 'failed', install: 'partial', job: job({ state: 'failed', error: { code: 'network', message: 'x' } }) })
    expect(actionsFor(failed)).toEqual(['retry', 'cancel'])
    const damaged = model({
      state: 'failed',
      install: 'complete',
      job: job({ kind: 'verify', state: 'failed', phase: 'verify', error: { code: 'verify_failed', message: 'x', files: ['a.bin'] } }),
    })
    expect(isDamaged(damaged)).toBe(true)
    expect(actionsFor(damaged)).toEqual(['downloadAgain', 'remove'])
    expect(stateLabel(damaged)).toBe('Damaged')
    expect(stateTone(damaged)).toBe('err')
  })

  it('an installed chat model can become the chat model, be checked and go to the Trash', () => {
    const installed = model({ state: 'installed', install: 'complete', verified: true, remaining_bytes: 0, missing_bytes: 0})
    expect(canUseForChat(installed)).toBe(true)
    expect(actionsFor(installed)).toEqual(['useForChat', 'verify', 'remove'])
    expect(stateLabel(installed)).toBe('Installed and checked')
    expect(stateTone(installed)).toBe('ok')
  })

  it('finished files of a canceled download can go to the Trash', () => {
    expect(actionsFor(model({ state: 'partial', install: 'partial' }))).toEqual(['downloadRest', 'remove'])
  })

  it('a model in use can go when it is the only one of its kind; otherwise another one has to be chosen first', () => {
    const installed = { state: 'installed', install: 'complete', verified: true, active: true } as const
    const chat = model({ ...installed, id: 'chat' }), image = model({ ...installed, id: 'image', role: 'image', roles: ['image'] })
    const spare = (role: 'chat' | 'image', over: Partial<Model> = {}) => model({ id: 'spare', role, roles: [role], state: 'installed', install: 'complete', ...over })
    for (const m of [chat, image]) expect(actionsFor(m)).toEqual(['verify', 'remove'])
    expect(heldBack(chat, [chat, image])).toBe(false)
    expect(heldBack(chat, [chat, spare('chat')])).toBe(true)
    expect(heldBack(image, [image, spare('image')])).toBe(true)
    expect(heldBack(image, [image, spare('chat')])).toBe(false)
    expect(heldBack(chat, [chat, spare('chat', { install: 'missing', state: 'not_installed' })])).toBe(false)
    // dictation and knowledge simply go without theirs afterwards
    for (const role of ['dictation', 'embedding'] as const) {
      const m = model({ ...installed, id: 'one', role, roles: [role] })
      expect(actionsFor(m)).toEqual(['verify', 'remove'])
      expect(heldBack(m, [m, { ...m, id: 'two', active: false }])).toBe(false)
    }
  })

  it('a complete model whose engine is missing offers the engine', () => {
    const m = model({ state: 'installed', install: 'complete', verified: true, requires: [{ id: 'llama', installed: false }] })
    expect(actionsFor(m)).toEqual(['downloadEngine', 'verify', 'remove'])
    expect(actionsFor({ ...m, supported: false })).toEqual(['verify', 'remove'])
  })

  it('a retired model (no longer used) can only go to the Trash', () => {
    const old = model({ role: 'embedding', roles: ['embedding'], state: 'installed', install: 'complete', verified: true, retired: true })
    expect(actionsFor(old)).toEqual(['remove'])
    expect(canUseForChat(old)).toBe(false)
    expect(stateLabel(old)).toBe('No longer used')
    expect(stateTone(old)).toBe('wait')
    expect(actionsFor({ ...old, state: 'partial', install: 'partial' })).toEqual(['remove'])
    expect(actionsFor({ ...old, state: 'not_installed', install: 'missing' })).toEqual([])
    setLang('de')
    expect(stateLabel(old)).toBe('Wird nicht mehr genutzt')
  })

  it('a model without its engine cannot chat', () => {
    const noEngine = model({ state: 'installed', install: 'complete', requires: [{ id: 'llama', installed: false }] })
    expect(canUseForChat(noEngine)).toBe(false)
    const image = model({ role: 'image', roles: ['image'], state: 'installed', install: 'complete' })
    expect(actionsFor(image)).toEqual(['verify', 'remove'])
  })

  it('an unverified install says so', () => {
    expect(stateLabel(model({ state: 'installed', install: 'complete' }))).toBe('Installed, not checked yet')
  })

  it('knows when the drive is too full', () => {
    expect(lacksSpace(model({ missing_bytes: 5e9 }), 4e9)).toBe(true)
    expect(lacksSpace(model({ missing_bytes: 1e9 }), 4e9)).toBe(false)
    expect(lacksSpace(model(), null)).toBe(false)
  })
})

describe('fit', () => {
  it('maps fit levels to the status trio and words', () => {
    expect(fitTone('good')).toBe('ok')
    expect(fitTone('tight')).toBe('wait')
    expect(fitTone('too_large')).toBe('err')
    expect(fitTone(null)).toBe('neutral')
    expect(fitLabel('too_large')).toBe('Too large for this computer')
    expect(fitReason(model({ fit: { fit: 'too_large', reason: 'not_enough_memory', needed_bytes: 24e9 } }))).toBe(
      'Needs about 22 GB of memory; this computer does not have enough.',
    )
    setLang('de', { persist: false })
    expect(fitLabel('tight')).toBe('Läuft, wird aber knapp')
  })
})

describe('progress', () => {
  it('reads the job fraction, or none for an unknown total', () => {
    expect(jobFraction(job({ progress: 0.5 }))).toBe(0.5)
    expect(jobFraction(job({ progress: null, bytes_done: 1, bytes_total: 4 }))).toBe(0.25)
    expect(jobFraction(job({ progress: null, bytes_total: 0 }))).toBeNull()
    expect(jobFraction(null)).toBeNull()
  })

  it('writes a progress line with size, speed and time left', () => {
    const m = model({ state: 'downloading', job: job() })
    expect(progressLine(m)).toBe('1.2 GB of 20 GB · 15 MB/s · about 22 min left')
    expect(progressLine(model({ state: 'paused', job: job({ state: 'paused', progress: 0.45 }) }))).toBe('1.2 GB of 20 GB')
    expect(progressLine(model({ state: 'verifying', job: job({ phase: 'verify', file: 'model.safetensors' }) }))).toBe('Checking model.safetensors …')
    expect(progressLine(model({ state: 'queued', job: job({ state: 'queued' }) }))).toBe('Starts after the download before it.')
  })

  it('translates job errors by code, with the server text as fallback', () => {
    expect(jobErrorText({ code: 'network', message: 'Die Verbindung …' })).toBe('The connection was lost. Resume to continue where it stopped.')
    expect(jobErrorText({ code: 'http', message: '', status: 503 })).toBe('The download server answered with error 503.')
    expect(jobErrorText({ code: 'verify_failed', message: '', files: ['a.bin', 'b.bin'] })).toBe(
      '2 files do not match the catalog: a.bin and b.bin. Download them again.',
    )
    expect(jobErrorText({ code: 'internal', message: 'The download failed: OSError' })).toBe('The download failed: OSError')
    // a code with a placeholder the server did not fill: its own text instead of "{file}"
    expect(jobErrorText({ code: 'checksum', message: 'Server text' })).toBe('Server text')
    expect(jobErrorText(null)).toBeNull()
  })

  it('merges a live event into the list', () => {
    const list = [model({ id: 'a' }), model({ id: 'b' })]
    const next = applyEvent(list, { id: 'b', state: 'downloading', install: 'partial', verified: false, job: job() })
    expect(next[0]).toBe(list[0])
    expect(next[1].state).toBe('downloading')
    expect(next[1].job?.bytes_done).toBe(1_200_000_000)
    const done = applyEvent(next, { id: 'b', state: 'installed', install: 'complete', verified: true, job: null })
    expect(done[1].missing_bytes).toBe(0)
    expect(applyEvent(list, { id: 'zz', state: 'installed', install: 'complete', verified: true, job: null })).toBe(list)
  })
})

describe('onboarding', () => {
  const rec = {
    presets: {
      recommended: {
        ids: ['engine', 'chat', 'image', 'extra'],
        chat: 'chat',
        image: 'image',
        extras: ['extra'],
        engines: ['engine'],
        download_bytes: 10,
        remaining_bytes: 10, missing_bytes: 10,
        fits_disk: true,
        licenses: ['image'],
      },
      without_extras: { ids: [], chat: null, image: null, extras: [], engines: [], download_bytes: 0, missing_bytes: 0, fits_disk: true, licenses: [] },
      minimal: { ids: ['chat'], chat: 'chat', image: null, extras: [], engines: [], download_bytes: 1, missing_bytes: 1, fits_disk: true, licenses: [] },
    },
  } as unknown as Recommendations

  it('orders downloads chat, image, extras, each after its engine, and skips what is there or running', () => {
    const list = [model({ id: 'engine' }), model({ id: 'chat' }), model({ id: 'image', requires: [{ id: 'engine', installed: false }] }), model({ id: 'extra' })]
    expect(downloadOrder(rec, 'recommended', list)).toEqual(['chat', 'engine', 'image', 'extra'])
    expect(downloadOrder(rec, 'recommended', [...list.slice(0, 2), model({ id: 'image', state: 'installed' }), model({ id: 'extra', state: 'queued' })])).toEqual(['chat', 'engine'])
    expect(downloadOrder(rec, 'minimal', list)).toEqual(['chat'])
  })

  it('loads a much smaller chat model of the set first', () => {
    const helper = (size: number) => [model({ id: 'chat', size_bytes: 1000 }), model({ id: 'image' }), model({ id: 'extra', roles: ['helper', 'chat'], size_bytes: size })]
    expect(downloadOrder(rec, 'recommended', helper(100))[0]).toBe('extra')
    expect(downloadOrder(rec, 'recommended', helper(900))[0]).toBe('chat')
    expect(quickChat(rec, 'minimal', helper(100))).toBeNull()
  })

  it('says roughly how long a download takes', () => {
    setLang('en', { persist: false })
    expect([1e6, 3.1e9, 20e9, 42e9].map((b) => roughTime(b))).toEqual(['1 min', '9 min', '55 min', '2 hours'])
  })

  it('hides "Without extras" only where it is the same as "Minimal"', () => {
    expect(shownPresets(rec)).toEqual(['recommended', 'minimal'])
    const plain = { ...rec.presets.without_extras, ids: ['chat'] }
    expect(shownPresets({ presets: { ...rec.presets, without_extras: plain } })).toEqual(['recommended', 'minimal'])
    expect(shownPresets({ presets: { ...rec.presets, without_extras: { ...plain, ids: ['chat', 'image'] } } })).toEqual(PRESET_NAMES)
  })

  it('says why a set has no images, but not where the system has no engine for them', () => {
    const on = (platform: string, ...fits: string[]) => noImages({ platform, presets: { ...rec.presets, recommended: { ...rec.presets.recommended, image: null } }, image: fits.map((fit) => ({ fit })) as never })
    expect(noImages({ platform: 'windows-x64', presets: rec.presets, image: [] })).toBeNull()
    expect(on('linux-x64', 'too_large', 'cpu')).toBe('processor')
    expect(on('windows-x64', 'too_large', 'partial')).toBe('slow')
    // a card helps a PC with little memory, but Studio uses none on a Mac or an arm64 PC
    expect(on('windows-x64', 'too_large')).toBe('memoryOrCard')
    expect(on('linux-x64', 'too_large')).toBe('memoryOrCard')
    expect(on('macos-arm64', 'too_large')).toBe('memory')
    expect(on('macos-x64', 'too_large')).toBe('memory')
    expect(on('linux-arm64', 'too_large')).toBe('memory')
    expect(on('windows-arm64', 'unsupported')).toBeNull()
    // the memory of this computer could not be read
    expect(on('windows-x64', 'unknown')).toBeNull()
    expect(on('windows-x64')).toBeNull()
  })

  it('shows the time left only after a while, and calmly', () => {
    const MB = 1e6
    let pace = nextPace(null, 10 * MB, 6000 * MB, 0)
    let left = 6000 * MB
    const shown: (number | null)[] = []
    const run = (seconds: number, speed: (s: number) => number) => {
      for (let s = 0; s < seconds; s++) {
        left -= speed(s)
        pace = nextPace(pace, speed(s), left, pace.at + 1000)
        if (pace.left !== shown.at(-1)) shown.push(pace.left)
      }
    }
    // a speed that swings between 5 and 15 MB/s: the time goes down minute by minute, never up
    run(300, (s) => (s % 2 ? 5 : 15) * MB)
    expect(shown).toEqual([null, 600, 540, 480, 420, 360, 300])
    // the last minute is said once
    const last = [70, 50, 41, 39, 44, 20].map((s) => (pace = nextPace({ ...pace, bps: MB }, MB, s * MB, pace.at + 1000)).left)
    expect(last).toEqual([60, 60, 60, 0, 0, 0])
    pace = { ...pace, bps: 10 * MB, left: 300 }
    // a lasting change shows
    run(60, () => 2 * MB)
    expect(pace.left).toBeGreaterThan(900)
  })

  it('sums the progress of a set by size', () => {
    const list = [
      model({ id: 'engine', state: 'installed', size_bytes: 100 }),
      model({ id: 'chat', state: 'downloading', size_bytes: 300, job: job({ bytes_done: 150, bytes_total: 300 }) }),
      model({ id: 'image', state: 'queued', size_bytes: 600, remaining_bytes: 600, missing_bytes: 600}),
    ]
    const p = setProgress(list, ['engine', 'chat', 'image'])
    expect(p.bytesTotal).toBe(1000)
    expect(p.bytesDone).toBe(250)
    expect(p.fraction).toBe(0.25)
    expect(p.running).toBe(true)
    expect(p.done).toBe(false)
    expect(p.installed).toEqual(['engine'])
    const stopped = setProgress([model({ id: 'chat', state: 'paused', size_bytes: 10, remaining_bytes: 4, missing_bytes: 4, job: job({ state: 'paused', bytes_done: 6, bytes_total: 10 }) })], ['chat'])
    expect(stopped.stopped).toBe(true)
    expect(stopped.bytesDone).toBe(6)
    const done = setProgress([model({ id: 'chat', state: 'installed' })], ['chat'])
    expect(done.done).toBe(true)
  })

  it('opens only on a fresh install that was not finished or set aside', () => {
    expect(shouldOnboard({ needs_setup: true }, false, false)).toBe(true)
    expect(shouldOnboard({ needs_setup: true }, true, false)).toBe(false)
    expect(shouldOnboard({ needs_setup: true }, false, true)).toBe(false)
    expect(shouldOnboard({ needs_setup: false }, false, false)).toBe(false)
    expect(shouldOnboard(null, false, false)).toBe(false)
  })
})

describe('memoryNeed', () => {
  const GB = 1024 ** 3
  const hw = (unified: boolean, vram: number | null) => ({
    ram_bytes: 32 * GB, budget: { gpu_bytes: null, ram_bytes: null, unified, kind: unified ? 'unified' : 'discrete' },
    gpus: [{ name: 'g', vendor: unified ? 'apple' : 'nvidia', vram_bytes: vram }],
  })
  const fit = (level: string, needed = 8 * GB) => ({ fit: level as 'good', reason: '', needed_bytes: needed })

  it('measures against the memory the model runs in', () => {
    expect(memoryNeed(fit('good'), hw(true, null))).toMatchObject({ total: 32 * GB, share: 0.25, graphics: false })
    expect(memoryNeed(fit('good'), hw(false, 16 * GB))).toMatchObject({ total: 16 * GB, share: 0.5, graphics: true })
    expect(memoryNeed({ ...fit('good'), reason: 'fits_unified' }, hw(false, 16 * GB))).toMatchObject({ total: 32 * GB, graphics: false }) // a voice computes on the processor
    expect(memoryNeed(fit('partial'), hw(false, 16 * GB))).toMatchObject({ total: 48 * GB, graphics: false })
    expect(memoryNeed(fit('cpu'), hw(false, 4 * GB))).toMatchObject({ total: 32 * GB, graphics: false })
    expect(memoryNeed(fit('too_large', 90 * GB), hw(true, null))!.share).toBe(1)
  })

  it('finds the graphics card, but takes no built-in graphics for one', () => {
    const gpus = [{ name: 'Radeon(TM) Graphics', vendor: 'amd', vram_bytes: GB / 2 }, { name: 'RX 7800', vendor: 'amd', vram_bytes: 16 * GB }]
    const budget = { gpu_bytes: 14 * GB, ram_bytes: 32 * GB, unified: false, kind: 'discrete' }
    expect(graphicsCard({ gpus, budget })?.name).toBe('RX 7800')
    expect(graphicsCard({ gpus: gpus.slice(0, 1), budget: { ...budget, gpu_bytes: 0, kind: 'cpu' } })).toBeNull()
    expect(graphicsCard(hw(true, null))).toBeNull()
  })

  it('says nothing when a number is missing', () => {
    expect(memoryNeed(fit('unsupported'), hw(true, null))).toBeNull()
    expect(memoryNeed(fit('good'), null)).toBeNull()
    expect(memoryNeed({ fit: 'good', reason: '' }, hw(true, null))).toBeNull()
  })
})
