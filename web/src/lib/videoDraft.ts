import type { Video, VideoList, VideoModel } from '../api/videos'
import { t } from '../i18n'

/**
 * What the video area remembers between two visits: the words and the choices, not the pictures
 * (an uploaded picture is kept by the server for a day only).
 */
export interface VideoDraft {
  way: 'clip' | 'film'
  prompt: string
  /** What the person wrote or called it, while the description still begins as `of`: the clip gets this name. */
  named: { of: string; name: string } | null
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
  way: 'clip', prompt: '', named: null, size: '832x512', length: 2, strength: 0.65, model: '', title: '', filmSize: '1920x1080', each: 4, motion: true, fade: true,
}

const known = <T,>(list: readonly T[], value: unknown, otherwise: T) => (list.includes(value as T) ? (value as T) : otherwise)

export function loadVideoDraft(): VideoDraft {
  try {
    const d = { ...EMPTY, ...(JSON.parse(localStorage.getItem(KEY) ?? '{}') as Partial<VideoDraft>) }
    return {
      way: d.way === 'film' ? 'film' : 'clip',
      prompt: String(d.prompt).slice(0, 3000),
      named: d.named?.of && d.named.name ? { of: String(d.named.of), name: String(d.named.name) } : null,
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

/** The name for the next clip, or '' when its description says enough. */
export const nameFor = ({ prompt, named }: VideoDraft) => (named && prompt.trim().startsWith(named.of.trim().slice(0, 12)) ? named.name : '')

/** The name of a video, unless that is only how its description begins: then the next one is named after its own words. */
export function ownName({ title, prompt }: Video): string {
  const start = title.replace(/ …$/, '')
  return prompt.split(/\s+/).join(' ').trim().startsWith(start) ? '' : title
}

/** What two lines under a picture hold (server: videos.py). A name of the person's own can be longer. */
const NAME = 48

/** A longer text as a name: its first words. */
export function firstWords(text: string, most = NAME): string {
  const line = text.split(/\s+/).join(' ').trim()
  return line.length <= most ? line : line.slice(0, most - 2).replace(/ \S*$/, '').replace(/[.,;: ]+$/, '') + ' …'
}

/** A name with what Studio puts behind it. A long one gets shorter in front of all that: it tells one part from the other. */
export function nameWith(mark: (title: string) => string, title: string): string {
  const [, name, marks] = /^(.*?)((?: · [^·]{1,14})*)$/s.exec(title)!
  return mark(firstWords(name, NAME - marks.length - mark('').length) + marks)
}

/** What the clip is called that goes on from this one: "Waves · part 2", then "Waves · part 3". */
export function nextPart(title: string): string {
  const [, before, , n] = /^(.+) · (\S+) (\d{1,3})$/.exec(title) ?? []
  return nameWith((name) => t('video.start.part', { title: name, n: before ? Number(n) + 1 : 2 }), before ?? title)
}

/** The same clip with less memory, or null when nothing smaller is left. */
export function smaller(video: Video): Video | null {
  const size = ({ '832x512': '640x384', '512x832': '384x640' } as Record<string, string>)[video.size]
  return size ? { ...video, size } : (video.length ?? 1) > 1 ? { ...video, length: 1 } : null
}

const pixels = (size: string) => size.split('x').reduce((a, n) => a * Number(n), 1)

/** The same from the catalog, before this model made its first clip here: nobody measured it, so it is only rough. */
export function roughClip(guide: VideoList['guide'], model: string, size: string, length: number): number | null {
  const pace = guide?.[model]?.[length]
  return pace ? pace * pixels(size) : null
}

/** From here on a clip is something for the night, and the faster way is named beside it. */
export const LONG_CLIP = 3600

/** How long a clip will take, from the ones this model made here; null when they say nothing about this one. */
export function guessClip(model: VideoModel, size: string, length: number, picture: boolean): number | null {
  const pace = model.pace?.[picture ? 'picture' : 'words'][length]
  return pace ? pace * pixels(size) : null
}
