/**
 * The videos of the video area. One list for the page, the sidebar and the mode switch: it is loaded
 * once and follows the `video` events of the server (state/studio.tsx passes them on).
 */
import { useSyncExternalStore } from 'react'
import { videosApi, type Video, type VideoList, type VideoModel } from '../api/videos'

/** "New video" from anywhere, with what it starts from. */
export const VIDEO_NEW_EVENT = 'studio:new-video'
/** A video changed on the server; `detail` is the video, {id, gone} or nothing (load again). */
export const VIDEO_EVENT = 'studio:video'

export interface VideoStart {
  prompt?: string
  /** A picture of the gallery as the first picture. */
  image?: { id: string; url: string; width: number; height: number }
  /** Goes on from the last frame of this video. */
  video?: Video
  /** Takes over what this video was made from, to change it. */
  like?: Video
  /** Pictures of the gallery for a film. */
  film?: { id: string; url: string }[]
  /** Music for a film from pictures, for example a piece from the workspace. */
  song?: File
  /** Only opens this way of making a video. */
  way?: 'clip' | 'film'
}

export const newVideo = (start?: VideoStart) => window.dispatchEvent(new CustomEvent(VIDEO_NEW_EVENT, { detail: start }))

/** Shows one video in its player, from anywhere. */
export const VIDEO_OPEN_EVENT = 'studio:open-video'
export const openVideo = (id: string) => {
  showShelf('all')
  window.dispatchEvent(new CustomEvent(VIDEO_OPEN_EVENT, { detail: id }))
}

/** What the page shows: everything, the favorites or the trash. */
export type VideoShelf = 'all' | 'favorites' | 'trash'

export interface VideosState {
  loaded: boolean
  failed: boolean
  videos: Video[]
  models: VideoModel[]
  guide: VideoList['guide']
  blocked: string | null
  trash: number
  shelf: VideoShelf
}

let state: VideosState = { loaded: false, failed: false, videos: [], models: [], guide: {}, blocked: null, trash: 0, shelf: 'all' }
const listeners = new Set<() => void>()
let loading: Promise<void> | null = null
/** Something changed while the list was on its way: what arrives may be old. */
let late = false

function set(next: Partial<VideosState>) {
  state = { ...state, ...next }
  for (const listener of listeners) listener()
}

const newest = (a: Video, b: Video) => b.created_at.localeCompare(a.created_at)

export function loadVideos(): Promise<void> {
  loading ??= videosApi
    .list()
    .then((r) => {
      if (!Array.isArray(r?.videos)) return
      set({ loaded: true, failed: false, videos: [...r.videos].sort(newest), models: r.models ?? [], guide: r.guide ?? {}, blocked: r.blocked ?? null, trash: r.trash ?? 0 })
    })
    .catch(() => set({ failed: true }))
    .finally(() => {
      loading = null
      if (!late) return
      late = false
      return loadVideos()
    })
  return loading
}

/** Puts one video into the list (new, changed, or gone into the trash). An answer that was overtaken by a newer event is left out. */
export function putVideo(video: Video) {
  if ((video.rev ?? 0) < (state.videos.find((v) => v.id === video.id)?.rev ?? 0)) return
  const rest = state.videos.filter((v) => v.id !== video.id)
  set({ videos: video.deleted_at ? rest : [...rest, video].sort(newest) })
}

/** Is this one still in the list? */
export const hasVideo = (id: string) => state.videos.some((v) => v.id === id)
export const dropVideo = (id: string) => set({ videos: state.videos.filter((v) => v.id !== id) })
export const showShelf = (shelf: VideoShelf) => { if (state.shelf !== shelf) set({ shelf }) }

/** Videos whose progress is on the screen somewhere else than in the video area: no message covers them. */
export const followed = new Set<string>()

/** Told when an order of this window or another one is through: `was` is the video before the change. */
type Watcher = (video: Video, was: Video) => void
const watchers = new Set<Watcher>()
export function watchVideos(watcher: Watcher) {
  watchers.add(watcher)
  return () => { watchers.delete(watcher) }
}

if (typeof window !== 'undefined')
  window.addEventListener(VIDEO_EVENT, (e) => {
    if (!listeners.size) return
    late = !!loading
    const d = (e as CustomEvent<(Partial<Video> & { gone?: boolean }) | null>).detail
    // the number in the trash changes with it, and only the server knows it
    if (d?.gone && d.id) { dropVideo(d.id); void loadVideos() }
    else if (d?.id && d.state) {
      const was = state.videos.find((v) => v.id === d.id)
      putVideo(d as Video)
      if (was) for (const watcher of watchers) watcher(d as Video, was)
      // the next one knows better how long it takes
      if (d.state === 'done' && d.kind === 'clip' && was && isWorking(was)) void loadVideos()
    } else void loadVideos()
  })

function subscribe(listener: () => void) {
  listeners.add(listener)
  if (!state.loaded && !loading) void loadVideos()
  return () => { listeners.delete(listener) }
}

/** Part of the state. The selector returns something that is stable between two changes. */
export const useVideos = <T,>(select: (state: VideosState) => T): T => useSyncExternalStore(subscribe, () => select(state))

export const isWorking = (v: Video) => v.state === 'waiting' || v.state === 'running'
