// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import type { StudioImage } from '../api/types'
vi.mock('../state/studio', async original => ({ ...await original<object>(), useStudio: () => ({ jobs: [], gallery: { images: [] }, status: {} }) }))
import { TileMenu } from './GalleryTools'

afterEach(() => vi.unstubAllGlobals())
it.each([['', false], ['a red bridge', true]])('offers “Use prompt” only for a picture with a prompt (%j)', async (prompt, offered) => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  HTMLElement.prototype.showPopover = () => {}
  HTMLElement.prototype.hidePopover = () => {}
  const img = { id: 'one', sheet: 'B-0001', prompt, preset: 'final', art: 'werkzeug', width: 40, height: 30, seed: 7 } as unknown as StudioImage
  const host = document.body.appendChild(document.createElement('div')), root = createRoot(host), no = () => {}
  await act(async () => root.render(<TileMenu target={{ img, x: 0, y: 0 } as never} selection={null} selected={false}
    onClose={no} onOpen={no} onUsePrompt={no} onToggleSelect={no} onClearSelection={no} onTrashed={no} />))
  expect(host.textContent).toContain('Open')
  expect(host.textContent!.includes('Use prompt')).toBe(offered)
  act(() => root.unmount())
  host.remove()
})
