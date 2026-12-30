import type { Model } from '../api/models'
import { newVideo } from '../state/videos'

/**
 * The areas of the workspace and the tools in each of them. One list for the bar of areas, the start page,
 * the choice beside a tool, the guide and the command palette. Texts: `work.tool.<id>`.
 */
export const TABS = ['overview', 'workflowTab', 'soundTab', 'visualTab', 'timeline', 'textTab', 'learnTab'] as const
export type Tab = (typeof TABS)[number]
export type Area = Exclude<Tab, 'overview'>
export const AREAS = TABS.slice(1) as Area[]

export const TOOLS = {
  workflowTab: ['steps', 'goal', 'batch', 'schedule', 'graph'],
  soundTab: ['speak', 'transcribe', 'talk', 'song', 'compose', 'split'],
  visualTab: ['clip', 'layers', 'convert', 'compare', 'render'],
  timeline: ['film'],
  textTab: ['folder', 'diff', 'code'],
  learnTab: ['learn'],
} as const
export type Tool = (typeof TOOLS)[Area][number]
export const ALL_TOOLS = AREAS.flatMap(area => [...TOOLS[area]] as Tool[])

/** What an area shows first. "New clip" only leads out of the workspace, so it is never the open one. */
export const FIRST: Record<Area, Tool> = {
  workflowTab: 'steps', soundTab: 'speak', visualTab: 'layers', timeline: 'film', textTab: 'folder', learnTab: 'learn',
}
export const areaOf = (tool: Tool) => AREAS.find(area => (TOOLS[area] as readonly Tool[]).includes(tool))!

/** The tool a model of the Models page works in. */
export function toolFor(model: Model): Tool {
  const kind = model.compatibility?.architecture || model.id
  if (model.backend === 'acestep') return 'song'
  if (model.role === 'singing') return 'compose'
  if ((model.backend === 'mlx' && model.role === 'image') || (model.backend === 'sdcpp' && model.role === 'upscale') || model.role === 'control' ||
    ['realesrgan', 'wav2lip-96'].includes(model.id) || ['minimax-h3-ref2va', 'seedvr2-3b'].includes(kind)) return 'convert'
  if (model.render_target) return 'render'
  return model.role === 'music' ? 'split' : model.role === 'tts' ? 'speak' : 'transcribe'
}

export const WORKSPACE_TOOL_EVENT = 'studio:workspace-tool'
/** Opens the workspace at one tool, from anywhere. A new clip is made in the video area. */
export const openTool = (tool: Tool) => {
  if (tool === 'clip') newVideo()
  else window.dispatchEvent(new CustomEvent(WORKSPACE_TOOL_EVENT, { detail: tool }))
}
