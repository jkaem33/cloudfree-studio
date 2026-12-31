import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { X } from 'lucide-react'
import { ApiError, request } from '../api/client'
import {useModelList} from '../state/models'
import {buffer,subject,redraw,widen,workingEdge} from '../lib/retouch'
import { formatNumber, useT } from '../i18n'
import { isMacUI } from '../lib/platform'
import { errorText, useStudio } from '../state/studio'
import { formatMemory } from '../lib/models'
import { keepPage, undoKeys, useHistory } from '../lib/history'
import { useDraft } from '../lib/drafts'
import { earlierLayers, hasLayers, keepLayers, layerMark, loadLayers, putAside, removeEarlier, type Earlier } from '../lib/layerDrafts'
import { shapeBox, toBox, toTrim, type Trim } from '../lib/crop'
import { markUnsaved } from '../lib/unsaved'
import { CropFrame } from './CropFrame'
import { EarlierLayers } from './EarlierLayers'
import { FileField } from './FileField'
import { GetModel } from './GetModel'
import {ModelsButton} from './ModelsButton'
import { NumberField } from './NumberField'
import { neutral, toneTable, pixelAt, trimCanvas, deserialize, draw, emptyProject, fitLayer, makeLayer, pixelsOf, sameContent, serialize,
  LAYERS, LAYER_PIXELS, SIDE, TOTAL_PIXELS, type Layer, type Project } from '../lib/layerProject'
import { downloadText } from '../lib/chatExport'
import { ToGallery } from './ToGallery'
import { cx, useToast, useToastHost } from './ui'
import './creative.css'

const PICTURES = 'image/png,image/jpeg,image/webp'
const UNCUT: Trim = [0, 0, 0, 0]
/** Fixed shapes for cropping, long side to short side. */
const SHAPES = { square: 1, '4:3': 4 / 3, '16:9': 16 / 9, photo: 3 / 2 }
type Shape = 'free' | keyof typeof SHAPES
const clamp = (x: number) => Math.max(-SIDE, Math.min(SIDE, Math.round(x)))
const megapixels = (pixels: number) => formatNumber(pixels / 1e6)
/** The largest picture that is read at all: the photos of today's phones fit, and it takes 800 MB. */
const PICTURE_PIXELS = 200_000_000

/** How many pixels a picture says it has. The browser reads that without unpacking it: a few KB can hold gigabytes. */
function statedPixels(file: Blob) {
  const url = URL.createObjectURL(file)
  const image = new Image()
  return new Promise<number>((done) => {
    image.onload = () => done(image.naturalWidth * image.naturalHeight)
    image.onerror = () => done(0) // no picture: reading it says so
    image.src = url
  }).finally(() => URL.revokeObjectURL(url))
}

/** Bounds the undo history by unique bitmap bytes: a layer can have 72 MB. */
function trimBitmaps(past: Project[]) {
  const seen = new Set<ImageBitmap>()
  const kept: Project[] = []
  let bytes = 0
  for (const snapshot of past.slice(-50).reverse()) {
    for (const { image } of snapshot.layers) {
      if (!seen.has(image)) bytes += image.width * image.height * 4
      seen.add(image)
    }
    if (bytes > 384 * 1024**2) break
    kept.unshift(snapshot)
  }
  return kept
}
/** Layers of the gallery's pictures and of the workspace: they outlive a look at the next picture and a
 *  closed viewer. layerDrafts.ts keeps them with the Studio data as well. */
const drafts = new Map<string, { project: Project; saved: Project; first?: Project }>()

