import { afterEach, describe, expect, it } from 'vitest'
import type { Model, ModelJob, Recommendations } from '../api/models'
import { setLang } from '../i18n'
import {
  actionsFor,
  applyEvent,
  canUseForChat,
  downloadOrder,
  etaText,
  fitLabel,
  fitReason,
  fitTone,
  formatBytes,
  formatPercent,
  formatRam,
  groupModels,
  isDamaged,
  jobErrorText,
  jobFraction,
  lacksSpace,
  progressLine,
  setProgress,
  shouldOnboard,
  stateLabel,
  stateTone,
} from './models'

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
    missing_bytes: 1_000_000_000,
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
    expect(formatBytes(20_429_166_969)).toBe('19 GB')
    expect(formatBytes(67_407_872)).toBe('64 MB')
    expect(formatBytes(1_280_835_840)).toBe('1.2 GB')
    expect(formatBytes(633_956_569_088)).toBe('590 GB')
    expect(formatBytes(5_300_000)).toBe('5.1 MB')
    expect(formatBytes(null)).toBe('–')
  })

  it('uses the German decimal mark in German', () => {
    setLang('de', { persist: false })
    expect(formatBytes(1_280_835_840)).toBe('1,2 GB')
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
      model({ id: 'img', role: 'image', roles: ['image'] }),
      model({ id: 'helper', role: 'helper', roles: ['helper', 'chat'] }),
      model({ id: 'whisper', role: 'dictation', roles: ['dictation'] }),
      model({ id: 'llama', role: 'engine', roles: ['engine'], fit: null }),
    ]
    const g = groupModels(list)
    expect(g.map((x) => x.id)).toEqual(['chat', 'image', 'extras', 'engines'])
    expect(g[0].models.map((m) => m.id)).toEqual(['rec', 'small', 'big'])
    expect(g[2].models.map((m) => m.id).sort()).toEqual(['helper', 'whisper'])
    expect(g[3].models[0].id).toBe('llama')
  })
})

describe('states and actions', () => {
  it('offers download for a model that is not installed', () => {
    expect(actionsFor(model())).toEqual(['download'])
    expect(actionsFor(model({ supported: false }))).toEqual([])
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
    const installed = model({ state: 'installed', install: 'complete', verified: true, missing_bytes: 0 })
    expect(canUseForChat(installed)).toBe(true)
    expect(actionsFor(installed)).toEqual(['useForChat', 'verify', 'remove'])
    expect(stateLabel(installed)).toBe('Installed and checked')
    expect(stateTone(installed)).toBe('ok')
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

  it('the active model cannot be removed, and a model without its engine cannot chat', () => {
    const active = model({ state: 'installed', install: 'complete', verified: true, active: true })
    expect(actionsFor(active)).toEqual(['verify'])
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
    expect(fitLabel('too_large')).toBe('Too large')
    expect(fitReason(model({ fit: { fit: 'too_large', reason: 'not_enough_memory', needed_bytes: 24e9 } }))).toBe(
      'Needs about 22 GB of memory; this computer does not have enough.',
    )
    setLang('de', { persist: false })
    expect(fitLabel('tight')).toBe('Knapp')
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
    expect(progressLine(m)).toBe('1.1 GB of 19 GB · 14 MB/s · about 22 min left')
    expect(progressLine(model({ state: 'paused', job: job({ state: 'paused', progress: 0.45 }) }))).toBe('1.1 GB of 19 GB')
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
        missing_bytes: 10,
        fits_disk: true,
        licenses: ['image'],
      },
      without_extras: { ids: [], chat: null, image: null, extras: [], engines: [], download_bytes: 0, missing_bytes: 0, fits_disk: true, licenses: [] },
      minimal: { ids: ['chat'], chat: 'chat', image: null, extras: [], engines: [], download_bytes: 1, missing_bytes: 1, fits_disk: true, licenses: [] },
    },
  } as unknown as Recommendations

  it('orders downloads engine, chat, image, extras and skips what is there or running', () => {
    const list = [model({ id: 'engine' }), model({ id: 'chat' }), model({ id: 'image', state: 'installed' }), model({ id: 'extra', state: 'queued' })]
    expect(downloadOrder(rec, 'recommended', list)).toEqual(['engine', 'chat'])
    expect(downloadOrder(rec, 'minimal', list)).toEqual(['chat'])
  })

  it('sums the progress of a set by size', () => {
    const list = [
      model({ id: 'engine', state: 'installed', size_bytes: 100 }),
      model({ id: 'chat', state: 'downloading', size_bytes: 300, job: job({ bytes_done: 150, bytes_total: 300 }) }),
      model({ id: 'image', state: 'queued', size_bytes: 600, missing_bytes: 600 }),
    ]
    const p = setProgress(list, ['engine', 'chat', 'image'])
    expect(p.bytesTotal).toBe(1000)
    expect(p.bytesDone).toBe(250)
    expect(p.fraction).toBe(0.25)
    expect(p.running).toBe(true)
    expect(p.done).toBe(false)
    expect(p.installed).toEqual(['engine'])
    const stopped = setProgress([model({ id: 'chat', state: 'paused', size_bytes: 10, missing_bytes: 4, job: job({ state: 'paused', bytes_done: 6, bytes_total: 10 }) })], ['chat'])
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
