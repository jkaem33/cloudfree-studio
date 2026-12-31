/** The part of a picture that stays when it is cropped, in whole pixels of the picture. */
export type Box = { x: number; y: number; width: number; height: number }
type Size = { width: number; height: number }
/** What a frame is held by: a side or a corner, named like the points of the compass. */
export type Edge = 'nw' | 'n' | 'ne' | 'e' | 'se' | 's' | 'sw' | 'w'
/** What is cut off: left, top, right, bottom. */
export type Trim = [number, number, number, number]

/** A smaller frame could not be taken hold of again; the number fields go down to one pixel. */
const LEAST = 8
const between = (value: number, min: number, max: number) => Math.max(min, Math.min(max, value))

export const toTrim = (box: Box, { width, height }: Size): Trim => [box.x, box.y, width - box.x - box.width, height - box.y - box.height]
export const toBox = ([left, top, right, bottom]: Trim, { width, height }: Size): Box =>
  ({ x: left, y: top, width: width - left - right, height: height - top - bottom })

export function moveBox(box: Box, dx: number, dy: number, { width, height }: Size): Box {
  return { ...box, x: between(Math.round(box.x + dx), 0, width - box.width), y: between(Math.round(box.y + dy), 0, height - box.height) }
}

/** One edge or corner is pulled, the opposite one stays. With `ratio` (width to height) the shape stays as well. */
export function resizeBox(box: Box, edge: Edge, dx: number, dy: number, size: Size, ratio?: number): Box {
  const right = box.x + box.width, bottom = box.y + box.height
  const west = edge.includes('w'), north = edge.includes('n')
  const wide = west || edge.includes('e'), high = north || edge.includes('s')
  /** How far the frame can grow to the side it is pulled to. */
  const roomX = west ? right : size.width - box.x, roomY = north ? bottom : size.height - box.y
  let width = box.width + (west ? -dx : wide ? dx : 0), height = box.height + (north ? -dy : high ? dy : 0)
  if (ratio) {
    // An edge pulls both sides next to it along, evenly around the middle
    const middleX = box.x + box.width / 2, middleY = box.y + box.height / 2
    const mostX = wide ? roomX : 2 * Math.min(middleX, size.width - middleX), mostY = high ? roomY : 2 * Math.min(middleY, size.height - middleY)
    const most = Math.min(mostX, mostY * ratio)
    width = between(wide && high ? Math.max(width, height * ratio) : wide ? width : height * ratio, Math.min(most, LEAST * Math.max(1, ratio)), most)
    height = width / ratio
    const x = west ? right - width : wide ? box.x : middleX - width / 2, y = north ? bottom - height : high ? box.y : middleY - height / 2
    return whole({ x, y, width, height }, size)
  }
  width = between(Math.round(width), Math.min(LEAST, roomX), roomX)
  height = between(Math.round(height), Math.min(LEAST, roomY), roomY)
  return { x: west ? right - width : box.x, y: north ? bottom - height : box.y, width, height }
}

/** The largest frame of this shape, around the middle of the one before. */
export function shapeBox(box: Box, ratio: number, size: Size): Box {
  const width = Math.min(size.width, size.height * ratio), height = width / ratio
  return whole({ x: box.x + (box.width - width) / 2, y: box.y + (box.height - height) / 2, width, height }, size)
}

function whole(box: Box, size: Size): Box {
  const width = between(Math.round(box.width), 1, size.width), height = between(Math.round(box.height), 1, size.height)
  return moveBox({ ...box, width, height }, 0, 0, size)
}
