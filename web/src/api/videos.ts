import { request } from './client'

export type VideoState = 'waiting' | 'running' | 'done' | 'failed' | 'stopped'

/** One video of the video area, finished or on its way (server: videos.py). */
export interface Video {
  id: string
  /** Grows with every change: of two answers the higher one is the newer. */
  rev?: number
  state: VideoState
  /** clip: from a video model, film: from pictures or cut (`cut`), file: changed in the workspace. */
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
  /** Ordered length of a clip in seconds. */
  length: number | null
  parts: number
  seed: number | null
  strength: number | null
  /** How long it took to make. */
  seconds: number | null
  percent: number | null
  /** When this percent was reached. */
  percent_at: string | null
  expected: number | null
  /** Why it is not running yet. */
  hold: string | null
  error: string | null
  /** What kind of failure it was, where Studio knows: `memory` has a way out. */
  why?: 'memory' | 'crashed' | 'empty' | null
  note: string | null
  /** Ended early: the missing parts can still be made. */
  unfinished: boolean
  favorite: boolean
  deleted_at: string | null
  /** It was told to stop and ends its last step. */
  stopping?: boolean
  /** A film of the timeline. */
  cut?: boolean
  /** The clip this one goes on from. */
  follows?: string | null
  /** The last clip of a scene that was put together in this film. */
  joins?: string | null
  url: string | null
  poster: string | null
  type: string | null
  /** Began with a picture. */
  start: boolean
  pictures: number
  bytes: number | null
  /** The picture a clip began with. */
  start_url: string | null
  /** What a film was made from; null while it is being made. */
  film: { images: { id: string; url: string }[]; seconds: number; motion: boolean; fade: boolean; music: boolean } | null
}

export interface VideoModel {
  id: string
  name: string
  /** Knows only text, no first picture. */
  text_only: boolean
  /** The first picture is a template for all frames, not the first of them; `strength` says how closely it is kept. */
  template: boolean
  /** Lengths in seconds it can make. */
  lengths: number[]
  /** How long each length took here, in seconds for each pixel, from the words alone and from a picture. Unknown ones are missing. */
  pace?: Record<'words' | 'picture', Record<string, number>>
}

export interface VideoList {
  videos: Video[]
  models: VideoModel[]
  /** A rough time for each video model of the catalog and each length, in seconds for each pixel. Empty where nobody knows. */
  guide?: Record<string, Record<string, number>>
  /** Not allowed or not possible on this computer: the reason in one sentence. */
  blocked: string | null
  /** How many lie in the trash. */
  trash: number
}

export interface ClipIn {
  prompt: string
  /** A name of its own; without it the first words of the description count. */
  title?: string
  model?: string
  size: string
  length: number
  seed?: number
  strength?: number
  /** The first picture: an uploaded one (its token), a picture of the gallery or the last frame of a video. */
  picture?: string
  image_id?: string
  from_video?: string
  /** The same first picture as this video. */
  start_of?: string
}

export interface FilmIn {
  /** Ids of the gallery, `upload:<token>`, or ids from `Video.film`. */
  images: string[]
  size: string
  seconds: number
  motion: boolean
  fade: boolean
  title?: string
  /** Token of an uploaded song. */
  music?: string
  /** The song of this earlier film. */
  music_of?: string
}

const json = (method: string, body?: unknown): RequestInit => ({
  method,
  ...(body !== undefined && { body: JSON.stringify(body), headers: { 'Content-Type': 'application/json' } }),
})
const raw = (body: Blob): RequestInit => ({ method: 'POST', body, headers: { 'Content-Type': 'application/octet-stream' } })
const read = async <T,>(answer: Promise<Response>) => (await answer).json() as Promise<T>
const at = (id: string, more = '') => `/api/videos/${encodeURIComponent(id)}${more}`

export const videosApi = {
  list: (signal?: AbortSignal) => read<VideoList>(request('/api/videos', { signal })),
  trash: () => read<{ videos: Video[] }>(request('/api/videos?trash=1')),
  clip: (body: ClipIn) => read<Video>(request('/api/videos', json('POST', body))),
  film: (body: FilmIn) => read<Video>(request('/api/videos/film', json('POST', body))),
  /** A picture from the computer: checked and kept until the order is placed. */
  picture: (file: Blob) => read<{ picture: string; width: number; height: number }>(request('/api/videos/picture', raw(file))),
  music: (file: Blob) => read<{ music: string; seconds: number }>(request('/api/videos/music', raw(file))),
  /** A film of the timeline (lib/cutProject.ts, `filmOrder`): the server writes it. */
  cut: (order: Blob, signal?: AbortSignal) => read<Video>(request('/api/videos/cut', { ...raw(order), signal })),
  /** A clip and the ones it goes on from, as one film. */
  join: (id: string) => read<Video>(request(at(id, '/join'), json('POST', {}))),
  /** Keeps a finished film of the workspace (reworked, or a clip) in the video area. */
  keep: (file: Blob, title: string) => read<Video>(request('/api/videos/file?' + new URLSearchParams({ title }), raw(file))),
  again: (id: string, finish = false) => read<Video>(request(at(id, finish ? '/again?finish=true' : '/again'), json('POST', {}))),
  stop: (id: string) => read<Video>(request(at(id, '/stop'), json('POST', {}))),
  change: (id: string, body: { title?: string; favorite?: boolean }) => read<Video>(request(at(id), json('PATCH', body))),
  remove: (id: string) => request(at(id), { method: 'DELETE' }),
  restore: (id: string) => read<Video>(request(at(id, '/restore'), json('POST', {}))),
  /** From the trash of the video area into the Trash of the computer. */
  purge: (id: string) => request(at(id, '?forever=1'), { method: 'DELETE' }),
  /** An idea in a few words becomes a prompt a video model understands. */
  idea: (text: string, signal?: AbortSignal) => read<{ prompt: string }>(request('/api/videos/idea', { ...json('POST', { text }), signal })),
}
