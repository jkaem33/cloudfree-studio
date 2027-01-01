// @vitest-environment jsdom
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import type { Projekt, StudioImage } from '../api/types'
import { VIDEO_NEW_EVENT, type VideoStart } from '../state/videos'

const make = (id: string, over: object = {}) =>
  ({ id, sheet: `B-${id}`, prompt: id, preset: 'final', url: `/media/${id}.png`, width: 1216, height: 896, seed: 7, ...over }) as unknown as StudioImage
const images = [make('one'), make('two', { favorit: true }), make('three')]
const studio = vi.hoisted(() => ({ status: {} as object }))
const bulkImages = vi.hoisted(() => vi.fn(async (ids: string[]) => ({ ok: ids, images: [] })))
vi.mock('../state/studio', async original => ({ ...await original<object>(), useStudio: () => ({ jobs: [], gallery: { images }, status: studio.status, projekte: [], bulkImages }) }))
import { SelectionBar, TileMenu, takeChange } from './GalleryTools'
import { ProjektPicker } from './Projects'
import { ToastProvider } from './ui'

let host: HTMLDivElement, root: Root
const no = () => {}
const starts: (VideoStart | undefined)[] = []
const onVideo = (e: Event) => void starts.push((e as CustomEvent<VideoStart | undefined>).detail)
beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  HTMLElement.prototype.showPopover = no
  HTMLElement.prototype.hidePopover = no
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  starts.length = 0
  studio.status = {}
  bulkImages.mockClear()
  window.addEventListener(VIDEO_NEW_EVENT, onVideo)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  window.removeEventListener(VIDEO_NEW_EVENT, onVideo)
  vi.unstubAllGlobals()
})
const button = (text: string) => [...document.querySelectorAll('button')].find((b) => b.textContent!.includes(text))
const bar = (ids: string[], onMove = no) => <SelectionBar ids={ids} allCount={3} onSelectAll={no} onClear={no} onMove={onMove} onTrashed={no} />
const menu = (img: StudioImage, over: object = {}) =>
  <TileMenu target={{ img, x: 0, y: 0, from: null }} selection={null} selected={false}
    onClose={no} onOpen={no} onUsePrompt={no} onToggleSelect={no} onClearSelection={no} onMove={no} onTrashed={no} {...over} />

it.each([['', false], ['a red bridge', true]])('offers a new picture with the same description only when there is one (%j)', async (prompt, offered) => {
  await act(async () => root.render(menu(make('one', { prompt, art: 'werkzeug', width: 40, height: 30 }))))
  expect(host.textContent).toContain('Open')
  expect(host.textContent!.includes('New picture with this description')).toBe(offered)
  // Studio fits any size to the model itself
  expect(host.textContent).toContain('Change this picture')
  expect(host.textContent!.includes('More like this')).toBe(offered)
})

it('leads from a picture to its change and to a video', async () => {
  const onOpen = vi.fn()
  await act(async () => root.render(menu(images[0], { onOpen })))
  await act(async () => button('Change this picture')!.click())
  expect(onOpen).toHaveBeenCalledWith(images[0])
  // the viewer takes the wish once, and only for this picture
  expect([takeChange('two'), takeChange('one'), takeChange('one')]).toEqual([false, true, false])
  await act(async () => button('Make a video from it')!.click())
  expect(starts).toEqual([{ image: { id: 'one', url: expect.stringContaining('/media/one.png'), width: 1216, height: 896 } }])
})

it('makes a film of the chosen pictures, in the order they were chosen', async () => {
  await act(async () => root.render(bar(['three', 'one'])))
  await act(async () => button('Make a film from them')!.click())
  expect(starts).toEqual([{ way: 'film', film: [{ id: 'three', url: expect.any(String) }, { id: 'one', url: expect.any(String) }] }])
  // one star button: it takes the mark away only when every chosen picture has it
  await act(async () => button('Favorite')!.click())
  expect(bulkImages).toHaveBeenLastCalledWith(['three', 'one'], 'favorit')
  await act(async () => root.render(bar(['two'])))
  expect(button('Make a video from it')).toBeDefined()
  await act(async () => button('Not a favorite')!.click())
  expect(bulkImages).toHaveBeenLastCalledWith(['two'], 'kein_favorit')
})

