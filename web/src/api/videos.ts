import { request } from './client'

export type VideoState = 'waiting' | 'running' | 'done' | 'failed' | 'stopped'

/** One video of the video area, finished or on its way (server: videos.py). */
export interface Video {
  id: string
  state: VideoState
  /** clip: from a video model, film: from pictures, file: cut or changed in the workspace. */
  kind: 'clip' | 'film' | 'file'
  title: string
  prompt: string
  created_at: string
  started_at: string | null
  finished_at: string | null
  model: string | null
  model_name: string | null
  size: string
  width: number
  height: number
  /** Length of the video in seconds. */
  duration: number
  parts: number
  seed: number | null
  strength: number | null
  /** How long it took to make. */
  seconds: number | null
  percent: number | null
  expected: number | null
  /** Why it is not running yet. */
  hold: string | null
  error: string | null
  note: string | null
  favorite: boolean
  deleted_at: string | null
  url: string | null
  poster: string | null
  type: string | null
  /** Began with a picture. */
  start: boolean
  pictures: number
  bytes: number | null
}

export interface VideoModel {
  id: string
  name: string
  /** Knows only text, no first picture. */
  text_only: boolean
  /** Lengths in seconds it can make. */
  lengths: number[]
}

export interface VideoList {
  videos: Video[]
  models: VideoModel[]
  /** Not allowed or not possible on this computer: the reason in one sentence. */
  blocked: string | null
}

export interface ClipIn {
  prompt: string
  model?: string
  size: string
  length: number
  seed?: number
  strength?: number
  /** The first picture: a file (base64), a picture of the gallery or the last frame of a video. */
  image?: string
  image_id?: string
  from_video?: string
}

export interface FilmIn {
  images: string[]
  size: string
  seconds: number
  motion: boolean
  fade: boolean
  title?: string
  /** Token of an uploaded song. */
  music?: string
}

const json = (method: string, body?: unknown): RequestInit => ({
  method,
  ...(body !== undefined && { body: JSON.stringify(body), headers: { 'Content-Type': 'application/json' } }),
})
const read = async <T,>(answer: Promise<Response>) => (await answer).json() as Promise<T>
const at = (id: string, more = '') => `/api/videos/${encodeURIComponent(id)}${more}`

export const videosApi = {
  list: (signal?: AbortSignal) => read<VideoList>(request('/api/videos', { signal })),
  trash: () => read<{ videos: Video[] }>(request('/api/videos?trash=1')),
  clip: (body: ClipIn) => read<Video>(request('/api/videos', json('POST', body))),
  film: (body: FilmIn) => read<Video>(request('/api/videos/film', json('POST', body))),
  music: (file: File) => read<{ music: string; seconds: number }>(request('/api/videos/music', { method: 'POST', body: file, headers: { 'Content-Type': 'application/octet-stream' } })),
  /** Keeps a finished film of the workspace (cut, reworked) in the video area. */
  keep: (file: Blob, title: string) =>
    read<Video>(request('/api/videos/file?' + new URLSearchParams({ title }), { method: 'POST', body: file, headers: { 'Content-Type': 'application/octet-stream' } })),
  again: (id: string) => read<Video>(request(at(id, '/again'), json('POST', {}))),
  stop: (id: string) => read<Video>(request(at(id, '/stop'), json('POST', {}))),
  change: (id: string, body: { title?: string; favorite?: boolean }) => read<Video>(request(at(id), json('PATCH', body))),
  remove: (id: string) => request(at(id), { method: 'DELETE' }),
  restore: (id: string) => read<Video>(request(at(id, '/restore'), json('POST', {}))),
  /** From the trash of the video area into the Trash of the computer. */
  purge: (id: string) => request(at(id, '?forever=1'), { method: 'DELETE' }),
  /** An idea in a few words becomes a prompt a video model understands. */
  idea: (text: string, signal?: AbortSignal) => read<{ prompt: string }>(request('/api/videos/idea', { ...json('POST', { text }), signal })),
}
