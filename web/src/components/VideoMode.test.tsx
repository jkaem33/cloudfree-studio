// @vitest-environment jsdom
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Video, VideoList } from '../api/videos'
import { setLang } from '../i18n'
import { setShortcut } from '../lib/shortcuts'
import { anyUnsaved } from '../lib/unsaved'
import { VIDEO_EVENT, loadVideos, showShelf } from '../state/videos'
import { filmSeconds, guessClip, sizeFor } from '../lib/videoDraft'
import { useVideoProgress } from './VideoList'
import { VideoMode, type VideoModeProps } from './VideoMode'
import { VideoNav } from './VideoNav'
import { ToastProvider } from './ui'

/* ---------- a page and what a person finds on it ---------- */
const ROLES = { button: 'button', heading: 'h1, h2, h3', radio: '[role=radio]', progressbar: '[role=progressbar]', dialog: 'dialog' }
const clean = (s: string | null | undefined) => (s ?? '').replace(/\s+/g, ' ').trim()
const says = (text: string, wanted: string | RegExp) => (typeof wanted === 'string' ? text === wanted : wanted.test(text))
const nameOf = (el: Element) => clean(el.getAttribute('aria-label') ?? el.textContent)
let roots: { root: Root; box: HTMLElement }[] = []

function render(node: ReactNode) {
  const box = document.body.appendChild(document.createElement('div')), root = createRoot(box)
  roots.push({ root, box })
  act(() => root.render(node))
  return { rerender: (next: ReactNode) => act(() => root.render(next)) }
}
const all = (role: keyof typeof ROLES, name?: string | RegExp, within: ParentNode = document) =>
  [...within.querySelectorAll(ROLES[role])].filter((el) => !name || says(nameOf(el), name)) as HTMLElement[]
const get = (role: keyof typeof ROLES, name?: string | RegExp, within?: ParentNode) => {
  const [first] = all(role, name, within)
  if (!first) throw new Error(`no ${role} ${name}: ${clean(document.body.textContent)}`)
  return first
}
const shows = (text: string) => [...document.querySelectorAll('body *')].some((el) => clean(el.textContent) === text)
const field = (label: string, within: ParentNode = document) => {
  const by = [...within.querySelectorAll('label')].find((l) => clean(l.textContent) === label)
  const el = (by && document.getElementById(by.htmlFor)) ?? within.querySelector(`[aria-label="${label}"]`)
  if (!el) throw new Error('no field ' + label)
  return el as HTMLInputElement
}
const click = (el: HTMLElement) => act(async () => { el.click() })
const write = (el: HTMLInputElement, value: string) => act(async () => {
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value')!.set!.call(el, value)
  el.dispatchEvent(new Event('input', { bubbles: true }))
})
const until = (test: () => boolean) => act(async () => { await vi.waitFor(() => { if (!test()) throw new Error('not yet: ' + clean(document.body.textContent)) }) })

const video = (over: Partial<Video> = {}): Video => ({
  id: 'a'.repeat(16), state: 'done', kind: 'clip', title: 'Waves', prompt: 'Waves at the beach', created_at: '2026-12-30T01:00:00Z', started_at: null, finished_at: '2026-12-30T01:05:00Z',
  model: 'wan', model_name: 'Wan', size: '832x512', width: 832, height: 512, duration: 2, length: 2, parts: 1, seed: 7, strength: 0.65, seconds: 100, percent: null, percent_at: null, expected: null, hold: null,
  error: null, note: null, unfinished: false, favorite: false, deleted_at: null, url: '/api/videos/a/file', poster: '/api/videos/a/poster', type: 'video/mp4', start: false, pictures: 0, bytes: 1000, start_url: null, film: null, ...over,
})
const WAN = { id: 'wan', name: 'Wan', text_only: false, template: false, lengths: [1, 2, 4] }
let list: VideoList, calls: { path: string; method: string; body: unknown }[], answers: Record<string, unknown>

