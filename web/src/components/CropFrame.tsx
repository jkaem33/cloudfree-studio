import { useRef } from 'react'
import { moveBox, resizeBox, type Box, type Edge } from '../lib/crop'
import { useT } from '../i18n'

const EDGES: Edge[] = ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w']

/**
 * The frame over a picture that is cropped. It lies on an element that is exactly as large as the picture as shown:
 * `size` in its own pixels, `border` around it. Each hold is a button: dragged with the mouse or a finger, or moved
 * with the arrow keys.
 */
export function CropFrame({ box, size, border = 0, ratio, onBox, disabled }: {
  box: Box; size: { width: number; height: number }; border?: number
  /** Width to height that has to stay. */
  ratio?: number
  onBox: (box: Box) => void
  disabled?: boolean
}) {
  const t = useT()
  const frame = useRef<HTMLDivElement>(null)
  const drag = useRef<{ x: number; y: number; from: Box; scale: number } | null>(null)
  const pull = (from: Box, edge: Edge | undefined, dx: number, dy: number) =>
    onBox(edge ? resizeBox(from, edge, dx, dy, size, ratio) : moveBox(from, dx, dy, size))
  const all = { width: size.width + 2 * border, height: size.height + 2 * border }
  const share = (part: number, whole: number) => 100 * part / whole + '%'
  const place = { left: share(box.x + border, all.width), top: share(box.y + border, all.height),
    width: share(box.width, all.width), height: share(box.height, all.height) }

  const hold = (edge?: Edge) => ({
    type: 'button' as const, disabled,
    onPointerDown: (event: React.PointerEvent<HTMLButtonElement>) => {
      if (!event.isPrimary || event.button) return
      event.currentTarget.setPointerCapture(event.pointerId)
      event.currentTarget.focus({ preventScroll: true }) // WebKit does not do that for a button
      const shown = frame.current!.parentElement!.getBoundingClientRect().width
      drag.current = { x: event.clientX, y: event.clientY, from: box, scale: shown ? all.width / shown : 1 }
    },
    onPointerMove: (event: React.PointerEvent) => {
      const d = drag.current
      if (d && event.isPrimary) pull(d.from, edge, (event.clientX - d.x) * d.scale, (event.clientY - d.y) * d.scale)
    },
    onLostPointerCapture: () => { drag.current = null },
    onKeyDown: (event: React.KeyboardEvent) => {
      if (event.key === 'Escape' && drag.current) {
        // back to where the drag began; the editor stays open
        event.preventDefault()
        onBox(drag.current.from)
        drag.current = null
        return
      }
      const step = event.shiftKey ? 10 : 1
      const [dx, dy] = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[event.key] ?? [0, 0]
      if (!dx && !dy) return
      event.preventDefault()
      event.stopPropagation()
      pull(box, edge, dx, dy)
    },
  })
  return <>
    <div className="crop-shade" aria-hidden="true"><div style={place} /></div>
    <div className="crop-frame" ref={frame} style={place} role="group" aria-label={t('creative.crop.frame')}>
      <button {...hold()} className="crop-frame__inside" aria-label={t('creative.crop.move')} />
      {EDGES.map(edge => <button key={edge} {...hold(edge)} className={`crop-frame__hold crop-frame__hold--${edge}`} aria-label={t(`creative.crop.${edge}`)} />)}
    </div>
  </>
}
