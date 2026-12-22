import {applyLook,matrices,recolor} from './looks'

export const neutral = {shadows:64, midtones:128, highlights:192, warmth:0,
  shape:'none' as 'none'|'ellipse'|'rectangle', centerX:50, centerY:50, radiusX:45, radiusY:45, feather:10, inverse:false}
type Grade = typeof neutral
export function toneTable(g:Grade) {
  const anchors=[0,g.shadows,g.midtones,g.highlights,255]
  return Uint8ClampedArray.from({length:256},(_,i)=>{
    const k=Math.floor(i/64)
    return anchors[k]+(anchors[k+1]-anchors[k])*(i-64*k)/(k===3?63:64)
  })
}
export function maskAlpha(g:Grade,x:number,y:number) {
  const dx=Math.abs((x-g.centerX)/g.radiusX),dy=Math.abs((y-g.centerY)/g.radiusY)
  const d=g.shape==='ellipse'?Math.sqrt(dx*dx+dy*dy):Math.max(dx,dy)
  const a=g.feather ? Math.min(1,Math.max(0,(1-d)*100/g.feather)) : Number(d<=1)
  return g.inverse?1-a:a
}
type Look = {grade?:Grade; brightness:number; contrast:number; saturation:number}
// Computed layers of the pictures in use. Two copies of one layer can have different settings.
const cache=new WeakMap<ImageBitmap,Map<string,HTMLCanvasElement>>()
/** Curve, warmth, brightness and contrast work per channel: one table each instead of steps per pixel. */
function channelTables({grade:g=neutral,brightness,contrast}:Look) {
  const tone=toneTable(g), steps=matrices(`brightness(${brightness/100}) contrast(${contrast/100})`)
  return [g.warmth,0,-g.warmth].map(shift=>Uint8ClampedArray.from({length:256},(_,i)=>{
    const v=Math.min(255,Math.max(0,tone[i]+shift))/255
    return recolor(steps,[v,v,v])[0]*255
  }))
}
function develop(input:ImageBitmap|HTMLCanvasElement,layer:Look,colorSpace:PredefinedColorSpace="srgb") {
  const {grade:g,brightness,contrast,saturation}=layer
  if(!g && brightness===100 && contrast===100 && saturation===100)return input
  const key=colorSpace+JSON.stringify([g,brightness,contrast,saturation])
  const known=input instanceof HTMLCanvasElement?undefined:cache.get(input)??new Map<string,HTMLCanvasElement>()
  const old=known?.get(key)
  if(old)return old
  const c=document.createElement('canvas')
  c.width=input.width;c.height=input.height
  const ctx=c.getContext('2d',{colorSpace})!
  ctx.drawImage(input,0,0)
  const image=ctx.getImageData(0,0,c.width,c.height,{colorSpace})
  const data=image.data,[red,green,blue]=channelTables(layer)
  for(let i=0;i<data.length;i+=4){
    data[i]=red[data[i]]
    data[i+1]=green[data[i+1]]
    data[i+2]=blue[data[i+2]]
    if(g && g.shape!=='none')data[i+3]*=maskAlpha(g,(i/4%c.width+.5)*100/c.width,(Math.floor(i/4/c.width)+.5)*100/c.height)
  }
  if(saturation!==100)applyLook(data,matrices(`saturate(${saturation/100})`))
  ctx.putImageData(image,0,0)
  if(known && !(input instanceof HTMLCanvasElement)){known.set(key,c);cache.set(input,known)}
  return c
}
function parseGrade(g:Grade): Grade {
  if(!g || !['none','ellipse','rectangle'].includes(g.shape)) throw Error()
  return {shape:g.shape,inverse:!!g.inverse,shadows:numeric(g.shadows,0,255),midtones:numeric(g.midtones,0,255),
    highlights:numeric(g.highlights,0,255),warmth:numeric(g.warmth,-80,80),centerX:numeric(g.centerX,0,100),
    centerY:numeric(g.centerY,0,100),radiusX:numeric(g.radiusX,1,100),radiusY:numeric(g.radiusY,1,100),feather:numeric(g.feather,0,100)}
}

