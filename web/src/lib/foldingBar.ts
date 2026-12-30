import { useLayoutEffect, type RefObject } from 'react'

/**
 * The bar of an image or video composer is one row as long as it can be. When its controls would overflow
 * (phone, split view, 200 % zoom) it folds step by step (`data-tight`: times, chip labels, the keys); still too
 * wide, it wraps (`data-wrap`, not observed: no loop). Nothing ever sits outside the composer.
 */
export function useFoldingBar(ref: RefObject<HTMLElement | null>) {
  useLayoutEffect(() => {
    const bar = ref.current
    if (!bar) return
    const check = () => {
      const was = bar.hasAttribute('data-tight')
      // measure the unfolded row (synchronous: no paint in between)
      bar.removeAttribute('data-wrap')
      if (was) bar.removeAttribute('data-tight')
      const tight = bar.scrollWidth > bar.clientWidth + 1
      if (tight) bar.setAttribute('data-tight', '')
      if (tight && bar.scrollWidth > bar.clientWidth + 1) bar.setAttribute('data-wrap', '')
    }
    check()
    // next frame, not inside the observer: wrapping changes the bar's height (ResizeObserver loop)
    let frame = 0
    const resize = new ResizeObserver(() => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(check)
    })
    resize.observe(bar)
    // chips change (recording pill, seed summary, helper running): measure again
    const mutate = new MutationObserver(check)
    mutate.observe(bar, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['class'] })
    return () => {
      cancelAnimationFrame(frame)
      resize.disconnect()
      mutate.disconnect()
    }
  }, [ref])
}