vi.mock('./Dictation', () => ({ DictateChip: () => null }))
vi.mock('../state/studio', async (original) => ({ ...(await original<typeof import('../state/studio')>()), useStudio: () => ({ status: null, connection: 'online' }) }))

beforeEach(() => {
  setLang('en')
  localStorage.clear()
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  Element.prototype.scrollTo = () => {}
  list = { videos: [], models: [WAN], blocked: null, trash: 0 }
  calls = []
  answers = {}
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit = {}) => {
    const path = String(url), method = init.method ?? 'GET'
    calls.push({ path, method, body: typeof init.body === 'string' ? JSON.parse(init.body) : init.body })
    const known = answers[`${method} ${path}`]
    const answer = known ?? (path === '/api/videos' && method === 'GET' ? list : path.startsWith('/api/images') ? { images: [], next_cursor: null } : path === '/api/models' ? { models: [], active: {} } : {})
    return new Response(JSON.stringify(answer), { status: 200, headers: { 'Content-Type': 'application/json' } })
  }))
  showShelf('all')
})
afterEach(() => {
  for (const { root, box } of roots) { act(() => root.unmount()); box.remove() }
  roots = []
  vi.unstubAllGlobals()
})

const page = async (over: Partial<VideoModeProps> = {}) => {
  await act(() => loadVideos())
  const props: VideoModeProps = { active: true, videoId: null, onOpen: vi.fn(), showMenuButton: false, onOpenDrawer: vi.fn(), drawerOpen: false, focus: 0, start: null, ...over }
  const view = render(<ToastProvider><VideoMode {...props} /></ToastProvider>)
  await act(() => loadVideos())
  return { props, again: (more: Partial<VideoModeProps>) => view.rerender(<ToastProvider><VideoMode {...props} {...more} /></ToastProvider>) }
}
const sent = (path: string, method = 'POST') => calls.filter((c) => c.path === path && c.method === method).map((c) => c.body)

it('orders a clip from a sentence and shows it at once', async () => {
  await page()
  expect(all('heading', 'What should move?')).toHaveLength(1)
  const go = get('button', /Create video/) as HTMLButtonElement
  expect(go.disabled).toBe(true)
  await click(get('button', 'Waves in the evening light'))
  const words = field('Describe the clip')
  expect(words.value).toContain('sandy beach')
  await write(words, 'A kite above the dunes')
  answers['POST /api/videos'] = video({ id: 'b'.repeat(16), state: 'waiting', title: 'A kite above the dunes', url: null, poster: null })
  await act(async () => { words.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true, bubbles: true })) })
  await until(() => shows('Waits for its turn'))
  expect(sent('/api/videos')).toEqual([{ prompt: 'A kite above the dunes', model: 'wan', size: '832x512', length: 2 }])
  // the words stay: the next version is often only a small change
  expect(words.value).toBe('A kite above the dunes')
})

it('begins with a picture and takes over its shape', async () => {
  const { again } = await page()
  again({ start: { seq: 1, start: { image: { id: 'pic', url: '/pic.png', width: 600, height: 900 } } } })
  await until(() => shows('The clip begins with this picture.'))
  await write(field('Describe the clip'), 'The trees move')
  answers['POST /api/videos'] = video({ id: 'c'.repeat(16), state: 'waiting', url: null })
  await click(get('button', /Create video/))
  await until(() => sent('/api/videos').length === 1)
  expect(sent('/api/videos')[0]).toEqual({ prompt: 'The trees move', model: 'wan', size: '512x832', length: 2, image_id: 'pic' })
  await click(get('button', 'More settings'))
  expect(document.getElementById('video-strength')).toBeNull()
})

