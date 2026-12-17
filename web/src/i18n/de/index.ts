import type { Messages } from '../dictionaries'
import { chat } from './chat'
import { common } from './common'
import { format } from './format'
import { image } from './image'
import { models } from './models'
import { platform } from './platform'
import { shell } from './shell'

/** The German dictionary: the same namespaces and keys as ../en/index.ts. */
export const de: Messages = { common, chat, image, shell, format, models, platform }