it('downloads one picture as it is and several as a ZIP, and sends them to a project', async () => {
  const links: string[] = []
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { links.push(this.getAttribute('href')!) })
  const onMove = vi.fn()
  await act(async () => root.render(menu(images[0], { onMove })))
  await act(async () => button('Download')!.click())
  await act(async () => button('Add to project')!.click())
  await act(async () => root.render(menu(images[0], { onMove, selection: ['three', 'one'] })))
  await act(async () => button('Download')!.click())
  await act(async () => button('Add to project')!.click())
  expect(onMove.mock.calls).toEqual([[['one']], [['three', 'one']]])
  await act(async () => root.render(bar(['three', 'one'])))
  await act(async () => button('Download')!.click())
  await act(async () => button('With the description in the file')!.click())
  expect(links).toEqual(['/api/images/one/download?metadaten=false', '/api/images/zip?lang=en&metadaten=false&ids=three,one', '/api/images/zip?lang=en&ids=three,one'])
  // the strict profile of Enterprise gives out single pictures only
  studio.status = { protection: { profile: 'high' } }
  await act(async () => root.render(bar(['two', 'one'])))
  expect(button('Download')).toBeUndefined()
  await act(async () => root.render(bar(['two'])))
  expect(button('Download')).toBeDefined()
})

it('says so when the chosen pictures are more than a ZIP can hold', async () => {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(no)
  const many = Array.from({ length: 2001 }, (_, i) => `i${i}`)
  const shown = async (node: ReactNode) => {
    await act(async () => root.render(<ToastProvider>{node}</ToastProvider>))
    await act(async () => button('Download')!.click())
  }
  await shown(menu(images[0], { selection: many }))
  expect(document.body.textContent).toContain('A ZIP file holds at most 2,000 pictures, 2,001 are chosen.')
  expect(click).not.toHaveBeenCalled()
  await shown(menu(images[0], { selection: many.slice(1) }))
  expect(click).toHaveBeenCalledTimes(1)
})

describe('into a project', () => {
  const many = Array.from({ length: 501 }, (_, i) => `i${i}`)
  const move = async (node: ReactNode) => {
    HTMLDialogElement.prototype.showModal = function () { this.open = true }
    HTMLDialogElement.prototype.close = function () { this.open = false }
    vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
    vi.spyOn(api, 'projekte').mockResolvedValue([{ id: 'p', name: 'Garden', chats: 0, bilder: 0 } as unknown as Projekt])
    await act(async () => root.render(<ToastProvider>{node}</ToastProvider>))
    await act(async () => document.querySelector<HTMLInputElement>('input[value=p]')!.click())
    await act(async () => document.querySelector<HTMLButtonElement>('.pj-pick [type=submit]')!.click())
  }

  it('moves any number of pictures, in steps whose live events a page can take', async () => {
    const assign = vi.spyOn(api, 'assignProjekt').mockImplementation(async (_, { image_ids }) => ({ projekt_id: 'p', chats: [], images: image_ids! }))
    const onDone = vi.fn(), onClose = vi.fn(), moved: string[] = []
    await move(<ProjektPicker open title="Move" current={undefined} imageIds={many} onClose={onClose} onMoved={(ids) => moved.push(...ids)} onDone={onDone} />)
    expect(assign.mock.calls.map(([to, what]) => [to, what.image_ids!.length])).toEqual([['p', 200], ['p', 200], ['p', 101]])
    expect(moved).toEqual(many)
    expect([onDone, onClose].map((f) => f.mock.calls.length)).toEqual([1, 1])
    expect(document.body.textContent).toContain('Moved to “Garden”')
  })

  it('stops after "Cancel" and says how many have moved', async () => {
    let answer = no
    const assign = vi.spyOn(api, 'assignProjekt').mockImplementation((_, { image_ids }) => new Promise((ok) => { answer = () => ok({ projekt_id: 'p', chats: [], images: image_ids! }) }))
    const onDone = vi.fn(), onClose = vi.fn()
    await move(<ProjektPicker open title="Move" current={undefined} imageIds={many} onClose={onClose} onDone={onDone} />)
    await act(async () => answer())
    await act(async () => button('Cancel')!.click())
    await act(async () => answer())
    expect(assign).toHaveBeenCalledTimes(2)
    expect([onDone, onClose].map((f) => f.mock.calls.length)).toEqual([0, 1])
    expect(document.body.textContent).toContain('400 of 501 images are moved, the others are still where they were.')
  })
})

it('the dialog of a menu gives the focus back to the picture', async () => {
  const onClose = vi.fn()
  await act(async () => root.render(menu(images[0], { onClose })))
  await act(async () => button('Add to project')!.click())
  expect(onClose).toHaveBeenLastCalledWith(true)
  await act(async () => button('New picture with this description')!.click())
  expect(onClose).toHaveBeenLastCalledWith(false)
})
