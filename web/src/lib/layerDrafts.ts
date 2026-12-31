import { ApiError, request } from '../api/client'
import { flat, restore, type Project } from './layerProject'
import { markUnsaved } from './unsaved'

/**
 * Keeps unfinished layers with the Studio data (layers.py), so that a quit or a crash does not cost them.
 * A picture is sent once; after that a change costs only the small project. If another window has saved
 * something else under the name meanwhile, the server puts that aside, among the earlier pictures.
 */
const LAYERS = '/api/workspace/layers', EARLIER = '/api/workspace/earlier-layers'
const DELAY = 800

type Work = { project: Project; /** The person saved this version as a file or a picture. */ clean: boolean }
/** `aside`: another window had saved something else there; it is among the earlier pictures now. */
type Done = (error?: unknown, aside?: boolean) => void
type Task = { next?: { work: Work | null; done: Done }; timer?: ReturnType<typeof setTimeout>; /** While something is sent. */ running?: Promise<void> }
const tasks = new Map<string, Task>()
/** Names of the pictures; the bytes depend on the colour space of the project. */
const ids = new WeakMap<ImageBitmap, Partial<Record<PredefinedColorSpace, string>>>()
/** Which pictures the server has, per project. */
const sent = new Map<string, Set<string>>()
/** The version of a project this page read or wrote last. None: there was none. */
const bases = new Map<string, string>()
const base = (name: string) => '?base=' + encodeURIComponent(bases.get(name) ?? '')
const knows = (name: string, { headers }: Response) => { bases.set(name, headers.get('ETag') ?? '') }

const url = (name: string, picture = '') => `${LAYERS}/${encodeURIComponent(name)}${picture && '/' + picture}`
export const layerMark = (name: string) => 'layers:' + name

function idOf(image: ImageBitmap, space: PredefinedColorSpace = 'srgb') {
  const known = ids.get(image) ?? {}
  ids.set(image, known)
  return (known[space] ??= crypto.randomUUID().replaceAll('-', ''))
}

async function send(name: string, { project, clean }: Work) {
  const there = sent.get(name) ?? new Set<string>()
  sent.set(name, there)
  const layers = []
  for (const { image, ...layer } of project.layers) {
    const png = idOf(image, project.colorSpace)
    if (!there.has(png)) {
      const blob = await new Promise<Blob | null>((ok) => flat(image, project.colorSpace).toBlob(ok, 'image/png'))
      if (!blob) throw Error()
      await request(url(name, png), { method: 'PUT', body: blob, headers: { 'Content-Type': 'image/png' } })
      there.add(png)
    }
    layers.push({ ...layer, png })
  }
  try {
    const saved = await request(url(name) + base(name), { method: 'PUT', body: JSON.stringify({ ...project, layers, version: 1, clean }) })
    sent.set(name, new Set(layers.map((l) => l.png)))
    knows(name, saved)
    return (await saved.json()).aside === true
  } catch (error) {
    sent.delete(name) // another window may have removed pictures: send them all again next time
    throw error
  }
}

async function run(name: string, task: Task) {
  for (let again = true; task.next; ) {
    const { next } = task, { work, done } = next
    task.next = undefined
    let aside = false
    try {
      if (work) aside = await send(name, work)
      else {
        sent.delete(name)
        await request(url(name) + base(name), { method: 'DELETE' })
        bases.delete(name)
      }
      if (!task.next) markUnsaved(layerMark(name), false)
      done(undefined, aside)
    } catch (error) {
      if (again && error instanceof ApiError && error.status === 409) {
        again = false
        task.next ??= next
      } else done(error)
    }
  }
}

/** null: there is nothing to keep any more. Goes on when the editor is closed meanwhile. */
export function keepLayers(name: string, work: Work | null, done: Done, delay = DELAY) {
  const task: Task = tasks.get(name) ?? {}
  tasks.set(name, task)
  task.next = { work, done }
  clearTimeout(task.timer)
  task.timer = setTimeout(() => { task.running ??= run(name, task).finally(() => { task.running = undefined }) }, delay)
}

/** Another picture of the workspace, put aside when this one was begun. */
export type Earlier = { id: string; at: string; name: string; layers: number; width: number; height: number }
export const earlierPreview = (id: string) => `${EARLIER}/${id}`
export const earlierLayers = async () => (await (await request(EARLIER)).json()).earlier as Earlier[]
export const removeEarlier = (id: string) => request(earlierPreview(id), { method: 'DELETE' })
/**
 * The layers of the workspace make room and wait among the earlier ones, for a new beginning or for `next`
 * of them. `work` is what is not on the disk yet: if it cannot be kept, everything stays as it is.
 * False: there were none.
 */
export async function putAside(name: string, work?: Work, next?: string): Promise<boolean> {
  const task = tasks.get(name), last = work ?? task?.next?.work
  if (last !== undefined) await new Promise<void>((ok, fail) => keepLayers(name, last, error => error ? fail(error as Error) : ok(), 0))
  else await task?.running
  const { kept } = await (await request(next ? earlierPreview(next) : EARLIER, { method: 'POST' })).json()
  sent.delete(name)
  bases.delete(name)
  return !!kept
}

export async function hasLayers(name: string): Promise<boolean> {
  const { names } = await (await request(LAYERS)).json()
  return Array.isArray(names) && names.includes(name)
}

export async function loadLayers(name: string): Promise<Work> {
  const found = await request(url(name))
  const data = await found.json()
  const pictures: string[] = []
  const project = await restore(data, async (png) => {
    const bytes = new Uint8Array(await (await request(url(name, png))).arrayBuffer())
    pictures.push(png)
    return bytes
  })
  project.layers.forEach(({ image }, i) => ids.set(image, { [project.colorSpace ?? 'srgb']: pictures[i] }))
  sent.set(name, new Set(pictures))
  knows(name, found)
  return { project, clean: data.clean === true }
}
