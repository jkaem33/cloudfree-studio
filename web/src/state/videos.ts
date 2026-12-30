/**
 * The videos of the video area. One list for the page, the sidebar and the mode switch: it is loaded
 * once and follows the `video` events of the server (state/studio.tsx passes them on).
 */
import { useSyncExternalStore } from 'react'
import { videosApi, type Video, type VideoModel } from '../api/videos'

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
  /** Pictures of the gallery for a film. */
  film?: { id: string; url: string }[]
  /** Only opens this way of making a video. */
  way?: 'clip' | 'film'
}

export const newVideo = (start?: VideoStart) => window.dispatchEvent(new CustomEvent(VIDEO_NEW_EVENT, { detail: start }))

export interface VideosState {
  loaded: boolean
  failed: boolean
  videos: Video[]
  models: VideoModel[]
  blocked: string | null
}

let state: VideosState = { loaded: false, failed: false, videos: [], models: [], blocked: null }
const listeners = new Set<() => void>()
let loading: Promise<void> | null = null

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
      set({ loaded: true, failed: false, videos: [...r.videos].sort(newest), models: r.models ?? [], blocked: r.blocked ?? null })
    })
    .catch(() => set({ failed: true }))
    .finally(() => { loading = null })
  return loading
}

/** Puts one video into the list (new, changed, or gone into the trash). */
export function putVideo(video: Video) {
  const rest = state.videos.filter((v) => v.id !== video.id)
  set({ videos: video.deleted_at ? rest : [...rest, video].sort(newest) })
}

export const dropVideo = (id: string) => set({ videos: state.videos.filter((v) => v.id !== id) })

if (typeof window !== 'undefined')
  window.addEventListener(VIDEO_EVENT, (e) => {
    if (!listeners.size) return
    const d = (e as CustomEvent<(Partial<Video> & { gone?: boolean }) | null>).detail
    if (d?.gone && d.id) dropVideo(d.id)
    else if (d?.id && d.state) putVideo(d as Video)
    else void loadVideos()
  })

function subscribe(listener: () => void) {
  listeners.add(listener)
  if (!state.loaded && !loading) void loadVideos()
  return () => { listeners.delete(listener) }
}

/** Part of the state. The selector returns something that is stable between two changes. */
export const useVideos = <T,>(select: (state: VideosState) => T): T => useSyncExternalStore(subscribe, () => select(state))

export const isWorking = (v: Video) => v.state === 'waiting' || v.state === 'running'
