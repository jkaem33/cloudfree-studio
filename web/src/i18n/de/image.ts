import type { Shape } from '../types'
import type { image as en } from '../en/image'
import { extras } from './image/extras'
import { gallery } from './image/gallery'
import { jobs } from './image/jobs'
import { mode } from './image/mode'
import { nightShift } from './image/nightShift'
import { projects } from './image/projects'
import { storyboard } from './image/storyboard'
import { tools } from './image/tools'
import { viewer } from './image/viewer'

/** German texts for the "image" namespace. Same keys as ../en/image.ts (the compiler checks it). */
export const image: Shape<typeof en> = { mode, viewer, tools, gallery, extras, jobs, storyboard, projects, nightShift }
