// @vitest-environment jsdom
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Job, Nachtschicht, StudioImage } from '../api/types'
import { setLang } from '../i18n'
import { StudioProvider, useStudio } from '../state/studio'
import { ChatAuftraege, StoryboardPage } from './BigIdeas'
import { setDraft } from '../lib/drafts'
import { CompareSettings } from './Creative'
import { SelectionBar, TileMenu } from './GalleryTools'
import { ImageMode } from './ImageMode'
import { FailedCard } from './Jobs'
import { NachtschichtPage } from './NightShift'
import { Viewer } from './Viewer'

/* There is one way to render: no quality to choose, nothing is refined into a final. */

let host: HTMLElement
let root: Root
let sent: { url: string; body: Record<string, unknown> }[]
let answers: Record<string, unknown>
const no = () => {}
const QUALITY = /\bfinals?\b|\bdrafts?\b|refine|entw(u|ü)rf|verfeiner/i

const image = (over: Partial<StudioImage> = {}): StudioImage => ({
  id: 'one', sheet: 'B-0001', prompt: 'a red bridge', preset: 'entwurf', width: 1216, height: 896, seed: 7, steps: 8, job_id: 'job-one',
  created_at: '2026-12-16T12:00:00Z', url: '/media/one.png', thumb_url: '/media/one.png', ...over,
})
/** What an earlier version wrote: a final with a link to its draft. */
const old = () => ({ ...image({ id: 'old', sheet: 'B-0002', preset: 'final', steps: 40, art: 'verfeinern', source_image_id: 'one', strength: 0.55 }),
  final_id: 'old', draft: { id: 'one', url: '/media/one.png', sheet: 'B-0001' } }) as StudioImage

/** Everything a person can read or hear: text, labels and tooltips. */
const words = () => [document.body.textContent, ...[...document.querySelectorAll('[aria-label],[title],[placeholder]')]
  .flatMap((e) => ['aria-label', 'title', 'placeholder'].map((a) => e.getAttribute(a)))].join(' | ')