/** `draft` names the picture whose layers are kept. Without it they end with the picture they lie on. */
export function LayerEditor({ url, blob, source, draft, onApply, applyLimit = 8_000_000, disabled, onDirty, icon, place }: {
  url?: string; blob?: Blob
  /** Id of the gallery picture at `url`: a copy saved in the gallery keeps its description and origin. */
  source?: string
  draft?: string; onApply?: (file: File) => void; applyLimit?: number
  /** While the picture below may be replaced: layers begun now would go with it. */
  disabled?: boolean
  /** Unsaved layers have come or gone: without `draft` they end with the picture they lie on. */
  onDirty?: (dirty: boolean) => void
  /** In front of the name of its button. */
  icon?: React.ReactNode
  /** The editor has a place of its own: a picture can be chosen right there, before the window opens. */
  place?: boolean
}) {
  const t = useT()
  const { status } = useStudio()
  const toast = useToast()
  const dialog = useRef<HTMLDialogElement>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  const { now: project, past, future, change: record, replace, undo, redo, settle, events } =
    useHistory<Project>(() => drafts.get(draft ?? '')?.project ?? emptyProject, trimBitmaps)
  const { layers, index, border } = project
  const [saved, setSaved] = useState<Project>(() => drafts.get(draft ?? '')?.saved ?? emptyProject)
  const dirty = layers.length > 0 && !sameContent(project, saved)
  const [first, setFirst] = useState(() => drafts.get(draft ?? '')?.first)
  const [title, setTitle] = useDraft('layer.text')
  const [font, setFont] = useState(48)
  const [color, setColor] = useState('#ffffff')
  const [zoom, setZoom] = useState(100)
  const [tool, setTool] = useState<'panLayer'|'brush'|'eraser'|'clone'|'cropping'>('panLayer')
  const [sample,offset]=useState({x:-40,y:0})
  const [opened,visible]=useState(false)
  useToastHost(dialog, opened)
  const catalog=useModelList(opened), {list}=catalog
  const engines=list?.models.filter(m=>m.state==='installed'&&m.verified&&m.license.accepted&&m.supported&&m.requires.every(d=>d.installed)
    && m.compatibility?.level!=='incompatible'
    && ['flux2-klein-4b','flux2-klein-4b-mlx','flux2-klein-base-4b-mlx','seedvr2-3b'].includes(m.compatibility?.architecture||m.id))??[]
  // A Mac cuts out by itself
  const cutter=isMacUI(status)?undefined:list?.models.find(m=>m.id==='birefnet-lite'), cannotCut=!!cutter&&cutter.state!=='installed'
  const [model,choose]=useState('')
  const [prompt,describe]=useDraft('layer')
  const [seed,random]=useState(42)
  const [object,pick]=useState(0)
  const [render,track]=useState<AbortController>()
  const engine=engines.find(m=>m.id===model)??engines[0]
  const restore=(engine?.compatibility?.architecture||engine?.id)==='seedvr2-3b'
  const [diameter, setDiameter] = useState(30)
  // The frame belongs to a picture of this size: after a crop it begins anew, and one step back it is there again
  const area = `${project.width} × ${project.height}`
  const [cut, setCut] = useState<{ trim: Trim; shape: Shape; area: string }>()
  const { trim, shape } = cut?.area === area ? cut : { trim: UNCUT, shape: 'free' as const }
  const setTrim = (trim: Trim, as: Shape = shape) => setCut({ trim, shape: as, area })
  const cropped = trimCanvas(project, ...trim)
  const [upright, setUpright] = useState<boolean>()
  const tall = upright ?? project.height > project.width
  const cropping = tool === 'cropping' && layers.length > 0
  const paint = useRef<{ctx: CanvasRenderingContext2D; x: number; y: number; frame: number} | null>(null)
  const drag = useRef<{start: Project; x: number; y: number} | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const mark = useRef(draft ?? crypto.randomUUID())
  const selected = layers[index]
  /** A picture that was added although it is larger than the area. The offer goes when it fits or something else is selected. */
  const [large, setLarge] = useState<ImageBitmap>()
  const shown = { width: Math.round((selected?.image.width ?? 0) * (selected?.scale ?? 1)), height: Math.round((selected?.image.height ?? 0) * (selected?.scale ?? 1)) }
  const beyond = !!selected && selected.image === large && !selected.locked && (shown.width > project.width || shown.height > project.height)
  const wider = { width: Math.max(project.width, shown.width), height: Math.max(project.height, shown.height) }
  const g = selected?.grade ?? neutral
  useEffect(() => {
    if (canvas.current) draw(canvas.current, project)
  }, [project])
  const [earlier, setEarlier] = useState<Earlier[]>([])
  const look = async () => { if (place) setEarlier(await earlierLayers().catch(() => undefined) ?? []) }
  const lookFirst = useEffectEvent(look)
  useEffect(() => void lookFirst(), [])
  /** Are there layers from before a quit? They are opened with the editor. */
  const [waits, setWaits] = useState(false)
  const stored = useRef<Promise<boolean>>(undefined)
  /** This page has written them: only then it may remove them. */
  const written = useRef(drafts.has(draft ?? ''))
  /** The version that is safe on the disk, and why the newest one is not. */
  const [safe, setSafe] = useState<Project>()
  const [unsafe, setUnsafe] = useState('')
  useEffect(() => {
    if (!draft || drafts.has(draft)) return
    let live = true
    const found = hasLayers(draft)
    stored.current = found
    found.then(yes => { if (live) setWaits(yes) }, () => {})
    return () => { live = false }
  }, [draft])
  const keep = useEffectEvent((held: boolean) => {
    if (!draft || project === safe || !held && !written.current) return
    written.current = held
    keepLayers(draft, held ? { project, clean: !dirty } : null, (error, aside) => {
      setUnsafe(error ? errorText(error) : '')
      if (!error) setSafe(project)
      if (!aside) return
      toast(t('creative.layers.otherWindow'))
      void look()
    })
  })
  useEffect(() => {
    // Exporting a PNG saves the picture, not the layers: those stay as well
    const held = layers.length > 0 && !(first && sameContent(project, first))
    if (draft && held) drafts.set(draft, { project, saved, first })
    else if (draft) drafts.delete(draft)
    keep(held)
  }, [draft, project, saved, first, layers])
  useEffect(() => markUnsaved(layerMark(mark.current), dirty && project !== safe), [dirty, project, safe])
  useEffect(() => {
    const id = layerMark(mark.current)
    // Without a name the layers end here; with one they wait in `drafts`
    return () => { if (!draft) markUnsaved(id, false) }
  }, [draft])
  const tell = useEffectEvent((value: boolean) => onDirty?.(value))
  useEffect(() => tell(dirty), [dirty])
  // Nobody could stop an edit whose editor is gone, and it would block other image work
  useEffect(() => () => render?.abort(), [render])

  // While something runs, the tools are disabled and the focus falls out of the editor
  useEffect(() => {
    if (!opened || busy) return
    const at = dialog.current?.ownerDocument.activeElement
    if (!at || !dialog.current?.contains(at)) canvas.current?.focus({ preventScroll: true })
  }, [opened, busy])
  useEffect(() => {
    if (!opened) return
    // The tool around it can be in a window of its own
    const page = dialog.current!.ownerDocument
    page.addEventListener('keydown', keepPage)
    return () => page.removeEventListener('keydown', keepPage)
  }, [opened])

  const graph = useRef<HTMLCanvasElement>(null)
  const [grading,showGrading] = useState(false)
  useEffect(()=>{
    if(!grading || !selected || !graph.current || !canvas.current)return
    const plot=graph.current.getContext('2d')!
    plot.clearRect(0,0,256,96)
    plot.drawImage(canvas.current,0,0,256,96)
    const data=plot.getImageData(0,0,256,96).data
    const counts=new Uint32Array(256)
    for(let i=0;i<data.length;i+=4) if(data[i+3])counts[Math.round(data[i]*.299+data[i+1]*.587+data[i+2]*.114)]++
    plot.clearRect(0,0,256,96)
    plot.fillStyle='#888888'
    const max=Math.log1p(Math.max(1,...counts))
    counts.forEach((v,i)=>plot.fillRect(i,96,1,-Math.log1p(v)*96/max))
    plot.beginPath()
    toneTable(g).forEach((v,i)=>plot.lineTo(i,95-v*94/255))
    plot.strokeStyle=getComputedStyle(graph.current).color
    plot.lineWidth=2;plot.stroke()
  },[grading,selected,g,project])


  function stroke(event: React.PointerEvent<HTMLCanvasElement>, start: boolean) {
    const view = event.currentTarget, rect = view.getBoundingClientRect()
    const {x,y} = pixelAt(selected, border, (event.clientX - rect.left)*view.width/rect.width,
      (event.clientY - rect.top)*view.height/rect.height)
    if (start) {
      const buffer = document.createElement('canvas')
      buffer.width = selected.image.width
      buffer.height = selected.image.height
      const ctx = buffer.getContext('2d',{colorSpace:project.colorSpace??'srgb'})!
      ctx.drawImage(selected.image, 0, 0)
      ctx.globalCompositeOperation = tool === 'eraser' ? 'destination-out' : 'source-over'
      if(tool==='clone'){
        const pattern=ctx.createPattern(selected.image,'no-repeat')!
        pattern.setTransform(new DOMMatrix().translate(-sample.x,-sample.y))
        ctx.strokeStyle=pattern
      }else ctx.strokeStyle = color
      ctx.lineWidth = diameter / selected.scale
      ctx.lineCap = 'round'
      paint.current = {ctx, x: x-0.01, y, frame: 0}
    }
    const p = paint.current!
    p.ctx.beginPath()
    p.ctx.moveTo(p.x,p.y)
    p.ctx.lineTo(x,y)
    p.ctx.stroke()
    p.x = x
    p.y = y
    if (!p.frame) p.frame = requestAnimationFrame(() => { p.frame = 0; draw(view, project, p.ctx.canvas) })
  }

  async function finishStroke(cancelled = false) {
    const p = paint.current
    if (!p) return
    paint.current = null
    cancelAnimationFrame(p.frame)
    if (cancelled) { draw(canvas.current!, project); return }
    setBusy(true)
    try { adjust({image: await createImageBitmap(p.ctx.canvas)}) }
    catch { draw(canvas.current!, project); setError(t('creative.layers.failed')) }
    finally { setBusy(false) }
  }

  /** `gesture`: changes with the same name, such as one slider drag, are one step for Undo. */
  function change(patch: Partial<Project>, gesture?: string) {
    record(now => ({ ...now, ...patch }), gesture)
  }
  function adjust(patch: Partial<Layer>, gesture?: string) {
    record(now => now.layers[now.index]?.locked && patch.locked !== false ? now :
      { ...now, layers: now.layers.map((layer, i) => i === now.index ? { ...layer, ...patch } : layer) }, gesture && index + gesture)
  }
  const tune = (patch: Partial<typeof neutral>, gesture: string) => adjust({ grade: { ...g, ...patch } }, gesture)
  function move(to: number) {
    const reordered = layers.slice()
    reordered.splice(index, 1)
    reordered.splice(to, 0, selected)
    change({ layers: reordered, index: to })
  }
  /** Why a layer with this many pixels does not fit any more. */
  function full(pixels: number) {
    if (layers.length >= LAYERS) return t('creative.layers.count', { count: LAYERS })
    if (pixelsOf(layers) + pixels > TOTAL_PIXELS) return t('creative.layers.total', { limit: megapixels(TOTAL_PIXELS) })
  }
  function append(layer: Layer) {
    const { width, height } = layer.image
    const problem = full(width * height)
    if (problem) return setError(problem)
    change({ layers: [...layers, layer], index: layers.length, ...(!layers.length && { width, height, border: 0 }) })
  }
  /** Layers of 18 megapixels at most; a larger photo is reduced and the person is told. */
  async function decode(file: Blob, name: string) {
    let image: ImageBitmap
    if (await statedPixels(file) > PICTURE_PIXELS) throw Error(t('creative.layers.tooLarge', { name, limit: megapixels(PICTURE_PIXELS) }))
    try { image = await createImageBitmap(file) }
    catch { throw Error(t('creative.readFailed')) }
    const { width, height } = fitLayer(image.width, image.height)
    if (width === image.width && height === image.height) return image
    const c = document.createElement('canvas')
    c.width = width
    c.height = height
    const ctx = c.getContext('2d', { colorSpace: project.colorSpace ?? 'srgb' })!
    ctx.imageSmoothingQuality = 'high'
    ctx.drawImage(image, 0, 0, width, height)
    setNotice(t('creative.layers.reduced', { name, from: `${image.width} × ${image.height}`, to: `${width} × ${height}`, limit: megapixels(LAYER_PIXELS) }))
    image.close()
    return createImageBitmap(c)
  }
  /** Layers from before a quit that could not be read come first: nothing may take their place. */
  async function ready() {
    if (stored.current) await start()
    return !stored.current
  }
  async function addText() {
    if (!await ready()) return
    setBusy(true)
    try {
      const c = document.createElement('canvas'), ctx = c.getContext('2d')!
      ctx.font = font + 'px sans-serif'
      c.width = Math.min(6144, Math.ceil(ctx.measureText(title).width) + 12)
      c.height = font * 2
      ctx.font = font + 'px sans-serif'
      ctx.fillStyle = color
      ctx.fillText(title, 6, font * 1.3, c.width - 12)
      append(makeLayer(await createImageBitmap(c), title))
    } catch { setError(t('creative.layers.failed')) }
    finally { setBusy(false) }
  }
  async function open(file: File) {
    if (!await ready() || dirty && !confirm(t('models.workspace.replaceProject'))) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      if (file.size > 400 * 1024**2) throw Error()
      const restored = await deserialize(await file.text())
      change(restored)
      setSaved(restored)
    } catch { setError(t('creative.layers.project')) }
    finally { setBusy(false) }
  }

  async function add(file: File) {
    if (!await ready()) return
    const problem = full(0)
    if (problem) return setError(problem)
    setError('')
    setNotice('')
    setBusy(true)
    try {
      const image = await decode(file, file.name)
      append(makeLayer(image, file.name))
      setLarge(image)
    } catch (e) { setError(errorText(e)) }
    finally { setBusy(false) }
  }
  /** In the workspace: the layers there now make room and stay among the earlier pictures. False: there were none. */
  async function makeRoom(next?: string) {
    if (!layers.length && !stored.current && !next) return false
    const kept = await putAside(draft!, layers.length && project !== safe ? { project, clean: !dirty } : undefined, next)
    void look()
    return kept
  }
  /** A new picture of its own, not one more layer on the one before. */
  async function startNew(file: File) {
    setError('')
    setNotice('')
    setBusy(true)
    try {
      const image = await decode(file, file.name)
      const before = await makeRoom()
      stored.current = undefined
      setWaits(false)
      setSaved(emptyProject)
      setSafe(undefined)
      replace(() => ({ ...emptyProject, layers: [makeLayer(image, file.name)], width: image.width, height: image.height }), true)
      if (before) toast(t('creative.layers.aside'))
    } catch (e) { setError(errorText(e)) }
    finally { setBusy(false) }
  }
  async function goOnWith({ id }: Earlier) {
    setNotice('')
    setBusy(true)
    try { await makeRoom(id) }
    catch (e) { setBusy(false); return toast(errorText(e), 'error') }
    // From here on it is as after a quit: they lie on the disk and only have to be read
    written.current = false
    stored.current = Promise.resolve(true)
    setWaits(true)
    replace(() => emptyProject, true)
    openWindow()
    await start()
  }
  function applyShape(shape: Shape, tall: boolean) {
    setUpright(tall)
    setTrim(shape === 'free' ? trim : toTrim(shapeBox(toBox(trim, project), tall ? 1 / SHAPES[shape] : SHAPES[shape], project), project), shape)
  }
  function crop() {
    if (!cropped) return
    change(cropped)
    setTool('panLayer')
    canvas.current?.focus({ preventScroll: true })
  }
  /** Opens the editor with the layers from before a quit, else with its picture. */
  async function start() {
    if (draft && stored.current) {
      setBusy(true)
      setError('')
      try {
        if (await stored.current) {
          const { project: before, clean } = await loadLayers(draft)
          written.current = true
          setWaits(false)
          setSafe(before)
          setSaved(clean ? before : emptyProject)
          replace(() => before, true)
          stored.current = undefined
          return
        }
        stored.current = undefined
      } catch (e) {
        // Nothing may take their place while they are only out of reach
        if (!(e instanceof ApiError && e.status === 404)) return setError(errorText(e) || t('creative.layers.failed'))
        setWaits(false)
        stored.current = undefined
      } finally { setBusy(false) }
    }
    await begin()
  }
  function openWindow() {
    visible(true)
    dialog.current?.showModal()
  }
  function show() {
    openWindow()
    if (!layers.length) void start()
  }
  /** A picture chosen before the window was open: it joins the layers from before a quit once those are there. */
  const [coming, bring] = useState<File>()
  const arrive = useEffectEvent((file: File) => { bring(undefined); void add(file) })
  useEffect(() => { if (coming && !busy) arrive(coming) }, [coming, busy])
  /** The picture the editor was opened for: the beginning, not a step that Undo takes away. */
  async function begin() {
    if (first) { replace(() => first, true); setSaved(first); return }
    if (!url && !blob) return
    setError('')
    setBusy(true)
    try {
      const image = await decode(blob ?? await (await request(url!)).blob(), 'Studio.png')
      const start = { ...emptyProject, layers: [makeLayer(image, 'Studio')], width: image.width, height: image.height }
      replace(() => start, true)
      setFirst(start)
      setSaved(start)
    } catch (e) { setError(errorText(e)) }
    finally { setBusy(false) }
  }

  async function retouch(action:'keep'|'erase'|'fill'|'generate'){
    if(!selected||busy||selected.locked)return
    // Checked now: an edit can take minutes, and its result would not fit
    const problem=action==='fill'||action==='generate'?full(selected.image.width*selected.image.height):undefined
    if(problem)return setError(problem)
    const controller=new AbortController()
    track(controller);setBusy(true);setError('');setNotice(t('creative.layers.working'))
    let mask:ImageBitmap|undefined
    try{
      const {signal}=controller
      if(action!=='generate')mask=await subject(selected.image,object,signal)
      signal.throwIfAborted()
      if(action==='keep'||action==='erase'){
        const ctx=buffer(selected.image,project.colorSpace), {width,height}=selected.image
        ctx.globalCompositeOperation=action==='keep'?'destination-in':'destination-out'
        ctx.drawImage(action==='keep'?mask!:widen(mask!,width,height),0,0,width,height)
        adjust({image:await createImageBitmap(ctx.canvas)})
      }else if(engine){
        const image=await redraw(selected.image,engine.id,restore?'restore':action==='fill'?
          'Remove the selected foreground subject and reconstruct the empty background. '+prompt:prompt,seed,signal,restore,g,mask&&widen(mask,selected.image.width,selected.image.height),project.colorSpace??'srgb')
        signal.throwIfAborted()
        const layer={...selected,image,name:engine.name,grade:{...g,shape:'none' as const}}
        change({layers:[...layers.slice(0,index),{...selected,visible:false},layer,...layers.slice(index+1)],index:index+1})
      }
    }catch(e){if(!controller.signal.aborted)setError(errorText(e))}
    finally{mask?.close();setBusy(false);setNotice('');track(undefined)}
  }

  function download() {
    canvas.current?.toBlob(blob => {
      if (!blob) return setError(t('creative.layers.failed'))
      setSaved(project)
      const link = document.createElement('a')
      link.href = URL.createObjectURL(blob)
      link.download = 'Cloudfree.png'
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href), 30000)
    })
  }

  /** The finished picture for the tool that opened the editor. A photo is often too large as PNG. */
  async function apply() {
    const view = canvas.current!
    const png = await new Promise<Blob | null>(ok => view.toBlob(ok))
    let result = png
    if (png && png.size > applyLimit) {
      const flat = document.createElement('canvas')
      flat.width = view.width
      flat.height = view.height
      const ctx = flat.getContext('2d')!
      ctx.fillStyle = '#fff'
      ctx.fillRect(0, 0, flat.width, flat.height)
      ctx.drawImage(view, 0, 0)
      result = await new Promise<Blob | null>(ok => flat.toBlob(ok, 'image/jpeg', .95))
    }
    if (!result) return setError(t('creative.layers.failed'))
    if (result.size > applyLimit) return setError(t('creative.layers.applyLimit',
      { size: formatNumber(result.size / 1e6, { maximumFractionDigits: 1 }), limit: formatNumber(applyLimit / 1e6) }))
    setSaved(project)
    dialog.current?.close()
    onApply?.(new File([result], result === png ? 'Studio.png' : 'Studio.jpg', { type: result.type }))
  }
  function nudge(event: React.KeyboardEvent) {
    if (!selected || selected.locked || busy || !event.key.startsWith('Arrow')) return
    event.preventDefault()
    const d = event.shiftKey ? 10 : 1
    adjust({ x: clamp(selected.x + (event.key === 'ArrowRight' ? d : event.key === 'ArrowLeft' ? -d : 0)),
      y: clamp(selected.y + (event.key === 'ArrowDown' ? d : event.key === 'ArrowUp' ? -d : 0)) }, 'arrows')
  }

  const slider = (key: 'x' | 'y' | 'scale' | 'opacity' | 'angle' | 'brightness' | 'contrast' | 'saturation') => {
    if (!selected) return null
    const offset = key === 'x' || key === 'y'
    const max = offset ? 6144 : key === 'scale' ? 12 : key === 'opacity' ? 1 : key === 'angle' ? 180 : 200
    return <label key={key}>{key === 'x' || key === 'y' ? key.toUpperCase() : key === 'angle' ? t('models.workspace.rotate') : t(`models.workspace.${key}`)} · {max <= 12 ? formatNumber(selected[key], { style: 'percent' }) : selected[key]}
      <input type="range" min={offset || key === 'angle' ? -max : 0} max={max} step={max <= 12 ? 0.01 : 1}
        value={selected[key]} onChange={e => adjust({[key]: +e.target.value}, key)} />
    </label>
  }

  const going = place && (layers.length > 0 || waits)
  const opener = <button type="button" className={going ? 'btn btn--primary' : 'btn btn--secondary btn--sm'} disabled={disabled} onClick={show}>{icon}{t(!place ? 'creative.layers.title' : going ? 'creative.layers.goOn' : 'creative.layers.empty')}{render ? ' · ' + t('creative.layers.working') : (dirty || waits) && ' · ' + t(waits || project === safe ? 'creative.layers.started' : 'creative.unsaved')}</button>
  const begins = (label: string) => <FileField label={label} files={[]} accept={PICTURES} disabled={disabled || busy} onFiles={([file]) => { openWindow(); void startNew(file) }}/>
  return <>
    {!place ? opener : <>
      {going ? <>
        <div className="tool-row">{opener}
          <FileField label={t('creative.layers.addOne')} accept={PICTURES} disabled={disabled || busy || layers.length >= LAYERS}
            className="btn btn--secondary" onFiles={([file]) => { show(); bring(file) }}/>
        </div>
        <div className="layers-new">{begins(t('creative.layers.startNew'))}<p>{t('creative.layers.startNewWhy')}</p></div>
      </> : <>{begins(t('creative.layers.pick'))}{opener}</>}
      <EarlierLayers items={earlier} disabled={disabled || busy} onOpen={one => void goOnWith(one)}
        onRemove={one => void removeEarlier(one.id).catch(e => toast(errorText(e), 'error')).then(look)}/>
    </>}
    {/* React hands 'close' and 'cancel' on to the viewer or the workspace around it, also those of a
        cancelled file panel: without stopPropagation they close as well and drop everything */}
    <dialog className="workspace layer-editor" aria-label={t('creative.layers.title')} ref={dialog} {...events}
      onClose={event => { event.stopPropagation(); visible(false) }}
      onCancel={event => {
        event.stopPropagation()
        if (busy && event.target === event.currentTarget) event.preventDefault()
      }}
      onKeyDown={event => {
        event.stopPropagation()
        keepPage(event)
        if (busy || undoKeys(event, undo, redo)) return
        // A click on a button leaves the focus on the dialog in WebKit; the arrows still move the layer
        if (event.target === event.currentTarget) nudge(event)
      }}>
      <header><h2>{t('creative.layers.title')}</h2>
        <button className="btn btn--ghost" disabled={busy} onClick={() => dialog.current?.close()}
          aria-label={t('models.workspace.close')}><X size={18} /></button>
      </header>
      <div className="editor-status">
        <p role="status" className={render ? 'is-working' : undefined}>{notice || (!dirty ? '' : unsafe ? t('creative.layers.notKept', { reason: unsafe }) : t(draft ? 'creative.layers.kept' : 'creative.layers.keptHere'))}</p>
        {render && <button className="btn btn--secondary btn--sm" onClick={()=>render.abort()}>{t('models.workspace.cancel')}</button>}
        {error && <p role="alert">{error}</p>}
        {beyond && <div className="layer-row" role="group" aria-labelledby={mark.current + 'beyond'}>
          <p role="status" id={mark.current + 'beyond'}>{t('creative.layers.beyond', { name: selected.name, size: area })}</p>
          {Math.max(wider.width, wider.height) <= SIDE && wider.width * wider.height <= LAYER_PIXELS && <button className="btn btn--secondary btn--sm" disabled={busy} onClick={() => change(wider)}>{t('creative.layers.grow')}</button>}
          <button className="btn btn--secondary btn--sm" disabled={busy} onClick={() => {
            const { width, height } = selected.image, scale = Math.min(project.width / width, project.height / height)
            adjust({ scale, x: Math.round((project.width - width * scale) / 2), y: Math.round((project.height - height * scale) / 2) })
          }}>{t('creative.layers.fit')}</button>
        </div>}
      </div>
      <div className="workspace-grid">
        <section>
          <div className="layer-row">
            <button className="btn btn--secondary" disabled={busy || !past.length} onClick={undo}>{t('models.workspace.back')}</button>
            <button className="btn btn--secondary" disabled={busy || !future.length} onClick={redo}>{t('models.workspace.forward')}</button>
            <label>{t('models.workspace.zoom')} {zoom}% <input type="range" min={25} max={300} value={zoom} onChange={e => setZoom(+e.target.value)} /></label>
          </div>
          <div className="library-tools">
            {(['panLayer','brush','eraser','clone','cropping'] as const).map(mode => <button key={mode} disabled={busy || mode === 'cropping' && !selected}
              aria-pressed={tool === mode} className="btn btn--secondary btn--sm" onClick={() => setTool(mode)}>
              {t(mode === 'cropping' ? 'models.workspace.crop' : `models.workspace.${mode}`)}</button>)}
            {tool==='clone' && (['x','y'] as const).map(k=><label key={k}>
              {t(k==='x'?'models.workspace.sampleX':'models.workspace.sampleY')}
              <NumberField min={-SIDE} max={SIDE} value={sample[k]} onValue={v=>offset({...sample,[k]:v})}/>
            </label>)}
            {tool === 'brush' && <input type="color" aria-label={t('models.workspace.ink')} value={color} onChange={e => setColor(e.target.value)}/>}
            {!cropping && tool !== 'panLayer' && <label>{diameter} px <input aria-label={t('models.workspace.diameter')} type="range"
              min={1} max={250} value={diameter} onChange={e => setDiameter(+e.target.value)}/></label>}
          </div>
          {cropping && <div className="library-tools" role="group" aria-label={t('creative.crop.shape')}>
            {(['free', 'square', '4:3', '16:9', 'photo'] as const).map(one => <button key={one} disabled={busy} aria-pressed={shape === one} className="btn btn--secondary btn--sm"
              onClick={() => applyShape(one, tall)}>
              {one === '4:3' || one === '16:9' ? tall ? one.split(':').reverse().join(':') : one : t(`creative.crop.${one}`)}</button>)}
            {shape !== 'free' && shape !== 'square' && <button disabled={busy} aria-pressed={tall} className="btn btn--ghost btn--sm" onClick={() => applyShape(shape, !tall)}>{t('creative.crop.upright')}</button>}
          </div>}
          <div className={cx('layer-stage', cropping && 'layer-stage--crop')} onDragOver={e=>e.preventDefault()} onDrop={e=>{
            e.preventDefault();const file=e.dataTransfer.files[0]
            if(!busy && file && /^image\/(jpeg|png|webp)$/.test(file.type))void add(file)
          }}>
            {/* 100 %: the whole picture is in view, whatever its shape */}
            <div className="layer-sheet" style={{ '--shape': (project.width + 2 * border) / (project.height + 2 * border), '--zoom': zoom / 100 } as React.CSSProperties}>
            <canvas key={project.colorSpace??'srgb'} ref={canvas} tabIndex={0} style={{cursor: tool === 'panLayer' ? 'move' : 'crosshair'}} aria-label={t('models.workspace.preview')}
              onKeyDown={nudge}
              onPointerDown={e => {
                if (!selected || !selected.scale || selected.locked || busy || !e.isPrimary) return
                e.currentTarget.setPointerCapture(e.pointerId)
                if (tool !== 'panLayer') {
                  if (selected.visible) stroke(e, true)
                  return
                }
                drag.current = { start: project, x: e.clientX, y: e.clientY }
              }}
              onPointerMove={e => {
                if (paint.current && e.isPrimary) return stroke(e, false)
                const d = drag.current
                if (!d || !e.isPrimary) return
                const c = e.currentTarget, origin = d.start.layers[d.start.index]
                adjust({ x: clamp(origin.x + (e.clientX - d.x) * c.width / c.clientWidth),
                  y: clamp(origin.y + (e.clientY - d.y) * c.height / c.clientHeight) }, 'drag')
              }}
              onPointerCancel={() => void finishStroke(true)}
              onLostPointerCapture={event => {
                if (!event.isPrimary) return
                void finishStroke()
                drag.current = null
                settle()
              }}/>
            {cropping && <CropFrame box={toBox(trim, project)} size={project} border={border} disabled={busy}
              ratio={shape === 'free' ? undefined : tall ? 1 / SHAPES[shape] : SHAPES[shape]} onBox={box => setTrim(toTrim(box, project))}/>}
            </div>
          </div>
          {tool === 'panLayer' && <p>{t('models.workspace.drag')}</p>}
          {cropping && <div className="layer-crop">
            <div className="layer-row">
              <button className="btn btn--primary" disabled={!cropped || !trim.some(Boolean) || busy} onClick={crop}>{t('creative.crop.apply')}</button>
              <button className="btn btn--ghost" disabled={busy} onClick={() => { setCut(undefined); setTool('panLayer') }}>{t('common.action.cancel')}</button>
              <p role="status">{!cropped ? t('creative.crop.tooMuch') : trim.some(Boolean) ? t('creative.crop.size', { from: area, to: `${cropped.width} × ${cropped.height}` }) : area}</p>
            </div>
            <p>{t('creative.crop.hint')}</p>
            <div className="layer-row">
              {(['leftEdge','topEdge','rightEdge','bottomEdge'] as const).map((edge,i) =>
                <label key={edge}>{t(`models.workspace.${edge}`)} <NumberField min={0} max={SIDE}
                  value={trim[i]} onValue={v => setTrim(trim.map((edge, j) => i === j ? v : edge) as Trim, 'free')}/></label>)}
            </div>
          </div>}
          {/* Not while cropping: the frame is no part of the picture yet, and it would be saved whole */}
          {!cropping && <div className="layer-row layer-save">
            <button className="btn btn--primary" disabled={busy || !selected} onClick={download}>{t('models.workspace.saveImage')}</button>
            <ToGallery source={source} disabled={busy || !selected} onSaved={() => setSaved(project)}
              picture={() => new Promise<Blob | null>(ok => canvas.current!.toBlob(ok))}/>
            {onApply && <button className="btn btn--secondary" disabled={busy || !selected} onClick={() => void apply()}>{t('models.workspace.editAgain')}</button>}
          </div>}
          <details>
            <summary>{t('creative.layers.later')}</summary>
            <p>{t('creative.layers.laterWhy')}</p>
            <div className="layer-row">
              <button className="btn btn--secondary btn--sm" disabled={busy || !selected} onClick={() => {
                try { downloadText('Studio.cloudfree', serialize(project), 'application/json'); setSaved(project) }
                catch { setError(t('creative.layers.failed')) }
              }}>{t('models.workspace.saveProject')}</button>
              <FileField className="btn btn--secondary btn--sm" label={t('models.workspace.loadProject')} disabled={busy} accept=".cloudfree"
                onFiles={([file]) => void open(file)}/>
            </div>
          </details>
          {(url || blob) && dirty && <button className="btn btn--ghost btn--sm" disabled={busy} onClick={() => {
            if (confirm(t('creative.layers.restartAsk'))) void begin()
          }}>{t('creative.layers.restart')}</button>}
        </section>
        <fieldset className="layer-tools" disabled={busy}>
          <div className="layer-row">
            <FileField className="btn btn--secondary" label={t('models.workspace.layer')} accept={PICTURES}
              disabled={layers.length >= LAYERS} onFiles={([file]) => void add(file)}/>
            {place && selected && <FileField className="btn btn--ghost" label={t('creative.layers.startNew')} title={t('creative.layers.startNewWhy')} accept={PICTURES} onFiles={([file]) => void startNew(file)}/>}
          </div>
          <details>
            <summary>{t('models.workspace.textLayer')}</summary>
            <input maxLength={200} aria-label={t('models.workspace.textLayer')} value={title} onChange={e => setTitle(e.target.value)}/>
            <label>{t('models.workspace.fontSize')} {font}<input type="range" min={10} max={256} value={font} onChange={e => setFont(+e.target.value)}/></label>
            <div className="layer-row">
              <input aria-label={t('models.workspace.textColor')} type="color" value={color} onChange={e => setColor(e.target.value)}/>
              <button className="btn btn--secondary" disabled={!title.trim() || layers.length >= LAYERS} onClick={() => void addText()}>{t('models.workspace.addText')}</button>
            </div>
            <p>{t('creative.layers.textFixed')}</p>
          </details>
          {selected && <>
            <label>{t('creative.layers.chosen')}
              <select value={index} onChange={e => { const to = Number(e.target.value); replace(now => ({...now, index: to})) }}>
                {layers.map((layer, i) => <option key={i} value={i}>{i + 1} · {layer.name}</option>)}
              </select>
            </label>
            <div className="layer-row">
              <label><input type="checkbox" checked={selected.locked} onChange={() => adjust({locked: !selected.locked})}/> {t('models.workspace.lock')}</label>
              <label><input type="checkbox" checked={selected.visible} disabled={selected.locked} onChange={() => adjust({visible: !selected.visible})}/> {t('models.workspace.visible')}</label>
            </div>
            <fieldset disabled={selected.locked} className="layer-tools">
              {(['scale','opacity','angle'] as const).map(slider)}
              <details>
                <summary>{t('creative.layers.light')}</summary>
                {(['brightness','contrast','saturation'] as const).map(slider)}
                <label>{t('models.workspace.blend')} <select value={selected.blend} onChange={e => adjust({blend: e.target.value as Layer['blend']})}>
                  {(['normal','multiply','screen','overlay'] as const).map(mode => <option key={mode} value={mode}>{t(`models.workspace.${mode}`)}</option>)}
                </select></label>
              </details>
              <details>
                <summary>{t('creative.layers.order')}</summary>
                <label>{t('models.workspace.rename')} <input maxLength={255} value={selected.name} onChange={e => adjust({name: e.target.value}, 'name')}/></label>
                <div className="layer-row">
                  <button className="btn btn--secondary btn--sm" disabled={index === 0} onClick={() => move(index-1)}>{t('models.workspace.lower')}</button>
                  <button className="btn btn--secondary btn--sm" disabled={index === layers.length-1} onClick={() => move(index+1)}>{t('models.workspace.higher')}</button>
                  <button className="btn btn--secondary btn--sm" disabled={layers.length >= LAYERS} onClick={() => append({...selected})}>{t('models.workspace.duplicate')}</button>
                  <button className="btn btn--secondary btn--sm" onClick={() => adjust({flip: !selected.flip})}>{t('models.workspace.mirror')}</button>
                </div>
                {(['x','y'] as const).map(slider)}
              </details>
              <details>
                <summary>{t('creative.layers.subject')}</summary>
                <label>{t('models.workspace.object')}
                  <select value={object} onChange={e=>pick(+e.target.value)}>
                    <option value={0}>{t('models.workspace.allObjects')}</option>
                    {[1,2,3,4,5,6,7,8].map(n=><option key={n}>{n}</option>)}
                  </select>
                </label>
                {!isMacUI(status) && <p>{t('models.workspace.partsHint')}</p>}
                {cannotCut ? <GetModel ids={[cutter.id]} catalog={catalog} purpose="image">{t('creative.layers.cutNeeds')}</GetModel>
                  : cutter?.fit?.fit==='tight' && <p>{t('creative.layers.cutTight', { need: formatMemory(cutter.fit.needed_bytes) })}</p>}
                <button className="btn btn--secondary btn--sm" disabled={cannotCut} onClick={()=>void retouch('keep')}>{t(object?'models.workspace.isolate':'models.workspace.cut')}</button>
                <button className="btn btn--secondary btn--sm" disabled={cannotCut} onClick={()=>void retouch('erase')}>{t('models.workspace.removeSubject')}</button>
              </details>
              <details onToggle={e=>showGrading(e.currentTarget.open)}>
                <summary>{t('models.workspace.curves')}</summary>
                <canvas width={256} height={96} ref={graph} aria-label={t('models.workspace.histogram')}/>
                {(['shadows','midtones','highlights','warmth'] as const).map(key=>
                  <label key={key}>{t(`models.workspace.${key}`)} · {g[key]}
                    <input type="range" min={key==='warmth'?-80:0} max={key==='warmth'?80:255}
                      value={g[key]} onChange={e=>tune({[key]:+e.target.value},key)}/></label>)}
                <select value={g.shape} aria-label={t('models.workspace.maskShape')}
                  onChange={e=>adjust({grade:{...g,shape:e.target.value as typeof g.shape}})}>
                  <option value="none">{t('models.workspace.noMask')}</option>
                  <option value="rectangle">{t('models.workspace.rectangle')}</option>
                  <option value="ellipse">{t('models.workspace.ellipse')}</option>
                </select>
                {g.shape!=='none' && <>
                  {(['centerX','centerY','radiusX','radiusY','feather'] as const).map(k=>
                    <label key={k}>{t(`models.workspace.${k}`)} · {g[k]}%
                      <input type="range" min={k.startsWith('radius')?1:0} value={g[k]}
                        onChange={e=>tune({[k]:+e.target.value},k)}/></label>)}
                  <label><input type="checkbox" checked={g.inverse} onChange={()=>adjust({grade:{...g,inverse:!g.inverse}})}/>{t('models.workspace.invert')}</label>
                </>}
                <button className="btn btn--secondary" onClick={()=>adjust({grade:undefined})}>{t('models.workspace.normal')}</button>
              </details>
              {(isMacUI(status) || engine) &&
                <details>
                  <summary>{t('models.workspace.paintLayer')}</summary>
                  <p>{t('models.workspace.paintHint')} {t('creative.layers.transparent')}</p>
                  {!engine?<p>{t('models.workspace.guidedInstall')} <ModelsButton/></p>:<>
                    <select aria-label={t('models.workspace.guidedModel')} value={engine.id} onChange={e=>choose(e.target.value)}>
                      {engines.map(m=><option key={m.id} value={m.id}>{m.name} · {m.variant}</option>)}
                    </select>
                    {!restore && <textarea maxLength={2800} placeholder={t('models.workspace.describeLayer')} aria-label={t('models.workspace.describeLayer')} value={prompt} onChange={e=>describe(e.target.value)}/>}
                    <label>{t('creative.words.seed')} <NumberField min={0} max={4294967295} value={seed} onValue={random}/></label>
                    <p>{engine.license.name}</p>
                    {Math.max(selected.image.width,selected.image.height)>workingEdge(restore) && <p>{t('creative.layers.resolution',
                      {edge:workingEdge(restore),size:`${selected.image.width} × ${selected.image.height}`})}</p>}
                    <button className="btn btn--secondary" disabled={layers.length>=LAYERS||(!restore&&!prompt.trim())} onClick={()=>void retouch('generate')}>{t('models.workspace.runPaint')}</button>
                    {!restore && <button className="btn btn--secondary" disabled={layers.length>=LAYERS} onClick={()=>void retouch('fill')}>{t('models.workspace.removeFill')}</button>}
                  </>}
                </details>}
              <button className="btn btn--ghost btn--sm" onClick={() => change({layers: layers.filter((_,i) => i !== index), index: Math.max(0,index-1)})}>{t('models.workspace.layerDelete')}</button>
            </fieldset>
          </>}
          <details>
            <summary>{t('creative.layers.whole')}</summary>
            <label>{t('models.workspace.spaceRGB')}
              <select value={project.colorSpace??'srgb'} onChange={e=>change({colorSpace:e.target.value as PredefinedColorSpace})}>
                <option value="srgb">sRGB</option><option value="display-p3">Display P3</option>
              </select>
            </label>
            {selected && <label>{t('models.workspace.border')} · {border}px
                <input type="range" min={0} max={512} value={border} onChange={e => change({border: +e.target.value}, 'border')} />
              </label>}
          </details>
        </fieldset>
      </div>
    </dialog>
  </>
}
