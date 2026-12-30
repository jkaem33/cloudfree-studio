import type { Video } from '../api/videos'

/**
 * What the video area remembers between two visits: the words and the choices, not the pictures
 * (an uploaded picture is kept by the server for a day only).
 */
export interface VideoDraft {
  way: 'clip' | 'film'
  prompt: string
  size: string
  length: number
  strength: number
  model: string
  title: string
  filmSize: string
  each: number
  motion: boolean
  fade: boolean
}

export const CLIP_SIZES = ['832x512', '512x832', '512x512', '640x384', '384x640'] as const
export const FILM_SIZES = ['1920x1080', '1080x1920', '1080x1080'] as const
export const EACH = [2, 3, 4, 5, 6, 8, 10] as const
export const FILM_PICTURES = 60
export const FILM_SECONDS = 600
/** Seconds two pictures overlap, at most half of the time each one is shown (server: picture_film.py). */
const FADE = 0.8

const KEY = 'studio.videoDraft.v1'
const EMPTY: VideoDraft = {
  way: 'clip', prompt: '', size: '832x512', length: 2, strength: 0.65, model: '', title: '', filmSize: '1920x1080', each: 4, motion: true, fade: true,
}

const known = <T,>(list: readonly T[], value: unknown, otherwise: T) => (list.includes(value as T) ? (value as T) : otherwise)

export function loadVideoDraft(): VideoDraft {
  try {
    const d = { ...EMPTY, ...(JSON.parse(localStorage.getItem(KEY) ?? '{}') as Partial<VideoDraft>) }
    return {
      way: d.way === 'film' ? 'film' : 'clip',
      prompt: String(d.prompt).slice(0, 3000),
      size: known(CLIP_SIZES as readonly string[], d.size, EMPTY.size),
      length: Number(d.length) > 0 ? Number(d.length) : EMPTY.length,
      strength: Math.min(0.9, Math.max(0.1, Number(d.strength) || EMPTY.strength)),
      model: String(d.model),
      title: String(d.title).slice(0, 120),
      filmSize: known(FILM_SIZES as readonly string[], d.filmSize, EMPTY.filmSize),
      each: known(EACH as readonly number[], d.each, EMPTY.each),
      motion: d.motion !== false,
      fade: d.fade !== false,
    }
  } catch {
    return { ...EMPTY }
  }
}

export function saveVideoDraft(draft: VideoDraft) {
  try {
    localStorage.setItem(KEY, JSON.stringify(draft))
  } catch {
    // no storage: the choices last as long as the page
  }
}

export const filmSeconds = (pictures: number, each: number, fade: boolean) => (pictures ? pictures * each - (fade ? Math.min(FADE, each / 2) * (pictures - 1) : 0) : 0)

/** The clip format closest to the shape of a picture. */
export function sizeFor(width: number, height: number): string {
  const shape = width / Math.max(1, height)
  return shape > 1.2 ? '832x512' : shape < 0.84 ? '512x832' : '512x512'
}

const work = (size: string, seconds: number) => {
  const [w, h] = size.split('x').map(Number)
  return w * h * seconds
}

/** How long a clip will take, from the last ones this model made here; null when there are none. */
export function guessClip(videos: Video[], model: string, size: string, length: number): number | null {
  const past = videos
    .filter((v) => v.kind === 'clip' && v.state === 'done' && v.model === model && v.seconds && v.duration > 0)
    .slice(0, 5)
    .map((v) => v.seconds! / work(`${v.width}x${v.height}`, v.duration))
    .sort((a, b) => a - b)
  return past.length ? past[Math.floor(past.length / 2)] * work(size, length) : null
}

