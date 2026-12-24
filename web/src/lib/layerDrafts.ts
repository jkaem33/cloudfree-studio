import { ApiError, request } from '../api/client'
import { flat, restore, type Project } from './layerProject'
import { markUnsaved } from './unsaved'

/**
 * Keeps unfinished layers with the Studio data (layers.py), so that a quit or a crash does not cost them.
 * A picture is sent once; after that a change costs only the small project.
 */
const LAYERS = '/api/workspace/layers'
const DELAY = 800

type Work = { project: Project; /** The person saved this version as a file or a picture. */ clean: boolean }
type Task = { next?: Work | null; timer?: ReturnType<typeof setTimeout>; running?: boolean; done: (error?: unknown) => void }
const tasks = new Map<string, Task>()
/** Names of the pictures; the bytes depend on the colour space of the project. */
const ids = new WeakMap<ImageBitmap, Partial<Record<PredefinedColorSpace, string>>>()
/** Which pictures the server has, per project. */
const sent = new Map<string, Set<string>>()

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
    await request(url(name), { method: 'PUT', body: JSON.stringify({ ...project, layers, version: 1, clean }) })
    sent.set(name, new Set(layers.map((l) => l.png)))
  } catch (error) {
    sent.delete(name) // another window may have removed pictures: send them all again next time
    throw error
  }
}

async function run(name: string, task: Task) {
  if (task.running) return
  task.running = true
  try {
    for (let again = true; task.next !== undefined; ) {
      const work = task.next
      task.next = undefined
      try {
        if (work) await send(name, work)
        else {
          sent.delete(name)
          await request(url(name), { method: 'DELETE' })
        }
        if (task.next === undefined) markUnsaved(layerMark(name), false)
        task.done()
      } catch (error) {
        if (again && error instanceof ApiError && error.status === 409) {
          again = false
          task.next ??= work
        } else task.done(error)
      }
    }
  } finally {
    task.running = false
  }
}

/** null: there is nothing to keep any more. Goes on when the editor is closed meanwhile. */
export function keepLayers(name: string, work: Work | null, done: (error?: unknown) => void) {
  const task: Task = tasks.get(name) ?? { done }
  tasks.set(name, task)
  Object.assign(task, { next: work, done })
  clearTimeout(task.timer)
  task.timer = setTimeout(() => void run(name, task), DELAY)
}

export async function hasLayers(name: string): Promise<boolean> {
  const { names } = await (await request(LAYERS)).json()
  return Array.isArray(names) && names.includes(name)
}

export async function loadLayers(name: string): Promise<Work> {
  const data = await (await request(url(name))).json()
  const pictures: string[] = []
  const project = await restore(data, async (png) => {
    const bytes = new Uint8Array(await (await request(url(name, png))).arrayBuffer())
    pictures.push(png)
    return bytes
  })
  project.layers.forEach(({ image }, i) => ids.set(image, { [project.colorSpace ?? 'srgb']: pictures[i] }))
  sent.set(name, new Set(pictures))
  return { project, clean: data.clean === true }
}
