/**
 * Image mode: composer, gallery, viewer, jobs, night shift, storyboards, projects.
 * English is the source: every key here must also exist in ../de/image.ts.
 * The namespace is split into one file per screen under ./image/ (same split in ../de/image/).
 */
import { extras } from './image/extras'
import { gallery } from './image/gallery'
import { jobs } from './image/jobs'
import { mode } from './image/mode'
import { nightShift } from './image/nightShift'
import { projects } from './image/projects'
import { storyboard } from './image/storyboard'
import { tools } from './image/tools'
import { viewer } from './image/viewer'

export const image = { mode, viewer, tools, gallery, extras, jobs, storyboard, projects, nightShift }