export interface Layer {
  grade?: Grade
  image: ImageBitmap
  x: number
  y: number
  scale: number
  opacity: number
  name: string
  angle: number
  flip: boolean
  visible: boolean
  locked: boolean
  blend: 'normal' | 'multiply' | 'screen' | 'overlay'
  brightness: number
  contrast: number
  saturation: number
}
/** What a project can hold, checked before work starts and again when a file is opened. */
export const LAYERS = 12, SIDE = 6144, LAYER_PIXELS = 18_000_000, TOTAL_PIXELS = 64_000_000
export const pixelsOf = (layers: Layer[]) => layers.reduce((n, { image }) => n + image.width * image.height, 0)
/** The largest size of a picture that still fits into one layer. */
export function fitLayer(width: number, height: number) {
  const scale = Math.min(1, SIDE / width, SIDE / height, Math.sqrt(LAYER_PIXELS / (width * height)))
  return scale === 1 ? { width, height } : { width: Math.max(1, Math.floor(width * scale)), height: Math.max(1, Math.floor(height * scale)) }
}
export type Project = { colorSpace?:PredefinedColorSpace; layers: Layer[]; index: number; border: number; width: number; height: number }
export const emptyProject: Project = { layers: [], index: 0, border: 0, width: 400, height: 300 }
export function makeLayer(image: ImageBitmap, name: string): Layer {
  return { image, name, x: 0, y: 0, scale: 1, opacity: 1, angle: 0, flip: false,
    visible: true, locked: false, blend: 'normal', brightness: 100, contrast: 100, saturation: 100 }
}
export function pixelAt(layer: Layer, border: number, x: number, y: number) {
  const cx = layer.image.width / 2, cy = layer.image.height / 2
  const dx = (x - border - layer.x) / layer.scale - cx
  const dy = (y - border - layer.y) / layer.scale - cy
  const angle = layer.angle * Math.PI / 180
  return {x: cx + (layer.flip ? -1 : 1) * (dx * Math.cos(angle) + dy * Math.sin(angle)),
    y: cy + dy * Math.cos(angle) - dx * Math.sin(angle)}
}

export function trimCanvas(p: Project, left: number, top: number, right: number, bottom: number) {
  if (![left,top,right,bottom].every(v => Number.isInteger(v) && v >= 0)) return
  const width = p.width - left - right, height = p.height - top - bottom
  const layers = p.layers.map(l => ({...l, x: l.x-left, y: l.y-top}))
  if (width > 0 && height > 0 && layers.every(l => l.x >= -6144 && l.y >= -6144))
    return {...p, width, height, layers}
}

/** The same picture; which layer is selected does not count. */
export const sameContent = (a: Project, b: Project) => a.layers === b.layers && a.border === b.border &&
  a.width === b.width && a.height === b.height && (a.colorSpace ?? 'srgb') === (b.colorSpace ?? 'srgb')