const button = (text: string) => [...document.querySelectorAll('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent ?? '').includes(text))!
const settle = () => act(async () => { await new Promise((ok) => setTimeout(ok, 30)) })
const show = async (node: ReactNode) => {
  await act(async () => root.render(<StudioProvider enabled={false}>{node}</StudioProvider>))
  await settle()
}

beforeEach(() => {
  setLang('en', { persist: false })
  localStorage.clear()
  sent = []
  answers = {}
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener: no, removeEventListener: no }))
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  vi.stubGlobal('IntersectionObserver', class { observe() {} unobserve() {} disconnect() {} })
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    if (init?.method === 'POST') {
      sent.push({ url, body: JSON.parse(String(init.body ?? '{}')) })
      return Response.json({ id: 'job-' + sent.length, state: 'wartet', prompt: 'a bridge', width: 1216, height: 896, preset: 'entwurf', created_at: '2026-12-16T12:00:00Z' })
    }
    const path = Object.keys(answers).find((p) => url.startsWith(p))
    return path ? Response.json(answers[path]) : Response.json({ detail: 'x' }, { status: 500 })
  })
  HTMLElement.prototype.showPopover = no
  HTMLElement.prototype.hidePopover = no
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  Element.prototype.animate = () => ({ cancel() {}, finished: Promise.resolve() }) as never
  Element.prototype.scrollIntoView = no
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  localStorage.clear()
  setLang('en', { persist: false })
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('ordering an image', () => {
  const mode = <ImageMode active filter="alle" stream={null} onOpenImage={no} showMenuButton={false} onOpenDrawer={no} onNewImage={no} onUsePrompt={no} />

  it('keeps the own words within reach after the helper wrote its version', async () => {
    const plain = fetch
    let failing = false
    vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => url !== '/api/prompt-helper' ? plain(url, init)
      : new Response(failing ? 'event: error\ndata: {"detail":"no memory"}\n\n' : 'event: done\ndata: {"prompt":"A red bridge at dawn"}\n\n', { headers: { 'Content-Type': 'text/event-stream' } }))
    localStorage.setItem('studio.draft.v2', JSON.stringify({ prompt: 'meine rote Brücke', seed: '' }))
    await show(mode)
    const field = () => host.querySelector<HTMLTextAreaElement>('#image-prompt')!
    const type = (text: string) => act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(field(), text)
      field().dispatchEvent(new Event('input', { bubbles: true }))
    })
    const improve = async () => { await act(async () => button('Improve').click()); await settle() }
    await improve()
    expect(field().value).toBe('A red bridge at dawn')
    await type('A red bridge at dusk')
    // A run that fails takes neither the text nor the way back
    failing = true
    await improve()
    expect(field().value).toBe('A red bridge at dusk')
    // Nor does a second one that works: the own words are what the person wrote, not the changed suggestion
    failing = false
    await improve()
    expect(field().value).toBe('A red bridge at dawn')
    await act(async () => button('Back to my own words').click())
    expect(field().value).toBe('meine rote Brücke')
    expect(button('Back to my own words')).toBeUndefined()
    // Every version stays in the history of the arrow key
    expect(JSON.parse(localStorage.getItem('studio.promptHistory.v1')!)).toEqual(['A red bridge at dawn', 'A red bridge at dusk', 'meine rote Brücke'])
    await improve()
    await type('')
    expect(button('Back to my own words')).toBeUndefined()
  })

  it('gives a picture from an own photo the shape of the photo and says what another shape leaves out', async () => {
    const plain = fetch
    vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => url.startsWith('/api/vorlagen?')
      ? Response.json({ id: 'v-1', name: 'me.jpg', url: '/api/vorlagen/v-1/bild', width: 900, height: 1600 }) : plain(url, init))
    localStorage.setItem('studio.draft.v2', JSON.stringify({ prompt: 'a bridge', seed: '' }))
    await show(mode)
    const size = () => host.querySelector<HTMLSelectElement>('.composer select')!.value
    const drop = new Event('drop', { bubbles: true, cancelable: true })
    Object.assign(drop, { dataTransfer: { types: ['Files'], files: [new File(['x'], 'me.jpg', { type: 'image/jpeg' })] } })
    await act(async () => { host.querySelector('.composer')!.dispatchEvent(drop) })
    await settle()
    expect(size()).toBe('768x1344')
    const card = () => host.querySelector('.vorlage')!
    expect(card().textContent).toContain('The whole photo is in the picture.')
    expect(card().querySelector('.vorlage__part')).toBeNull()
    // A wide shape on purpose: head and feet are dimmed, and the way back is one click
    await act(async () => {
      const select = host.querySelector<HTMLSelectElement>('.composer select')!
      select.value = '1216x896'
      select.dispatchEvent(new Event('change', { bubbles: true }))
    })
    expect(card().textContent).toContain('falls away at the top and bottom')
    expect(parseInt(card().querySelector<HTMLElement>('.vorlage__part')!.style.height)).toBe(41)
    await act(async () => button('Use the shape that fits').click())
    expect(size()).toBe('768x1344')
    expect(card().querySelector('.vorlage__part')).toBeNull()
  })

  it('gives back the format from before the photo when the photo is gone, unless another one was picked', async () => {
    const plain = fetch
    vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => url.startsWith('/api/vorlagen?')
      ? Response.json({ id: 'v-1', name: 'me.jpg', url: '/api/vorlagen/v-1/bild', width: 900, height: 1600 }) : plain(url, init))
    localStorage.setItem('studio.draft.v2', JSON.stringify({ prompt: 'a bridge', seed: '', width: 1216, height: 896 }))
    await show(mode)
    const select = () => host.querySelector<HTMLSelectElement>('.composer select')!
    const photo = async () => {
      const drop = new Event('drop', { bubbles: true, cancelable: true })
      Object.assign(drop, { dataTransfer: { types: ['Files'], files: [new File(['x'], 'me.jpg', { type: 'image/jpeg' })] } })
      await act(async () => { host.querySelector('.composer')!.dispatchEvent(drop) })
      await settle()
      expect(select().value).toBe('768x1344')
    }
    const role = (text: string) => act(async () => [...host.querySelectorAll<HTMLElement>('.vorlage label, .vorlage [role=radio]')].find((e) => e.textContent!.trim() === text)!.click())
    const remove = () => act(async () => button('Remove photo').click())
    await photo()
    await photo() // another one in its place
    await remove()
    expect(select().value).toBe('1216x896')
    await photo()
    await role('As inspiration')
    expect(select().value).toBe('1216x896')
    await role('Change it')
    expect(select().value).toBe('768x1344')
    // the photo does not survive a reload, and neither does its shape, in an earlier version as little as in this one
    expect(JSON.parse(localStorage.getItem('studio.draft.v2')!)).toMatchObject({ width: 1216, height: 896 })
    expect(localStorage.getItem('studio.draft.v2')).not.toContain('sizeBefore')
    await act(async () => root.unmount())
    root = createRoot(host)
    await show(mode)
    expect(host.querySelector('.vorlage')).toBeNull()
    expect(select().value).toBe('1216x896')
    await photo()
    await act(async () => { select().value = '1024x1024'; select().dispatchEvent(new Event('change', { bubbles: true })) })
    await remove()
    expect(select().value).toBe('1024x1024')
  })

  it.each(['en', 'de'] as const)('offers no quality choice and sends the one preset, whatever was stored (%s)', async (lang) => {
    setLang(lang, { persist: false })
    localStorage.setItem('studio.draft.v2', JSON.stringify({ prompt: 'a bridge', preset: 'final', seed: '' }))
    await show(mode)
    const composer = host.querySelector('.composer')!
    expect(composer.querySelector('.seg, [role=radiogroup]')).toBeNull()
    expect(words()).not.toMatch(QUALITY)
    await act(async () => { composer.querySelector<HTMLButtonElement>('.composer__go')!.click() })
    await settle()
    const jobs = sent.filter((s) => s.url === '/api/jobs')
    expect(jobs).toHaveLength(1)
    expect(jobs[0].body.preset).toBe('entwurf')
  })

  it('expert settings send steps and guidance with the one preset', async () => {
    localStorage.setItem('studio.imageProfile', JSON.stringify({ size: 'quer', seed: 5, quality: true, count: 1, when: '', detail: 10, denoise: 0, steps: 40, guidance: 4 }))
    setDraft('work.prompt', 'a bridge')
    await show(<CompareSettings busy={false} perform={async (task) => { await task(new AbortController().signal) }} />)
    expect(words()).not.toMatch(QUALITY)
    const range = (text: string) => [...host.querySelectorAll('label')].find((l) => l.textContent!.startsWith(text))!.querySelector('input')!
    // the stored steps and guidance were for the former model: back to the recommendation
    expect([range('Steps').value, range('How closely').value]).toEqual(['3', '9'])
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(range('Steps'), '12')
      range('Steps').dispatchEvent(new Event('input', { bubbles: true }))
    })
    await act(async () => { button('Only with my settings').click() })
    await settle()
    expect(sent.at(-1)).toMatchObject({ url: '/api/jobs', body: { preset: 'entwurf', seed: 5, tuning: { detail: 10, steps: 12 } } })
  })
})

