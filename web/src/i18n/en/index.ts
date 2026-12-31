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
import { flow } from './flow'
import { chatView } from './chatView'
import { sources } from './sources'
import { share } from './share'
import { agent } from './agent'
import { connect } from './connect'
import { appMore } from './appMore'
import { video } from './video'
import { find } from './find'

/**
 * The English dictionary, one namespace per file. It is the source of truth: its shape
 * defines every key (`Messages`, `MessageKey`). Add a namespace here and in ../de/index.ts.
 */
export const en = { common, chat, image, shell, format, models, platform, backup, work, chatMore, chatTools, creative, look, flow, chatView, sources, share, agent, connect, appMore, video, find }