export function draw(target: HTMLCanvasElement, project: Project, preview?: HTMLCanvasElement) {
  const { layers, border, width, height } = project
  if (target.width !== width + 2 * border) target.width = width + 2 * border
  if (target.height !== height + 2 * border) target.height = height + 2 * border
  const context = target.getContext('2d',{colorSpace:project.colorSpace??'srgb'})
  if (!context) return
  context.imageSmoothingQuality = 'high'
  context.clearRect(0, 0, target.width, target.height)
  const used = new Set<CanvasImageSource>()
  for (const layer of layers) {
    if (!layer.visible) continue
    const w = layer.image.width * layer.scale, h = layer.image.height * layer.scale
    context.save()
    context.globalAlpha = layer.opacity
    context.globalCompositeOperation = layer.blend === 'normal' ? 'source-over' : layer.blend
    context.translate(layer.x + border + w / 2, layer.y + border + h / 2)
    context.rotate(layer.angle * Math.PI / 180)
    context.scale(layer.flip ? -1 : 1, 1)
    const picture = develop(preview && layer === layers[project.index] ? preview : layer.image, layer, project.colorSpace)
    used.add(picture)
    context.drawImage(picture, -w / 2, -h / 2, w, h)
    context.restore()
  }
  // Every slider step makes a new version of the layer: keep only what is on the canvas
  if (!preview) for (const { image } of layers) {
    cache.get(image)?.forEach((canvas, key, versions) => { if (!used.has(canvas)) versions.delete(key) })
  }
}
/** The picture of a layer in the colours of its project, as it is written to a file. */
export function flat(image: ImageBitmap, colorSpace?: PredefinedColorSpace) {
  const buffer = document.createElement('canvas')
  buffer.width = image.width
  buffer.height = image.height
  buffer.getContext('2d', { colorSpace: colorSpace ?? 'srgb' })!.drawImage(image, 0, 0)
  return buffer
}
export function serialize(project: Project) {
  const layers = project.layers.map(({image, ...layer}) => ({ ...layer, png: flat(image, project.colorSpace).toDataURL('image/png') }))
  return JSON.stringify({ ...project, layers, version: 1 })
}
function numeric(value: unknown, min: number, max: number, integer = true) {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < min || value > max ||
      (integer && !Number.isInteger(value))) throw Error('Invalid dimensions')
  return value
}
export async function deserialize(json: string): Promise<Project> {
  return restore(JSON.parse(json), async (png) => {
    if (!png.startsWith('data:image/png;base64,')) throw Error()
    return Uint8Array.from(atob(png.slice(22)), c => c.charCodeAt(0))
  })
}
/** Checks a project from outside. `load` gets the bytes of a picture from what its layer says in `png`. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export async function restore(data: any, load: (png: string) => Promise<Uint8Array<ArrayBuffer>>): Promise<Project> {
  if (data.version !== 1 || !Array.isArray(data.layers) || !data.layers.length || data.layers.length > LAYERS) throw Error()
  const width = numeric(data.width,1,6144), height = numeric(data.height,1,6144)
  const border = numeric(data.border,0,512)
  if (width * height > LAYER_PIXELS) throw Error()
  const layers: Layer[] = []
  let pixels = 0
  try {
    for (const entry of data.layers) {
      if (typeof entry.png !== 'string' || typeof entry.name !== 'string' || !['normal','multiply','screen','overlay'].includes(entry.blend)) throw Error()
      const bytes = await load(entry.png)
      const view = new DataView(bytes.buffer)
      if (view.getUint32(0) !== 0x89504e47 || view.getUint32(12) !== 0x49484452) throw Error()
      const w = numeric(view.getUint32(16),1,6144), h = numeric(view.getUint32(20),1,6144)
      pixels += w*h
      if (pixels > TOTAL_PIXELS || w*h > LAYER_PIXELS) throw Error()
      layers.push({
        grade:entry.grade===undefined?undefined:parseGrade(entry.grade),
        name: entry.name.slice(0,255), blend: entry.blend,
        x: numeric(entry.x,-6144,6144), y: numeric(entry.y,-6144,6144), angle: numeric(entry.angle,-180,180),
        scale: numeric(entry.scale,0,12,false), opacity: numeric(entry.opacity,0,1,false),
        brightness: numeric(entry.brightness,0,200), contrast: numeric(entry.contrast,0,200),
        saturation: numeric(entry.saturation,0,200), visible: !!entry.visible, locked: !!entry.locked, flip: !!entry.flip,
        image: await createImageBitmap(new Blob([bytes],{type:'image/png'})),
      })
    }
    if(data.colorSpace!==undefined && !['srgb','display-p3'].includes(data.colorSpace))throw Error()
    return { colorSpace:data.colorSpace,layers, index: numeric(data.index,0,layers.length-1), border, width, height }
  } catch (e) {
    for (const layer of layers) layer.image.close()
    throw e
  }
}