it('says what a picture is good for where it is only a template', async () => {
  list.models = [{ ...WAN, template: true }]
  const { again } = await page()
  const scenes = () => document.body.textContent!.includes('Several short scenes')
  again({ start: { seq: 1, start: { image: { id: 'pic', url: '/pic.png', width: 900, height: 600 } } } })
  await until(() => shows('The picture is the template for the whole clip: it moves only a little, and colors can change slightly.'))
  expect(shows('The clip begins with this picture.')).toBe(false)
  await click(get('button', 'More settings'))
  expect((document.getElementById('video-strength') as HTMLInputElement).value).toBe('0.65')
  expect(scenes()).toBe(false)
  await write(field('Describe the clip'), 'The trees move')
  answers['POST /api/videos'] = video({ id: 'c'.repeat(16), state: 'waiting', url: null })
  await click(get('button', /Create video/))
  await until(() => sent('/api/videos').length === 1)
  expect(sent('/api/videos')[0]).toMatchObject({ image_id: 'pic', strength: 0.65 })
  again({ start: { seq: 2, start: { like: video({ length: 4, start: true, start_url: '/start.png' }) } } })
  await until(scenes)
  expect(shows('The same beginning as “Waves”. The picture is the template for the whole clip: it moves only a little, and colors can change slightly.')).toBe(true)
})

it('says what is missing without a video model and offers the way that works', async () => {
  list.models = []
  await page()
  await until(() => all('heading', 'Clips need a video model').length > 0)
  expect(document.getElementById('video-prompt')).toBeNull()
  await click(get('button', /Make a film from pictures/))
  expect(all('heading', 'Turn pictures into a film')).toHaveLength(1)
})

it('puts the pictures of a film in order and orders it', async () => {
  const { again } = await page()
  again({ start: { seq: 2, start: { film: [{ id: 'one', url: '/1.png' }, { id: 'two', url: '/2.png' }, { id: 'three', url: '/3.png' }] } } })
  await until(() => shows('3 pictures, 10 s'))
  await click(get('button', 'Move picture 3 to the left'))
  await click(get('button', 'Remove picture 1'))
  await click(get('button', 'Soft transitions'))
  await write(field('Name of the film'), 'Summer')
  answers['POST /api/videos/film'] = video({ id: 'd'.repeat(16), kind: 'film', state: 'waiting', url: null })
  await click(get('button', /Create film/))
  expect(sent('/api/videos/film')).toEqual([{ images: ['three', 'two'], size: '1920x1080', seconds: 4, motion: true, fade: false, title: 'Summer' }])
  await until(() => shows('Choose pictures or drop them here'))
})

it('gives back what “Change” replaced', async () => {
  const { again } = await page()
  await write(field('Describe the clip'), 'My own words')
  again({ start: { seq: 1, start: { like: video() } } })
  await until(() => shows('Description replaced'))
  expect(field('Describe the clip').value).toBe('Waves at the beach')
  await click(get('button', 'Undo'))
  expect(field('Describe the clip').value).toBe('My own words')

  again({ start: { seq: 2, start: { film: [{ id: 'one', url: '/1.png' }, { id: 'two', url: '/2.png' }] } } })
  await until(() => shows('2 pictures, 7 s'))
  again({ start: { seq: 3, start: { like: video({ kind: 'film', film: { images: [{ id: 'three', url: '/3.png' }], seconds: 4, motion: true, fade: true, music: false } }) } } })
  await until(() => shows('Pictures and settings replaced'))
  expect(shows('1 picture, 4 s')).toBe(true)
  await click(all('button', 'Undo').at(-1)!)
  expect(shows('2 pictures, 7 s')).toBe(true)
})

it('asks before the pictures of a film are lost, and closes the picture choice where it was opened', async () => {
  const attached: boolean[] = []
  HTMLDialogElement.prototype.close = function () { attached.push(this.isConnected) }
  const { again } = await page()
  expect(anyUnsaved()).toBe(false)
  again({ start: { seq: 1, start: { film: [{ id: 'one', url: '/1.png' }] } } })
  await until(() => shows('1 picture, 4 s'))
  expect(anyUnsaved()).toBe(true)
  await click(get('button', 'Add pictures'))
  await click(get('button', 'Cancel', get('dialog', /Choose pictures/)))
  expect(attached).toEqual([true])
  await click(get('button', 'Remove picture 1'))
  expect(anyUnsaved()).toBe(false)
})

