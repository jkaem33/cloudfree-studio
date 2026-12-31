import { useLayoutEffect, useRef, useState } from 'react'

/**
 * The same functions at every drawing, which always do what the newest drawing would do. A memoised part of the page
 * that gets them is drawn again only when something it shows has changed. For events only, not while drawing.
 */
export function useSteady<T extends Record<string, (...args: never[]) => unknown>>(now: T): T {
  const latest = useRef(now)
  useLayoutEffect(() => { latest.current = now })
  return useState(() => Object.fromEntries(Object.keys(now).map((name) => [name, (...args: never[]) => latest.current[name](...args)])) as T)[0]
}
