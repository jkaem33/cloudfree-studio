import { chat } from './chat'
import { common } from './common'
import { format } from './format'
import { image } from './image'
import { models } from './models'
import { platform } from './platform'
import { shell } from './shell'

/**
 * The English dictionary, one namespace per file. It is the source of truth: its shape
 * defines every key (`Messages`, `MessageKey`). Add a namespace here and in ../de/index.ts.
 */
export const en = { common, chat, image, shell, format, models, platform }