describe('no final or refine action', () => {
  it.each([['a new image', image], ['an old final', old]])('in the viewer of %s', async (_, make) => {
    await show(<Viewer list={[make()]} index={0} onIndex={no} onClose={no} onUsePrompt={no} onOpenId={no} onOpenImage={no} />)
    expect(document.querySelector('.viewer img')).not.toBeNull()
    expect(words()).not.toMatch(QUALITY)
    const facts = document.querySelector('.specs')!.textContent
    expect(facts).toContain('Steps' + make().steps)
    expect(facts).toContain(make().preset === 'final' ? 'Qwen Image 2.1' : 'Qwen Image 2.1 Turbo')
    // the former shortcuts do nothing
    for (const key of ['e', 'v']) await act(async () => { document.body.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true })) })
    expect(sent).toEqual([])
    expect(document.querySelector('.compare')).toBeNull()
  })

  it.each([['a new image', image], ['an old final', old]])('in the gallery menu of %s', async (_, make) => {
    await show(<TileMenu target={{ img: make(), x: 0, y: 0, from: null }} selection={null} selected={false}
      onClose={no} onOpen={no} onUsePrompt={no} onToggleSelect={no} onClearSelection={no} onMove={no} onTrashed={no} />)
    expect(button('New picture with this description')).toBeDefined()
    expect(button('More like this')).toBeDefined()
    expect(words()).not.toMatch(QUALITY)
  })

  it('for several selected images', async () => {
    await show(<><SelectionBar ids={['one', 'old']} allCount={3} onSelectAll={no} onClear={no} onMove={no} onTrashed={no} />
      <TileMenu target={{ img: old(), x: 0, y: 0, from: null }} selection={['one', 'old']} selected
        onClose={no} onOpen={no} onUsePrompt={no} onToggleSelect={no} onClearSelection={no} onMove={no} onTrashed={no} /></>)
    expect(host.querySelector('.select-bar')).not.toBeNull()
    expect(words()).not.toMatch(QUALITY)
  })

  it('in a chat card, neither ordered nor suggested', async () => {
    answers['/api/images/one'] = image()
    await show(<ChatAuftraege chatId="c" messageId="m" zuViele={2} auftraege={[
      { job_id: 'job-one', state: 'fertig', image_id: 'one', prompt: 'a red bridge', sheet: 'B-0001' },
      { job_id: null, state: 'vorschlag', image_id: null, prompt: 'a blue bridge', sheet: null },
    ] as never} />)
    expect(button('View')).toBeDefined()
    expect(button('Order image')).toBeDefined()
    expect(words()).not.toMatch(QUALITY)
  })

  it.each([['text', true], ['verfeinern', false]])('a failed job of the kind %s can be tried again: %s', async (art, again) => {
    await show(<FailedCard onDismiss={no} jobs={[{ id: 'j', sheet: 'B-0003', state: 'fehler', art, preset: 'final', prompt: 'a bridge', width: 1216, height: 896, error: 'stopped' } as Job]} />)
    expect(!!button('Try again')).toBe(again)
    expect(words()).not.toMatch(QUALITY)
  })

  it('in a storyboard: the tile has one button, for a new roll', async () => {
    answers['/api/storyboards/s'] = { id: 's', titel: 'Clock', geschichte: 'x', state: 'fertig', planning: false, width: 1216, height: 896, format: 'quer', stil: '', seed: 1,
      shots: [{ id: 'a', nummer: 1, titel: 'Workshop', beschreibung: '', prompt: 'a workshop', job_id: 'job-one', image_id: 'one', image: image(), state: 'fertig', sheet: 'B-0001', error: null }] }
    await show(<StoryboardPage active id="s" showMenuButton={false} onOpenDrawer={no} onOpen={no} />)
    const sheet = [...host.querySelectorAll<HTMLElement>('[role=radio], button, input')].find((e) => (e.closest('label') ?? e).textContent?.trim() === 'Images')
    if (!host.querySelector('.sb-tile')) await act(async () => sheet!.click())
    const buttons = [...host.querySelectorAll('.sb-tile__cap button')]
    expect(buttons.map((b) => b.getAttribute('aria-label'))).toEqual(['Make image 1 again'])
    expect(words()).not.toMatch(QUALITY)
    await act(async () => (buttons[0] as HTMLButtonElement).click())
    expect(sent[0].body).toMatchObject({ shot_ids: ['a'], neuer_seed: true })
  })
})

