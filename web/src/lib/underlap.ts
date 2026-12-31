import { useCallback, useLayoutEffect, type RefObject } from 'react'

/** The pane learns how high its composer is: the content runs under it and ends above it (glass.css).
 *  The answer measures at once, for who needs the room right after the composer changed. */
export function useDock(wrap: RefObject<HTMLElement | null>): () => void {
  const measure = useCallback(() => {
    const el = wrap.current
    // 0 while the pane is hidden behind the other mode: keep the last height, so nothing jumps
    if (el?.offsetHeight) el.parentElement?.style.setProperty('--dock-h', `${el.offsetHeight}px`)
  }, [wrap])
  useLayoutEffect(() => {
    const el = wrap.current
    const pane = el?.parentElement
    if (!el || !pane) return
    measure()
    const size = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure)
    size?.observe(el)
    return () => {
      size?.disconnect()
      pane.style.removeProperty('--dock-h')
    }
  }, [wrap, measure])
  return measure
}

/** The part of a scroll area that neither the header nor the composer covers, in the window. */
export function clearView(scroller: Element): { top: number; bottom: number; height: number } {
  const box = scroller.getBoundingClientRect()
  const style = getComputedStyle(scroller)
  const top = box.top + (parseFloat(style.paddingTop) || 0)
  const bottom = box.bottom - (parseFloat(style.paddingBottom) || 0)
  return { top, bottom, height: bottom - top }
}

/** How much of the chat lies below what can be seen. The room kept free under the newest question does not count. */
export function hiddenBelow(scroller: Element): number {
  let last = scroller.querySelector('.conv')?.lastElementChild
  if (last?.classList.contains('find-boxes')) last = last.previousElementSibling
  // a turn has no box of its own, and an answer can be higher than what stands in it
  const piece = last?.classList.contains('msg-turn') ? last.lastElementChild : last
  const text = piece?.querySelector(':scope > .msg__body') ?? piece
  return text ? Math.max(0, text.getBoundingClientRect().bottom - clearView(scroller).bottom) : 0
}
