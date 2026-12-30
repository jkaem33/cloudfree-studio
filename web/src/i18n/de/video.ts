import type { Shape } from '../types'
import type { video as en } from '../en/video'

/** German texts for the "video" namespace. Same keys as ../en/video.ts (the compiler checks it). */
export const video: Shape<typeof en> = {
  word: 'Video',
  title: 'Videos',
  new: 'Neues Video',
  working: { one: '{count} Video in Arbeit', other: '{count} Videos in Arbeit' },
  keys: { focus: 'Video (Fokus ins Prompt-Feld)' },
}
