// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { useOpenedFiles } from './openedFiles'

it('turns what the Mac app hands over into files, for the page that is shown last', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const first = vi.fn()
  const second = vi.fn()
  const Page = ({ open }: { open: (files: File[]) => void }) => { useOpenedFiles(open); return null }
  const root = createRoot(document.createElement('div'))
  act(() => root.render(<Page open={first} />))
  act(() => root.render(<Page open={second} />))
  window.studioOpenFiles!([{ name: 'Übersicht.TXT', data: btoa('\xc3\xa4b') }, { name: 'Foto.JPG', data: btoa('\xff\xd8') }])
  expect(first).not.toHaveBeenCalled()
  const [text, photo] = second.mock.calls[0][0] as File[]
  expect([text.name, text.size, photo.name, photo.type]).toEqual(['Übersicht.TXT', 3, 'Foto.JPG', 'image/jpeg'])
  const bytes = await new Promise((done) => { const r = new FileReader(); r.onload = () => done(r.result); r.readAsText(text) })
  expect(bytes).toBe('äb')
  act(() => root.unmount())
  expect(window.studioOpenFiles).toBeUndefined()
  vi.unstubAllGlobals()
})
