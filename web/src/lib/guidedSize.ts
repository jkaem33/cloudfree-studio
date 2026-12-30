/** How large the picture gets that a transformation returns. Same rules as film.py on the server. */
export type Size = {width:number;height:number}

const EDGES = [512,768,1024,1536,2048]

/** The working sizes a model offers. Real-ESRGAN writes up to 4096 px on the long side.
 *  Wan was trained for larger pictures: 512 px is only for a quick look. */
export const edges = (kind:'wan'|'lips'|'restore'|'upscale'|'other', zoom=1) =>
  kind==='wan'?[512,832]:kind==='lips'||kind==='restore'||kind==='upscale'&&zoom===2?EDGES:EDGES.slice(0,3)

/** The smallest working size that keeps every pixel of the source, or the largest one. */
export const bestEdge = (options:number[], {width,height}:Size) =>
  options.find(edge=>edge>=Math.max(width,height))??options.at(-1)!

/** Making a picture larger has to give more pixels: the first size clearly above the source, or the largest one.
 *  A film calculates every frame, so it only goes one step up. */
export const largerEdge = (options:number[], {width,height}:Size, film=false) =>
  options.find(edge=>edge>Math.max(width,height)*(film?1:1.5))??options.at(-1)!

const even = (value:number) => Math.max(2,Math.round(value/2)*2)

/** Upscaling and lip sync keep the exact shape and never enlarge the input. */
export function exactSize({width,height}:Size, edge:number, scale=1):Size {
  const ratio=Math.min(1,edge/Math.max(width,height))
  return {width:even(width*ratio)*scale,height:even(height*ratio)*scale}
}

/** Upscaling a picture. The server scales it with Pillow's thumbnail(): the short side takes the whole number
 *  that keeps the shape best, and unlike a video it may be odd. */
export function stillSize({width,height}:Size, edge:number, scale=1):Size {
  if(Math.max(width,height)<=edge)return {width:width*scale,height:height*scale}
  const wide=width>=height, shape=width/height, exact=wide?edge/shape:edge*shape
  const off=(side:number)=>side?Math.abs(shape-(wide?edge/side:side/edge)):0
  const low=Math.floor(exact), high=Math.ceil(exact), side=Math.max(1,off(high)<off(low)?high:low)
  return {width:(wide?edge:side)*scale,height:(wide?side:edge)*scale}
}

/** Painting models work on a canvas in steps of 64; the result is the part with the picture. */
export function canvasSize({width,height}:Size, edge:number):Size {
  const side=(value:number)=>Math.max(256,Math.ceil(Math.round(value*edge/Math.max(width,height))/64)*64)
  const w=side(width), h=side(height), scale=Math.min(w/width,h/height)
  return {width:Math.min(w,even(width*scale)),height:Math.min(h,even(height*scale))}
}
