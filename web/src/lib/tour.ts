/**
 * The steps of the tour: which control each one shows, and when the person has done it.
 *
 * The tour shows the real interface, so a step names its control by selector, best first. The first one
 * that is on screen counts: on a phone, what stands in the sidebar is reached through the menu button.
 */
import { t, type MessageKey } from '../i18n'

export type TourId = 'ask' | 'attach' | 'image' | 'note' | 'workspace' | 'help'

export interface TourWorld {
  /** The chat is on screen with all its messages. */
  chat: boolean
  /** Messages of the person in the chat on screen. */
  asked: number
  /** Files attached to the message that is being written. */
  files: number
  /** Image jobs, finished ones included. */
  jobs: number
  imagePage: boolean
  settingsPage: boolean
  /** A note is being written right now. */
  noteCard: boolean
  workspace: boolean
}

export interface TourStep {
  id: TourId
  /** Where the control is. The tour goes there when the step begins. */
  page: 'chat' | null
  targets: () => string[]
  done: (now: TourWorld, start: TourWorld, last: TourWorld) => boolean
}

const MENU = '.pane-head__menu'
const label = (key: MessageKey) => `[aria-label="${CSS.escape(t(key))}"]`

export const TOUR: readonly TourStep[] = [
  { id: 'ask', page: 'chat', targets: () => ['#composer-input'], done: (now, start) => now.asked > start.asked },
  { id: 'attach', page: 'chat', targets: () => ['.composer__docs', label('chatMore.plus.label')], done: (now, start) => now.files > start.files },
  {
    id: 'image', page: null,
    targets: () => ['#image-prompt', '.mode-switch__opt[href="/bild"]', '.tabbar .tab:nth-child(2)', MENU],
    done: (now, start) => now.jobs > start.jobs,
  },
  {
    id: 'note', page: 'chat',
    targets: () => ['.note-suggest', label('chat.user.remember'), '#composer-input'],
    // saved or put away: either way the person has seen it
    done: (now, _start, last) => last.noteCard && !now.noteCard,
  },
  { id: 'workspace', page: null, targets: () => ['[data-tour="workspace"]', MENU], done: (now) => now.workspace },
  { id: 'help', page: null, targets: () => ['.brand__settings', MENU], done: (now) => now.settingsPage },
]

/** Really on screen: a closed side menu is still in the page, only pushed out at the left. */
export function shown(el: Element): boolean {
  if (!el.getClientRects().length || el.closest('[inert]')) return false
  const { left, right } = el.getBoundingClientRect()
  return right > 1 && left < window.innerWidth - 1 && getComputedStyle(el).visibility !== 'hidden'
}

/** The control on screen for these selectors, best first. */
export function findTarget(selectors: string[], root: ParentNode = document): HTMLElement | null {
  for (const selector of selectors) {
    const hits = [...root.querySelectorAll<HTMLElement>(selector)].filter(shown)
    if (hits.length) return hits[hits.length - 1]
  }
  return null
}

const count = (selector: string) => [...document.querySelectorAll(selector)].filter(shown).length

export function look(jobs: number): TourWorld {
  return {
    chat: count('#composer-input') > 0 && !document.querySelector('.conv-skeleton'),
    asked: count('.msg--user'),
    files: count('.composer__docs .doc-chip, .composer__images img'),
    jobs,
    imagePage: count('#image-prompt') > 0,
    settingsPage: count('main.settings') > 0,
    noteCard: count('.note-suggest') > 0,
    workspace: document.querySelector('dialog.workspace[open]') !== null,
  }
}

const GAP = 14
const EDGE = 12
export interface Box { left: number; top: number; width: number; height: number }

/** Where the card goes: beside the control where there is room, never on top of it, always inside the window. */
export function place(target: Box | null, card: { width: number; height: number }, view: { width: number; height: number }): { left: number; top: number } {
  const clamp = (value: number, max: number) => Math.max(EDGE, Math.min(value, max - EDGE))
  const maxLeft = view.width - card.width, maxTop = view.height - card.height
  if (!target) return { left: clamp(maxLeft / 2, maxLeft), top: clamp(maxTop - 24, maxTop) }
  const right = target.left + target.width, bottom = target.top + target.height
  const left = clamp(target.left + target.width / 2 - card.width / 2, maxLeft)
  if (target.top - GAP - card.height >= EDGE) return { left, top: target.top - GAP - card.height }
  if (bottom + GAP + card.height <= view.height - EDGE) return { left, top: bottom + GAP }
  const top = clamp(target.top + target.height / 2 - card.height / 2, maxTop)
  if (right + GAP + card.width <= view.width - EDGE) return { left: right + GAP, top }
  if (target.left - GAP - card.width >= EDGE) return { left: target.left - GAP - card.width, top }
  // no room anywhere: the half of the window the control is not in
  return { left, top: target.top + target.height / 2 > view.height / 2 ? EDGE : clamp(maxTop, maxTop) }
}

// ---- offered once -------------------------------------------------------------------------------

const KEY = 'studio.tour.v1'
export function tourSeen(): boolean {
  try {
    return localStorage.getItem(KEY) !== null
  } catch {
    return true // nothing can be remembered here: rather never offer than every time
  }
}
export function rememberTour() {
  try {
    localStorage.setItem(KEY, 'seen')
  } catch {
    /* see tourSeen */
  }
}
