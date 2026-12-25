import { useLayoutEffect, type RefObject } from 'react'

/** The pane learns how high its composer is: the content runs under it and ends above it (glass.css). */
export function useDock(wrap: RefObject<HTMLElement | null>) {
  useLayoutEffect(() => {
    const el = wrap.current
    const pane = el?.parentElement
    if (!el || !pane) return
    const measure = () => {
      // 0 while the pane is hidden behind the other mode: keep the last height, so nothing jumps
      if (el.offsetHeight) pane.style.setProperty('--dock-h', `${el.offsetHeight}px`)
    }
    measure()
    const size = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure)
    size?.observe(el)
    return () => {
      size?.disconnect()
      pane.style.removeProperty('--dock-h')
    }
  }, [wrap])
}

/** The part of a scroll area that neither the header nor the composer covers, in the window. */
export function clearView(scroller: Element): { top: number; bottom: number; height: number } {
  const box = scroller.getBoundingClientRect()
  const style = getComputedStyle(scroller)
  const top = box.top + (parseFloat(style.paddingTop) || 0)
  const bottom = box.bottom - (parseFloat(style.paddingBottom) || 0)
  return { top, bottom, height: bottom - top }
}
