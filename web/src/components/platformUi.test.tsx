// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import type { Features, FeatureState, Status } from '../api/types'
import { setLang } from '../i18n'

/*
 * Windows and Linux (2.0): features this computer does not have show a reason instead of a dead
 * control, and the Mac keeps its interface. useStudio is replaced by a plain value per test.
 */

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const studio: { status: Partial<Status> | null; connection: string } = { status: null, connection: 'online' }

vi.mock('../state/studio', async (importOriginal) => {
  const real = await importOriginal<typeof import('../state/studio')>()
  return { ...real, useStudio: () => studio }
})

// the browser can record (jsdom has no MediaRecorder): only the platform decides here
vi.mock('../lib/dictation', async (importOriginal) => {
  const real = await importOriginal<typeof import('../lib/dictation')>()
  return { ...real, canDictate: () => true }
})

const { DictateChip } = await import('./Dictation')
const { PlatformSection } = await import('./PlatformInfo')

const ok: FeatureState = { supported: true, available: true, reason: null, detail: null }
const macOnly: FeatureState = { supported: false, available: false, reason: 'platform', detail: null }

function windows(): Features {
  return {
    platform: { os: 'windows', arch: 'x64', key: 'windows-x64', apple_silicon: false },
    chat: { ...ok, backend: 'llamacpp' },
    images: { supported: true, available: false, reason: 'model_missing', detail: null, engine: 'sdcpp', model: null, img2img: true, edit: true, inpaint: true, references: true },
    upscale: { supported: true, available: false, reason: 'model_missing', detail: null, factors: { '2': false, '4': false } },
    knowledge: { supported: true, available: false, reason: 'engine_missing', detail: null, backend: 'llamacpp' },
    dictation: macOnly,
    helper: macOnly,
    describe: macOnly,
  }
}

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  setLang('en', { persist: false })
  studio.status = null
})

function Chip() {
  return <DictateChip inputRef={{ current: null }} onInsert={() => {}} label="Dictate message" />
}

describe('dictation chip', () => {
  it('on Windows: a focusable, aria-disabled chip that says why, in both languages', () => {
    studio.status = { diktat: { model: 'Whisper', state: 'fehlt', available: false }, features: windows() }
    act(() => root.render(<Chip />))
    const btn = host.querySelector('button')!
    expect(btn.getAttribute('aria-disabled')).toBe('true')
    expect(btn.disabled).toBe(false)
    expect(btn.getAttribute('aria-label')).toBe('Dictation (needs a Mac)')
    const desc = document.getElementById(btn.getAttribute('aria-describedby')!)
    expect(desc?.textContent).toBe('Dictation needs a Mac with Apple silicon in this version of Cloudfree Studio.')

    act(() => setLang('de', { persist: false }))
    expect(btn.getAttribute('aria-label')).toBe('Diktieren (braucht einen Mac)')
    expect(document.getElementById(btn.getAttribute('aria-describedby')!)?.textContent).toContain('Mac mit Apple-Chip')
  })

  it('on a Mac without the Whisper model: nothing, as before', () => {
    studio.status = {
      diktat: { model: 'Whisper', state: 'fehlt', available: false },
      features: { ...windows(), platform: { os: 'macos', arch: 'arm64', key: 'macos-arm64', apple_silicon: true }, dictation: { ...ok, available: false, reason: 'model_missing' } },
    }
    act(() => root.render(<Chip />))
    expect(host.querySelector('button')).toBeNull()
  })

  it('on a Mac with Whisper: the microphone, without a reason', () => {
    studio.status = { diktat: { model: 'Whisper', state: 'unloaded', available: true } }
    act(() => root.render(<Chip />))
    const btn = host.querySelector('button')!
    expect(btn.getAttribute('aria-label')).toBe('Dictate message')
    expect(btn.getAttribute('aria-disabled')).toBeNull()
  })
})

describe('what runs on this computer (settings)', () => {
  it('every feature with its state; reasons for the rest; the Models page when a download helps', () => {
    studio.status = { features: windows() }
    act(() => root.render(<PlatformSection status={studio.status as Status} active={false} />))
    expect(host.querySelector('h2')?.textContent).toBe('What runs on this computer')
    const rows = [...host.querySelectorAll('dl > div')].map((d) => [d.querySelector('dt')?.textContent, d.querySelector('dd')?.textContent])
    expect(rows.map((r) => r[0])).toEqual(['Chat', 'Images', 'Upscaling', 'Knowledge search', 'Dictation', 'Helper model', 'Image descriptions'])
    expect(rows[0][1]).toContain('Ready')
    expect(rows[1][1]).toContain('Images need an image model. Download one on the Models page.')
    expect(rows[3][1]).toContain('needs the llama.cpp engine')
    expect(rows[4][1]).toContain('Not on Windows in this version')
    expect([...host.querySelectorAll('button')].map((b) => b.textContent)).toEqual(['Open Models'])

    act(() => setLang('de', { persist: false }))
    expect(host.querySelector('h2')?.textContent).toBe('Was auf diesem Computer läuft')
    expect(host.textContent).toContain('In dieser Version nicht unter Windows')
    expect(host.querySelector('button')?.textContent).toBe('Modelle öffnen')
  })

  it('shows nothing without features (an older server)', () => {
    studio.status = {}
    act(() => root.render(<PlatformSection status={studio.status as Status} active={false} />))
    expect(host.textContent).toBe('')
  })
})