it('uses the person’s own key for a favorite', async () => {
  list.videos = [video()]
  await page({ videoId: 'a'.repeat(16) })
  const press = (key: string) => act(async () => { document.body.dispatchEvent(new KeyboardEvent('keydown', { key, code: 'Key' + key.toUpperCase(), bubbles: true, cancelable: true })) })
  const asked = () => sent(`/api/videos/${'a'.repeat(16)}`, 'PATCH')
  answers[`PATCH /api/videos/${'a'.repeat(16)}`] = video({ favorite: true })
  act(() => setShortcut('viewer.favorite', 'q'))
  await press('f')
  expect(asked()).toEqual([])
  await press('q')
  expect(asked()).toEqual([{ favorite: true }])
  act(() => setShortcut('viewer.favorite', null))
})

it('follows the server: progress, then the finished video', async () => {
  list.videos = [video({ state: 'running', percent: 40, url: null, poster: null, started_at: new Date().toISOString() })]
  await page()
  expect(get('progressbar').getAttribute('aria-valuenow')).toBe('40')
  answers[`POST /api/videos/${'a'.repeat(16)}/stop`] = video({ state: 'stopped', url: null })
  await click(get('button', 'Stop'))
  await until(() => shows('Stopped'))
  act(() => { window.dispatchEvent(new CustomEvent(VIDEO_EVENT, { detail: video() })) })
  expect(all('button', 'Play “Waves”, 0:02')).toHaveLength(1)
})

it('says why a video did not work and tries again', async () => {
  list.videos = [video({ state: 'failed', error: 'Not enough memory.', url: null })]
  await page()
  expect(shows('Not enough memory.')).toBe(true)
  answers[`POST /api/videos/${'a'.repeat(16)}/again`] = video({ id: 'e'.repeat(16), state: 'waiting', url: null })
  await click(get('button', 'Try again'))
  await until(() => shows('Waits for its turn'))
  expect(shows('Not enough memory.')).toBe(false)
})

it('offers the missing parts of a clip that ended early', async () => {
  list.videos = [video({ note: 'Only 2 of 5 parts are finished: engine error', unfinished: true })]
  await page()
  answers[`POST /api/videos/${'a'.repeat(16)}/again?finish=true`] = video({ id: 'e'.repeat(16), title: 'Whole', state: 'waiting', url: null })
  const button = get('button', 'Make the missing parts')
  await act(async () => { button.click(); button.click() })
  expect(calls.filter((c) => c.path.includes('/again'))).toHaveLength(1)
  await until(() => shows('Waits for its turn'))
  expect(all('button', 'Play “Waves”, 0:02')).toHaveLength(1)
  expect(all('button', 'Make the missing parts')).toHaveLength(0)
})

it('plays a video, renames it and leads on from it', async () => {
  list.videos = [video(), video({ id: 'f'.repeat(16), title: 'Second', created_at: '2026-12-30T00:00:00Z' })]
  const onOpen = vi.fn()
  await page({ videoId: 'a'.repeat(16), onOpen })
  const player = get('dialog', 'Video 1 of 2')
  await click(get('button', 'Next video', player))
  expect(onOpen).toHaveBeenLastCalledWith('f'.repeat(16), true)
  answers[`PATCH /api/videos/${'a'.repeat(16)}`] = video({ title: 'The sea' })
  const name = field('Name of the video', player)
  await write(name, 'The sea')
  await act(async () => { name.dispatchEvent(new FocusEvent('focusout', { bubbles: true })) })
  expect(sent(`/api/videos/${'a'.repeat(16)}`, 'PATCH')).toEqual([{ title: 'The sea' }])
  const next = vi.fn()
  window.addEventListener('studio:new-video', next, { once: true })
  await click(get('button', 'Continue this video', player))
  expect((next.mock.calls[0][0] as CustomEvent).detail.video.id).toBe('a'.repeat(16))
})

