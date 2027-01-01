// @vitest-environment jsdom
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Video, VideoList } from '../api/videos'
import { setLang } from '../i18n'
import { guardPage } from '../lib/history'
import { setShortcut } from '../lib/shortcuts'
import { anyUnsaved } from '../lib/unsaved'
import { VIDEO_EVENT, loadVideos, showShelf } from '../state/videos'
import { filmSeconds, guessClip, nameWith, nextPart, sizeFor } from '../lib/videoDraft'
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
afterEach(async () => {
  for (const { root, box } of roots) { act(() => root.unmount()); box.remove() }
  roots = []
  // where the focus goes is decided two frames later: not on the page of the next test
  await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))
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

it('takes a song from the workspace into a film', async () => {
  const { again } = await page()
  answers['POST /api/videos/music'] = { music: 'song-1' }
  again({ start: { seq: 1, start: { way: 'film', film: [{ id: 'one', url: '/1.png' }], song: new File(['x'], 'Studio.wav', { type: 'audio/wav' }) } } })
  await act(() => new Promise((ok) => setTimeout(ok, 20)))
  expect(all('button', 'Remove “Studio”')).toHaveLength(1)
  await click(get('button', /Create film/))
  expect(sent('/api/videos/film')).toMatchObject([{ images: ['one'], music: 'song-1' }])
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

it('says so when more pictures were chosen in the gallery than a film can hold', async () => {
  const { again } = await page()
  const film = (from: number, count: number) => Array.from({ length: count }, (_, i) => ({ id: `i${from + i}`, url: `/${from + i}.png` }))
  again({ start: { seq: 1, start: { film: film(0, 60) } } })
  await until(() => shows('60 pictures, 3 min'))
  expect(shows('A film can have up to 60 pictures. The rest was left out.')).toBe(false)
  again({ start: { seq: 2, start: { film: film(60, 1) } } })
  await until(() => shows('A film can have up to 60 pictures. The rest was left out.'))
  expect(shows('60 pictures, 3 min')).toBe(true)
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
  expect(sent('/api/videos')).toEqual([{ prompt: 'A boat leaves the harbor', model: 'wan', size: '640x384', length: 2, title: 'Boat · part 2', from_video: small.id }])
  // what was typed and never sent stays
  await write(field('Describe the clip'), 'The boat comes back')
  again({ start: { seq: 2, start: { video: video() } } })
  await until(() => document.body.textContent!.includes('The clip goes on where “Waves” ends. It becomes a second clip'))
  expect(field('Describe the clip').value).toBe('The boat comes back')
})

const openMenu = async (title: string, item: string) => {
  await click(get('button', `More for “${title}”`))
  const entry = [...document.querySelectorAll<HTMLElement>('[role=menuitem]')].find((el) => clean(el.textContent) === item)
  if (!entry) throw new Error(`no ${item}: ${[...document.querySelectorAll('[role=menuitem]')].map((el) => el.textContent)}`)
  await click(entry)
}
const three = () => [
  video({ id: '1'.repeat(16), title: 'Boat', created_at: '2026-12-30T03:00:00Z' }),
  video({ id: '2'.repeat(16), title: 'Wind', state: 'failed', error: 'No', url: null, created_at: '2026-12-30T02:00:00Z' }),
  video({ id: '3'.repeat(16), title: 'Harbor', state: 'stopped', url: null, created_at: '2026-12-30T01:00:00Z' }),
]

it('says how long a clip takes before it is ordered, roughly from the catalog, and names the fast way', async () => {
  list.guide = { wan: { 1: 0.002, 2: 0.08, 4: 0.16 } }
  await page()
  await write(field('Describe the clip'), 'Eine Katze springt über die Mauer im Garten')
  const hint = () => clean(document.querySelector('.composer-hint')?.textContent)
  expect(hint()).toContain('Wan · takes about 9 h, roughly estimated · Video models understand English best')
  expect(document.body.textContent).toContain('This clip takes about 9 h, roughly estimated.')
  await click(get('button', 'Film from pictures'))
  expect(get('radio', 'Film from pictures').getAttribute('aria-checked')).toBe('true')
  await click(get('radio', 'Short clip'))
  // one made here says it better, and a short one needs no warning
  list = { ...list, models: [{ ...WAN, pace: { words: { 2: 0.0005 }, picture: {} } }] }
  await act(() => loadVideos())
  expect(hint()).toContain('Wan · takes about 4 min · Video models')
  expect(document.querySelector('.composer-warn')).toBeNull()
})

it('names a clip after the own words, also when the description was improved', async () => {
  await page()
  const words = field('Describe the clip')
  await write(words, 'Eine Katze springt über die Mauer')
  answers['POST /api/videos/idea'] = { prompt: 'A fluffy cat leaps over a weathered garden wall' }
  answers['POST /api/videos'] = video({ id: 'b'.repeat(16), state: 'waiting', url: null })
  await click(get('button', 'Improve'))
  await until(() => words.value.startsWith('A fluffy'))
  await write(words, 'A fluffy cat leaps over a weathered garden wall at night')
  await click(get('button', /Create video/))
  await until(() => sent('/api/videos').length === 1)
  expect(sent('/api/videos')[0]).toMatchObject({ prompt: 'A fluffy cat leaps over a weathered garden wall at night', title: 'Eine Katze springt über die Mauer' })
  await write(words, 'Waves')
  await click(get('button', /Create video/))
  await until(() => sent('/api/videos').length === 2)
  expect(sent('/api/videos')[1]).not.toHaveProperty('title')
})

it('offers a smaller clip when the memory was not enough', async () => {
  list.videos = [video({ state: 'failed', why: 'memory', error: 'There is not enough memory for this clip.', url: null, seed: 7 })]
  const { again } = await page()
  const starts: unknown[] = []
  const on = (e: Event) => { starts.push((e as CustomEvent).detail); again({ start: { seq: starts.length, start: (e as CustomEvent).detail } }) }
  window.addEventListener('studio:new-video', on)
  await click(get('button', 'Try smaller'))
  window.removeEventListener('studio:new-video', on)
  answers['POST /api/videos'] = video({ id: 'b'.repeat(16), state: 'waiting', url: null })
  await click(get('button', /Create video/))
  await until(() => sent('/api/videos').length === 1)
  expect(sent('/api/videos')[0]).toEqual({ prompt: 'Waves at the beach', model: 'wan', size: '640x384', length: 2, seed: 7 })
})

it('says that it stops, and an answer that comes late does not bring the clip back', async () => {
  const running = video({ state: 'running', url: null, percent: 35, rev: 5 })
  list.videos = [running]
  await page()
  answers[`POST /api/videos/${running.id}/stop`] = { ...running, stopping: true, rev: 6 }
  await click(get('button', 'Stop'))
  await until(() => shows('Stopping …'))
  expect(all('button', 'Stop')).toHaveLength(0)
  const tell = (v: Video) => act(async () => { window.dispatchEvent(new CustomEvent(VIDEO_EVENT, { detail: v })) })
  await tell({ ...running, state: 'stopped', percent: null, rev: 8 })
  await tell({ ...running, rev: 7 })
  expect(shows('Stopped')).toBe(true)
  expect(shows('Being made: 35 %')).toBe(false)
})

it('stays in the favorites when the open one loses its star', async () => {
  const [boat, , harbor] = three().map((v) => ({ ...v, state: 'done' as const, url: '/x', favorite: true }))
  list.videos = [boat, harbor, video({ id: '9'.repeat(16), title: 'Other', url: '/y' })]
  showShelf('favorites')
  const { props, again } = await page({ videoId: boat.id })
  expect(document.body.textContent).toContain('1 of 2')
  answers[`PATCH /api/videos/${boat.id}`] = { ...boat, favorite: false }
  await click(get('button', 'Remove from favorites', get('dialog')))
  await until(() => all('button', 'Add to favorites', get('dialog')).length === 1)
  expect(document.body.textContent).toContain('1 of 2')
  expect(get('heading', /Favorites/).textContent).toContain('1')
  expect(props.onOpen).not.toHaveBeenCalled()
  again({ videoId: harbor.id })
  expect(document.body.textContent).toContain('1 of 1')
})

it('finds videos, chooses several and removes what did not work in one go', async () => {
  list.videos = three()
  await page()
  await write(field('Search videos'), 'boat')
  expect(all('button', /^Play “/)).toHaveLength(1)
  expect(shows('Wind')).toBe(false)
  await write(field('Search videos'), 'nowhere')
  expect(shows('No video matches “nowhere”.')).toBe(true)
  await write(field('Search videos'), '')
  await click(get('button', 'Remove 2 that failed or were stopped'))
  await until(() => shows('2 videos deleted') || document.body.textContent!.includes('2 videos deleted'))
  expect(calls.filter((c) => c.method === 'DELETE').map((c) => c.path)).toEqual(three().slice(1).map((v) => `/api/videos/${v.id}`))

  list.videos = three()
  await act(() => loadVideos())
  await openMenu('Boat', 'Select')
  expect(document.body.textContent).toContain('1 selected')
  await click(get('button', 'Wind'))
  expect(document.body.textContent).toContain('2 selected')
  await act(async () => { window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' })) })
  expect(document.querySelector('.select-bar')).toBeNull()
})

const press = async (key: string) => {
  const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })
  await act(async () => { document.activeElement!.dispatchEvent(event) })
  return event
}

it('moves the chosen videos to the trash with Delete and Backspace', async () => {
  guardPage() // as Studio does before it draws anything
  list.videos = three()
  await page()
  // without a choice the keys do nothing, also not what the browser would do with them
  expect((await press('Backspace')).defaultPrevented).toBe(true)
  const gone = () => calls.filter((c) => c.method === 'DELETE').map((c) => c.path.at(-1))
  expect(gone()).toEqual([])
  await openMenu('Wind', 'Select')
  await until(() => document.activeElement === get('button', 'Wind'))
  list.videos = three().filter((v) => v.title !== 'Wind')
  await press('Delete')
  await press('Delete') // still held
  await until(() => document.querySelector('.select-bar') === null)
  expect(gone()).toEqual(['2'])
  // the focus goes on with the card that took the place
  await until(() => document.activeElement === get('button', 'More for “Harbor”'))
  await openMenu('Harbor', 'Select')
  await click(get('button', 'Boat'))
  await press('Backspace')
  await until(() => gone().length === 3)
})

it('keeps the focus with a video after its name or the choice was finished', async () => {
  list.videos = three()
  await page()
  const more = () => document.activeElement === get('button', 'More for “Boat”')
  for (const key of ['Escape', 'Enter']) {
    await openMenu('Boat', 'Rename')
    await until(() => document.activeElement === field('Name of the video'))
    await press(key)
    await until(more)
  }
  expect(calls.some((c) => c.method === 'PATCH')).toBe(false)
  for (const end of ['key', 'button']) {
    await openMenu('Boat', 'Select')
    await until(() => document.activeElement === get('button', 'Boat'))
    if (end === 'key') await press('Escape')
    else {
      const x = get('button', /^Clear selection/)
      x.focus()
      await click(x)
    }
    await until(more)
  }
})

it('shortens only the name, never what says which part it is', () => {
  expect([nextPart('Boat'), nextPart('Boat · part 2'), nextPart('Boot · Teil 9')]).toEqual(['Boat · part 2', 'Boat · part 3', 'Boot · part 10'])
  const own = 'The great leap over the very high fence of the neighbors in spring'
  expect(nextPart(own)).toBe('The great leap over the very high … · part 2')
  expect(nextPart(nextPart(own))).toBe('The great leap over the very high … · part 3')
  expect(nextPart(own + ' · in one piece')).toBe('The great leap over … · in one piece · part 2')
  expect(nameWith((title) => title + ' (cut)', 'x'.repeat(130))).toBe('x'.repeat(40) + ' … (cut)')
})

it('puts a scene together that was made in two clips', async () => {
  const first = video({ id: '1'.repeat(16), title: 'Boat' }), second = video({ id: '2'.repeat(16), title: 'Boat · part 2', follows: first.id, created_at: '2026-12-30T04:00:00Z' })
  list.videos = [first, second]
  await page()
  const film = video({ id: '5'.repeat(16), kind: 'film', state: 'waiting', url: null, title: 'Boat · in one piece', joins: second.id })
  answers[`POST /api/videos/${second.id}/join`] = film
  await click(get('button', 'Join into one video'))
  await until(() => shows('Boat · in one piece'))
  expect(all('button', 'Join into one video')).toHaveLength(0)
})

it('renames a video from its menu, and empties the trash after a question', async () => {
  list.videos = [video()]
  await page()
  await openMenu('Waves', 'Rename')
  const name = field('Name of the video')
  await write(name, 'My beach')
  answers[`PATCH /api/videos/${'a'.repeat(16)}`] = video({ title: 'My beach' })
  await act(async () => { name.dispatchEvent(new FocusEvent('focusout', { bubbles: true })) })
  await until(() => shows('My beach'))
  expect(sent(`/api/videos/${'a'.repeat(16)}`, 'PATCH')).toEqual([{ title: 'My beach' }])

  answers['GET /api/videos?trash=1'] = { videos: three() }
  list = { ...list, trash: 3 }
  await act(async () => { showShelf('trash'); await loadVideos() })
  await until(() => all('button', 'Empty the trash').length > 0)
  await click(get('button', 'Empty the trash'))
  expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
  await click(get('button', 'Empty the trash', [...document.querySelectorAll('dialog')].find((d) => d.open)))
  await until(() => calls.filter((c) => c.path.endsWith('?forever=1')).length === 3)
})
