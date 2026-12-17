import { de } from './de'
import { en } from './en'
import type { Lang, Paths, Shape } from './types'

/** Shape of every dictionary, taken from the English one. */
export type Messages = Shape<typeof en>

/** Every valid key, e.g. "common.action.save". A typo is a compile error. */
export type MessageKey = Paths<typeof en>

export const DICTIONARIES: Record<Lang, Messages> = { en, de }
