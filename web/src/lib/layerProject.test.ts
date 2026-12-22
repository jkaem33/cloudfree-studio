import { afterEach, expect, it, vi } from 'vitest'
import { deserialize, emptyProject, makeLayer } from './layerProject'

const png = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
const layer = { ...makeLayer({} as ImageBitmap, 'Test'), png, flip: true, x: -18, locked: true, blend: 'overlay' }
const project = { ...emptyProject, version: 1, layers: [layer] }
afterEach(() => { vi.unstubAllGlobals() })

it('restores layer placement, blend, visibility and lock state', async () => {
  const image = { width: 1, height: 1, close: vi.fn() }
  vi.stubGlobal('createImageBitmap', vi.fn().mockResolvedValue(image))
  const restored = await deserialize(JSON.stringify(project))
  expect(restored.layers[0]).toMatchObject({ name: 'Test', image, flip: true, x: -18, locked: true, visible: true, blend: 'overlay' })
  expect(image.close).not.toHaveBeenCalled()
})

it('rejects invalid projects before decoding any bitmaps', async () => {
  const decode = vi.fn()
  vi.stubGlobal('createImageBitmap', decode)
  for (const patch of [
    { version: 2 }, { width: 6000, height: 6000 }, { border: -1 }, { layers: [] },
    { layers: Array(13).fill(layer) }, { layers: [{ ...layer, png: 'https://example.invalid/test.png' }] },
    { layers: [{ ...layer, blend: 'copy' }] }, { layers: [{ ...layer, opacity: 1.5 }] },
  ]) await expect(deserialize(JSON.stringify({ ...project, ...patch }))).rejects.toThrow()
  expect(decode).not.toHaveBeenCalled()
})

it('releases already decoded images when the remaining data is invalid', async () => {
  const close = vi.fn()
  vi.stubGlobal('createImageBitmap', vi.fn().mockResolvedValue({ close }))
  await expect(deserialize(JSON.stringify({ ...project, layers: [layer, { ...layer, png: '' }] }))).rejects.toThrow()
  expect(close).toHaveBeenCalledOnce()
})
