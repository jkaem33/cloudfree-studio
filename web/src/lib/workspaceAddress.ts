import { useEffect, useEffectEvent, useRef, useSyncExternalStore } from 'react'
import { ALL_TOOLS, type Tool } from './workspaceTools'

/**
 * The open workspace stands in the address behind the page that lies below it: `/chat/abc#workspace/steps`.
 * Back closes it, and a reload or a bookmark opens it again where it was.
 */
const MARK = '#workspace'
/** The part of the address for the open workspace, else ''. */
export const inAddress = () => (location.hash === MARK || location.hash.startsWith(`${MARK}/`) ? location.hash : '')
/** An unknown tool leads to the overview, and so does the one that only leads out of the workspace. */
const toolIn = (hash: string) => ALL_TOOLS.find(tool => tool !== 'clip' && hash === `${MARK}/${tool}`)

type Place = Tool | 'overview' | null
let place: Place = null
const watching = new Set<() => void>()
/** Where the workspace is open; null while it is closed. */
export const useWorkspacePlace = () => useSyncExternalStore(run => { watching.add(run); return () => { watching.delete(run) } }, () => place)
function tell(next: Place) {
  place = next
  watching.forEach(run => run())
}

let renamed: { from: string; to: string } | undefined
/** Gives the page another address (a new chat got its id), also while the workspace lies over it. */
export function renamePage(path: string, state: unknown) {
  if (!inAddress()) return history.replaceState(state, '', path)
  // the entry below has the old one: Back must not lead to another chat
  renamed = { from: location.pathname, to: path }
  history.replaceState(history.state, '', path + location.hash)
}

const add = (hash: string) => history.pushState({ workspace: true }, '', location.pathname + location.search + hash)

/** `leave` closes the workspace; false: the person wants to stay. */
export function useWorkspaceAddress(open: boolean, tool: Tool | undefined, enter: (tool?: Tool) => void, leave: () => boolean) {
  const hash = tool ? `${MARK}/${tool}` : MARK
  const was = useRef(false)
  const goingBack = useRef(false)
  const pop = useEffectEvent(() => {
    // the browser steps back a moment after the workspace has closed: it can be open again by then
    const reopened = goingBack.current && open
    goingBack.current = false
    const now = inAddress()
    if (now) return enter(toolIn(now))
    if (renamed?.from === location.pathname) history.replaceState(history.state, '', renamed.to)
    renamed = undefined
    if (reopened) add(hash)
    else if (open && !leave()) history.forward()
  })
  useEffect(() => {
    // before the listener of the page: it reads the address too
    const listen = () => pop()
    window.addEventListener('popstate', listen, true)
    if (inAddress()) listen()
    return () => window.removeEventListener('popstate', listen, true)
  }, [])
  useEffect(() => {
    const now = inAddress()
    tell(open ? tool ?? 'overview' : null)
    if (open && !now) add(hash)
    else if (open && now !== hash) history.replaceState(history.state, '', location.pathname + location.search + hash)
    else if (!open && was.current && now) {
      goingBack.current = !!(history.state as { workspace?: boolean } | null)?.workspace
      if (goingBack.current) history.back()
      else history.replaceState(null, '', location.pathname + location.search)
    }
    was.current = open
  }, [open, tool, hash])
  useEffect(() => () => tell(null), [])
}