it('keeps deleted videos in a trash of its own', async () => {
  list = { videos: [video()], models: [WAN], blocked: null, trash: 1 }
  answers['GET /api/videos?trash=1'] = { videos: [video({ id: '1'.repeat(16), title: 'Old one', deleted_at: '2026-12-30T00:00:00Z' })] }
  await page()
  render(<ToastProvider><VideoNav openId={null} aside={false} onNew={vi.fn()} onOpen={vi.fn()} /></ToastProvider>)
  await click(get('button', /^Trash/))
  await until(() => shows('Old one'))
  answers[`POST /api/videos/${'1'.repeat(16)}/restore`] = video({ id: '1'.repeat(16), title: 'Old one' })
  await click(get('button', 'Restore'))
  await until(() => shows('The trash is empty'))
})

it('says it when the policy does not allow videos', async () => {
  list = { videos: [], models: [], blocked: 'Not allowed here.', trash: 0 }
  await page()
  expect(shows('Not allowed here.')).toBe(true)
  expect(all('radio')).toEqual([])
})

it('guesses times and shapes', () => {
  expect(sizeFor(1200, 800)).toBe('832x512')
  expect(sizeFor(800, 1200)).toBe('512x832')
  expect(sizeFor(1000, 1000)).toBe('512x512')
  expect(filmSeconds(3, 4, true)).toBeCloseTo(10.4)
  expect(filmSeconds(3, 4, false)).toBe(12)
  expect(filmSeconds(3, 1.5, true)).toBe(3)
  expect(filmSeconds(1, 1.5, true)).toBe(1.5)
  const model = { ...WAN, pace: { words: { 4: 200 / (832 * 512) }, picture: {} } }
  expect(guessClip(model, '832x512', 4, false)).toBeCloseTo(200)
  expect(guessClip(model, '640x384', 4, false)).toBeCloseTo(115.4, 1)
  expect(guessClip(model, '832x512', 4, true)).toBeNull()  // begins with a picture: another pace
  expect(guessClip(model, '832x512', 2, false)).toBeNull()
  expect(guessClip(WAN, '832x512', 4, false)).toBeNull()
})

it('says why a clip waits between two parts, and promises no time', async () => {
  const early = new Date(Date.now() - 3600_000).toISOString()
  const half = video({ state: 'running', percent: 40, parts: 5, url: null, poster: null, started_at: early })
  list.videos = [half]
  await page()
  render(<ToastProvider><VideoNav openId={null} aside={false} onNew={vi.fn()} onOpen={vi.fn()} /></ToastProvider>)
  expect(shows('about 1 h 30 min left')).toBe(true)
  expect(shows('40 % · 1 h 30 min')).toBe(true)
  act(() => { window.dispatchEvent(new CustomEvent(VIDEO_EVENT, { detail: { ...half, hold: 'Image generation is paused.' } })) })
  expect(shows('Image generation is paused.')).toBe(true)
  expect(clean(document.body.textContent)).not.toMatch(/ h \d+ min/)
  expect(get('progressbar').getAttribute('aria-valuenow')).toBe('40')
})

it('counts the time left down until the next percent', () => {
  vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] })
  try {
    const half = video({ state: 'running', percent: 80, url: null, poster: null, started_at: new Date(Date.now() - 240_000).toISOString(), percent_at: new Date().toISOString() })
    const Left = ({ of }: { of: Video }) => String(Math.round(useVideoProgress(of).left ?? -1))
    const page = render(<Left of={half} />), left = () => document.body.textContent
    expect(left()).toBe('60')
    act(() => { vi.advanceTimersByTime(40_000) })
    expect(left()).toBe('20')
    page.rerender(<Left key="new" of={half} />) // also for a page that was loaded again in between
    expect(left()).toBe('20')
    act(() => { vi.advanceTimersByTime(30_000) })
    expect(left()).toBe('-1') // it takes longer: no promise instead of a wrong one
    page.rerender(<Left of={{ ...half, percent: 90, percent_at: new Date().toISOString() }} />)
    expect(left()).toBe('34')
  } finally { vi.useRealTimers() }
})