describe('an old gallery image', () => {
  it('shows as a plain image, without a pair or a quality', async () => {
    answers['/api/images'] = { images: [old(), image()], next_cursor: null, total: 2, counts: { alle: 2, favoriten: 0, papierkorb: 0 } }
    const urls: string[] = []
    const real = globalThis.fetch
    vi.stubGlobal('EventSource', class { addEventListener() {} removeEventListener() {} close() {} })
    vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => { urls.push(url); return real(url, init) })
    await act(async () => root.render(<StudioProvider enabled>
      <ImageMode active filter="alle" stream={null} onOpenImage={no} showMenuButton={false} onOpenDrawer={no} onNewImage={no} onUsePrompt={no} />
    </StudioProvider>))
    await settle()
    expect([...host.querySelectorAll('.feed [data-image-id]')].map((e) => e.getAttribute('data-image-id')).sort()).toEqual(['old', 'one'])
    expect(host.querySelector('.is-pair')).toBeNull()
    expect(host.querySelector('.feed')!.textContent).not.toMatch(QUALITY)
    expect(urls.filter((u) => u.startsWith('/api/images')).join(' ')).not.toMatch(/stapeln|preset/)
  })
})

describe('with live events', () => {
  let tell: (name: string, data: unknown) => void
  const live = async (also?: ReactNode) => {
    const heard: Record<string, (e: { data: string }) => void> = {}
    tell = (name, data) => heard[name]({ data: JSON.stringify(data) })
    vi.stubGlobal('EventSource', class { addEventListener(name: string, listen: (e: { data: string }) => void) { heard[name] = listen } removeEventListener() {} close() {} })
    await act(async () => root.render(<StudioProvider enabled>
      <ImageMode active filter="alle" stream={null} onOpenImage={no} showMenuButton={false} onOpenDrawer={no} onNewImage={no} onUsePrompt={no} />
      {also}
    </StudioProvider>))
    await settle()
  }

  it.each([1, 4])('shows an order that fails before its answer arrives as failed (%i)', async (variants) => {
    answers['/api/images'] = { images: [image()], next_cursor: null, total: 1, counts: { alle: 1, favoriten: 0, papierkorb: 0 } }
    answers['/api/jobs'] = []
    localStorage.setItem('studio.draft.v2', JSON.stringify({ prompt: 'a lighthouse', seed: '', variants }))
    const order = (n: number, over = {}) => ({ id: 'job-' + n, sheet: 'B-000' + n, state: 'wartet', prompt: 'a lighthouse', width: 1216, height: 896, seed: n, preset: 'entwurf', created_at: new Date().toISOString(), ...over })
    const all = Array.from({ length: variants }, (_, i) => order(i + 1))
    const plain = fetch
    vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
      if (init?.method !== 'POST') return plain(url, init)
      act(() => all.forEach((job) => tell('job', { ...job, state: 'fehler', error: 'The engine ended at once.', finished_at: new Date().toISOString() })))
      return Response.json(variants === 1 ? all[0] : { jobs: all })
    })
    await live()
    await act(async () => host.querySelector<HTMLButtonElement>('.composer__go')!.click())
    await settle()
    expect(host.querySelector('.feed__failed')!.textContent).toContain('The engine ended at once.')
    expect(host.querySelector('.feed__now')).toBeNull()
  })

  it('selects all images of the view, also those that are not loaded yet', async () => {
    const ids = Array.from({ length: 49 }, (_, i) => 'i' + (99 - i))
    const plain = fetch
    vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
      if (!url.startsWith('/api/images?')) return plain(url, init)
      const q = new URL(url, 'http://x').searchParams, rest = ids.filter((id) => !q.get('cursor') || id < q.get('cursor')!)
      const page = rest.slice(0, Number(q.get('limit')))
      return Response.json({ images: page.map((id) => image({ id, job_id: id })), next_cursor: page.length < rest.length ? page.at(-1) : null, total: 49, counts: { alle: 49, favoriten: 0, papierkorb: 0 } })
    })
    await live()
    const count = () => host.querySelector('.select-bar__count')?.textContent
    await act(async () => { host.querySelector('.feed [data-image-id]')!.dispatchEvent(new MouseEvent('click', { bubbles: true, ctrlKey: true })) })
    expect(count()).toBe('1 selected')
    await act(async () => button('Select all').click())
    await settle()
    expect(count()).toBe('49 selected')
    expect(button('Select all')).toBeUndefined()
  })

  describe('with projects', () => {
    const GARDEN = 'p-aaaaaaaaaa', WEDDING = 'p-bbbbbbbbbb'
    let where: Record<string, string | null>
    let hold: Promise<void> | null
    let open: (projekt: string | null) => void
    const Switch = () => { const { setView } = useStudio(); open = (projekt) => setView({ projekt }); return null }
    const count = () => host.querySelector('.select-bar__count')?.textContent
    const all = async () => { await act(async () => { window.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', code: 'KeyA', ctrlKey: true, metaKey: false })) }); await settle() }

    beforeEach(() => {
      where = Object.fromEntries(Array.from({ length: 450 }, (_, i) => ['i' + (999 - i), i < 250 ? GARDEN : null]))
      hold = null
      answers['/api/projekte'] = { projekte: [{ id: GARDEN, name: 'Garden', chats: 0, bilder: 250 }, { id: WEDDING, name: 'Wedding', chats: 0, bilder: 0 }] }
      const plain = fetch
      vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
        if (url === '/api/projekte/zuordnen') {
          const { projekt_id, image_ids } = JSON.parse(String(init!.body))
          for (const id of image_ids) where[id] = projekt_id
          return Response.json({ projekt_id, chats: [], images: image_ids })
        }
        if (!url.startsWith('/api/images?')) return plain(url, init)
        const q = new URL(url, 'http://x').searchParams, cursor = q.get('cursor'), project = q.get('projekt')
        if (cursor && hold) await hold
        const mine = Object.keys(where).filter((id) => !project || where[id] === project), rest = mine.filter((id) => !cursor || id < cursor)
        const page = rest.slice(0, Number(q.get('limit')))
        return Response.json({ images: page.map((id) => image({ id, job_id: id, projekt_id: where[id] })), next_cursor: page.length < rest.length ? page.at(-1) : null,
          total: mine.length, counts: { alle: mine.length, favoriten: 0, papierkorb: 0 } })
      })
    })

    it('takes what was moved out of the open project off the page, without waiting for the live events', async () => {
      localStorage.setItem('studio.projekt', GARDEN)
      await live()
      const title = () => host.querySelector('.images .pane-head__title')!.textContent
      expect(title()).toBe('All images: 250')
      await all()
      expect(count()).toBe('250 selected')
      await act(async () => button('Add to project').click())
      await act(async () => host.querySelector<HTMLInputElement>(`input[value=${WEDDING}]`)!.click())
      await act(async () => host.querySelector<HTMLButtonElement>('.pj-pick [type=submit]')!.click())
      await settle()
      expect(host.querySelectorAll('.feed [data-image-id]')).toHaveLength(0)
      expect(title()).toBe('All images')
    })

    it('ends the selection when another project is opened while the rest is still loading', async () => {
      let go = no
      await live(<Switch />)
      hold = new Promise<void>((ok) => { go = ok })
      await all()
      expect(count()).toBe('40 selected')
      await act(async () => open(GARDEN))
      go()
      await settle()
      await settle()
      expect(host.querySelectorAll('.feed [data-image-id]').length).toBeGreaterThan(0)
      expect(count()).toBeUndefined()
    })
  })
})

