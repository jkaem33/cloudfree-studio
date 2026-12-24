import type { Messages } from '../dictionaries'
import { backup } from './backup'
import { chat } from './chat'
import { chatMore } from './chatMore'
import { chatTools } from './chatTools'
import { common } from './common'
import { creative } from './creative'
import { format } from './format'
import { image } from './image'
import { look } from './look'
import { models } from './models'
import { platform } from './platform'
import { shell } from './shell'
import { work } from './work'

/** The German dictionary: the same namespaces and keys as ../en/index.ts. */
export const de: Messages = { common, chat, image, shell, format, models, platform, backup, work, chatMore, chatTools, creative, look }
