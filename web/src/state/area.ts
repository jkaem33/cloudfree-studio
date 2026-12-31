/** Opens one area of the workspace from anywhere, for example from the start page of the chat. */
export type WorkArea = 'overview' | 'workflowTab' | 'soundTab' | 'visualTab' | 'timeline' | 'textTab' | 'learnTab'

export const OPEN_AREA_EVENT = 'studio:area'
export const openArea = (area: WorkArea) => window.dispatchEvent(new CustomEvent<WorkArea>(OPEN_AREA_EVENT, { detail: area }))

export const CHAT_WITH_EVENT = 'studio:chat-with'
/** Opens a new chat with this text as a quote; the person writes the question below it. Nothing is sent. */
export const continueInChat = (text: string) => window.dispatchEvent(new CustomEvent<string>(CHAT_WITH_EVENT, { detail: text }))
