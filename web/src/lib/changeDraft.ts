import { useCallback, useMemo, useState } from 'react'
import { setDraft, useDraft } from './drafts'

/**
 * An unfinished change of a picture ("Change image" in the viewer): the wish and what is painted over.
 * Both stay with the picture until the change is sent, also after Esc, a look at another picture or a
 * quit. The strokes are kept as lines, not as pixels: they are small, and every one can be taken back.
 */

/** One stroke of the brush: its width and its points (x, y, x, y, …) in pixels of the picture. */
export interface Stroke {
  width: number
  points: number[]
}
/** Where the change happens: the whole picture, only the painted part, or a new border around it. */
export type Where = 'whole' | 'marked' | 'outpaint'
interface Area {
  where: Where
  strokes: Stroke[]
}

const textName = (id: string) => 'change.' + id
const areaName = (id: string) => 'change.area.' + id
const NOTHING: Area = { where: 'whole', strokes: [] }

function read(stored: string): Area {
  if (!stored) return NOTHING
  try {
    const { where, strokes } = JSON.parse(stored) as Area
    return { where, strokes: strokes.filter((s) => s.width > 0 && s.points.length > 1) }
  } catch {
    return NOTHING
  }
}

export function useChange(id: string) {
  const [text, setText] = useDraft(textName(id))
  const [stored, setStored] = useDraft(areaName(id))
  const area = useMemo(() => read(stored), [stored])
  /** What "Clear" took away: Undo brings it back. */
  const [cleared, setCleared] = useState<{ id: string; strokes: Stroke[] }>()
  const write = useCallback(
    (change: (now: Area) => Area) =>
      setStored((now) => {
        const next = change(read(now))
        return next.where === 'whole' && !next.strokes.length ? '' : JSON.stringify(next)
      }),
    [setStored],
  )
  const setWhere = useCallback((where: Where) => write((now) => ({ ...now, where })), [write])
  const back = cleared?.id === id && !area.strokes.length ? cleared.strokes : undefined
  return {
    text,
    setText,
    ...area,
    setWhere,
    add: (stroke: Stroke) => write((now) => ({ ...now, strokes: [...now.strokes, stroke] })),
    clear: () => {
      setCleared({ id, strokes: area.strokes })
      write((now) => ({ ...now, strokes: [] }))
    },
    /** Takes back the last stroke, or "Clear". */
    undo: back || area.strokes.length
      ? () => {
          if (back) setCleared(undefined)
          write((now) => ({ ...now, strokes: back ?? now.strokes.slice(0, -1) }))
        }
      : undefined,
    /** The change is on its way. */
    done: () => {
      setDraft(textName(id), '')
      setDraft(areaName(id), '')
    },
    started: !!text.trim() || !!area.strokes.length,
  }
}
export type Change = ReturnType<typeof useChange>

/** The picture is shown much smaller than this; more pixels would only make a stroke slow. */
const LONG_EDGE = 2048
/** Size of the canvas for the strokes of a picture. The server brings the mask to the picture's own size. */
export function maskSize(width: number, height: number) {
  const scale = Math.min(1, LONG_EDGE / Math.max(width, height))
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)), scale }
}

export function drawStroke(ctx: CanvasRenderingContext2D, { width, points }: Stroke, scale: number, from = 0) {
  ctx.lineCap = 'round'
  ctx.lineJoin = 'round'
  ctx.lineWidth = width * scale
  ctx.beginPath()
  ctx.moveTo(points[from] * scale, points[from + 1] * scale)
  // a line of no length would stay invisible
  ctx.lineTo(points[from] * scale + 0.01, points[from + 1] * scale)
  for (let i = from + 2; i < points.length; i += 2) ctx.lineTo(points[i] * scale, points[i + 1] * scale)
  ctx.stroke()
}

/** The mask for the server: it reads the alpha channel, so the colour does not matter. */
export function maskBlob(strokes: Stroke[], width: number, height: number) {
  const canvas = document.createElement('canvas')
  const size = maskSize(width, height)
  canvas.width = size.width
  canvas.height = size.height
  const ctx = canvas.getContext('2d')!
  for (const stroke of strokes) drawStroke(ctx, stroke, size.scale)
  return new Promise<Blob | null>((done) => canvas.toBlob(done, 'image/png'))
}