describe('night shift', () => {
  const tile = (nummer: number, over = {}) => ({ nummer, prompt_index: 0, job_id: 'job-' + nummer, sheet: 'B-000' + nummer, seed: nummer, state: 'fertig',
    image_id: 'i' + nummer, image: image({ id: 'i' + nummer, sheet: 'B-000' + nummer }), error: null, punkte: 5, grund: null, ...over })
  const shift = (over: Partial<Nachtschicht>) => ({ id: 'n', titel: 'Bridges', phase: 'fertig', start: 'nacht', format: 'quer', width: 1216, height: 896, finals: 2,
    projekt_id: null, prompts: [{ prompt: 'a bridge', anzahl: 3 }], hinweis: null, bewertung: { modus: 'qwen' }, entwuerfe: [], bewertet_laeuft: false, min_punkte: 5,
    restdauer_sekunden: 0, gesehen: true, created_at: '2026-12-16T12:00:00Z', started_at: null, rated_at: null, finished_at: null, ...over })
  const page = (id: string | null) => <NachtschichtPage active id={id} showMenuButton={false} onOpenDrawer={no} onOpen={no} />
  const section = (id: string) => host.querySelector(`[aria-labelledby="${id}"]`)
  const sheets = (id: string) => [...section(id)!.querySelectorAll('.sb-tile__title')].map((e) => e.textContent)

  it('shows the picked images first, best rated on top, and marks them among all images', async () => {
    answers['/api/nachtschicht/n'] = shift({
      entwuerfe: [tile(1, { punkte: 7, auswahl: true }), tile(2), tile(3, { punkte: 9, auswahl: true })] as never,
      zahlen: { entwuerfe: 3, fertig: 3, laufend: 0, fehler: 0, bewertet: 3, auswahl: 2, finals: 0, finals_fertig: 0 },
    })
    await show(page('n'))
    expect(section('ns-best')!.querySelector('h2')!.textContent).toBe('Best images')
    expect(sheets('ns-best')).toEqual(['B-0003', 'B-0001'])
    expect(sheets('ns-all')).toEqual(['B-0003', 'B-0001', 'B-0002'])
    expect(section('ns-all')!.querySelectorAll('.ns-tile__pick')).toHaveLength(2)
    expect(host.querySelector('.ns-summary')!.textContent).toContain('2 picked')
    expect(words()).not.toMatch(QUALITY)
  })

  it.each(['finals_auftraege', 'final_auftraege'])('shows the second renders of an old run under the best images (%s)', async (key) => {
    const again = { job_id: 'job-9', sheet: 'B-0009', nummer: 1, source_image_id: 'i1', state: 'fertig', image_id: 'i9', image: image({ id: 'i9', sheet: 'B-0009', preset: 'final' }),
      error: null, punkte: 7, grund: null, prompt_index: 0 }
    answers['/api/nachtschicht/n'] = shift({ [key]: [again], entwuerfe: [tile(1, { punkte: 7, final: true }), tile(2)] as never,
      zahlen: { entwuerfe: 2, fertig: 2, laufend: 0, fehler: 0, bewertet: 2, finals: 1, finals_fertig: 1 } })
    await show(page('n'))
    expect(sheets('ns-best')).toEqual(['B-0009'])
    expect(section('ns-best')!.querySelector('img')).not.toBeNull()
    expect(sheets('ns-all')).toEqual(['B-0001', 'B-0002'])
    expect(host.querySelector('.ns-summary')!.textContent).toContain('1 picked')
    expect(words()).not.toMatch(QUALITY)
  })

  it('has no best section while nothing is picked', async () => {
    answers['/api/nachtschicht/n'] = shift({ phase: 'entwuerfe', entwuerfe: [tile(1, { punkte: null })] as never,
      zahlen: { entwuerfe: 3, fertig: 1, laufend: 1, fehler: 0, bewertet: 0 } })
    await show(page('n'))
    expect(section('ns-best')).toBeNull()
    expect(section('ns-all')!.querySelector('h2')!.textContent).toBe('All images')
    expect(host.querySelector('[role=progressbar]')!.getAttribute('aria-valuenow')).toBe('17')
  })

  it('asks how many of the best to pick when the chat model can look at images', async () => {
    answers['/api/status'] = { llm: { state: 'unloaded', vision: true } }
    vi.stubGlobal('EventSource', class { addEventListener() {} removeEventListener() {} close() {} })
    await act(async () => root.render(<StudioProvider enabled>{page(null)}</StudioProvider>))
    await settle()
    expect(host.textContent).toContain('Pick out the best')
    expect(words()).not.toMatch(QUALITY)
    await act(async () => setLang('de', { persist: false }))
    await settle()
    expect(host.textContent).toContain('Die besten heraussuchen')
    expect(words()).not.toMatch(QUALITY)
  })

  it('does not ask it when nobody can rate the images', async () => {
    await show(page(null))
    expect(host.querySelector('.ns-new')).toBeTruthy()
    expect(host.textContent).not.toContain('Pick out the best')
  })
})