it('asks again when a video changed while the list was on its way', async () => {
  const running = video({ state: 'running', percent: 99, url: null, poster: null, started_at: new Date().toISOString() })
  list.videos = [running]
  await page()
  const old = list
  list = { ...list, videos: [video()] }
  let give = () => {}
  vi.mocked(fetch).mockImplementationOnce(() => new Promise((resolve) => { give = () => resolve(new Response(JSON.stringify(old))) }))
  const both = loadVideos()
  act(() => { window.dispatchEvent(new CustomEvent(VIDEO_EVENT, { detail: video() })) })
  await act(async () => { give(); await both })
  expect(all('button', 'Play “Waves”, 0:02')).toHaveLength(1)
  expect(all('progressbar')).toHaveLength(0)
})

it('brings the start number back with “Change”, once and where it can be seen', async () => {
  const { again } = await page()
  await write(field('Describe the clip'), 'My own words')
  again({ start: { seq: 1, start: { like: video({ seed: 4711 }) } } })
  await until(() => shows('Description replaced'))
  expect(field('Start number').value).toBe('4711')
  answers['POST /api/videos'] = video({ id: 'b'.repeat(16), state: 'waiting', url: null })
  await click(get('button', /Create video/))
  expect(sent('/api/videos')).toMatchObject([{ prompt: 'Waves at the beach', seed: 4711 }])
  await click(get('button', /Create video/))
  expect(sent('/api/videos')[1]).not.toHaveProperty('seed')
  // a number typed by hand stays
  await click(get('button', 'More settings'))
  await write(field('Start number'), '5')
  await click(get('button', /Create video/))
  expect(field('Start number').value).toBe('5')
  again({ start: { seq: 2, start: { like: video({ seed: 4711, prompt: 'Other waves' }) } } })
  await until(() => field('Start number').value === '4711')
  await click(all('button', 'Undo').at(-1)!)
  expect(field('Start number').value).toBe('5')
  // also after the settings were closed by hand
  await click(get('button', 'Fewer settings'))
  again({ start: { seq: 3, start: { like: video({ seed: 4712 }) } } })
  await until(() => field('Start number').value === '4712')
  await write(field('Start number'), '47')
  expect(field('Start number').value).toBe('47')
  await click(get('button', 'Fewer settings'))
  expect(document.getElementById('video-seed')).toBeNull()
})

it('goes on from a video with its words, its format and a model that takes a picture', async () => {
  const small = video({ id: '2'.repeat(16), title: 'Boat', prompt: 'A boat leaves the harbor', size: '640x384', width: 640, height: 384 })
  list = { videos: [video(), small], models: [WAN, { ...WAN, id: 'words', name: 'Words', text_only: true }], blocked: null, trash: 0 }
  localStorage.setItem('studio.videoDraft.v1', JSON.stringify({ prompt: 'Waves at the beach', model: 'words' }))
  const { again } = await page()
  again({ start: { seq: 1, start: { video: small } } })
  await until(() => field('Describe the clip').value === 'A boat leaves the harbor')
  await click(get('button', /Create video/))
  expect(sent('/api/videos')).toEqual([{ prompt: 'A boat leaves the harbor', model: 'wan', size: '640x384', length: 2, from_video: small.id }])
  // what was typed and never sent stays
  await write(field('Describe the clip'), 'The boat comes back')
  again({ start: { seq: 2, start: { video: video() } } })
  await until(() => shows('The clip goes on where “Waves” ends.'))
  expect(field('Describe the clip').value).toBe('The boat comes back')
})
