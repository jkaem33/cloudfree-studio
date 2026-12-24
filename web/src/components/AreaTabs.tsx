import { useLayoutEffect, useRef } from 'react'

/**
 * The areas of the workspace. The mark slides to the chosen one and brings a soft light with it
 * (workspace.css). It is a drawing only: `aria-pressed` says which area is open.
 */
export function AreaTabs<T extends string>({ tabs, value, name, disabled, onChoose }: {
  tabs: readonly T[]; value: T; name: (tab: T) => string; disabled: boolean; onChoose: (tab: T) => void
}) {
  const bar = useRef<HTMLDivElement>(null)

  useLayoutEffect(() => {
    const el = bar.current
    if (!el) return
    const place = () => {
      const tab = el.querySelector<HTMLElement>('[aria-pressed=true]')
      if (!tab) return
      const at = { x: tab.offsetLeft, y: tab.offsetTop, w: tab.offsetWidth, h: tab.offsetHeight }
      for (const [key, px] of Object.entries(at)) el.style.setProperty(`--mark-${key}`, `${px}px`)
      // the light needs a dark ground above it: only while all areas stand in one row
      el.toggleAttribute('data-rows', el.clientHeight > at.h * 1.8)
    }
    place()
    const size = new ResizeObserver(place)
    size.observe(el)
    return () => size.disconnect()
  }, [value, tabs, name])

  // the first place is not a move
  useLayoutEffect(() => {
    const id = requestAnimationFrame(() => bar.current?.setAttribute('data-slides', ''))
    return () => cancelAnimationFrame(id)
  }, [])

  return <div className="area-tabs" ref={bar}>
    <span className="area-tabs__mark" aria-hidden />
    {tabs.map((tab, i) => <button key={tab} type="button" className="btn btn--sm" disabled={disabled}
      aria-pressed={value === tab} aria-keyshortcuts={'Alt+' + (i + 1)} onClick={() => onChoose(tab)}>
      {name(tab)}</button>)}
  </div>
}
