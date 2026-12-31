// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { useOpenedFiles, type OpenedFiles } from './openedFiles'

it('turns what the Mac app hands over into files, for the page that is shown last', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const first = vi.fn()
  const second = vi.fn()
  let given!: OpenedFiles
  const Page = ({ open }: { open: (count: number) => void }) => { given = useOpenedFiles(open); return null }
  const root = createRoot(document.createElement('div'))
  act(() => root.render(<Page open={first} />))
  act(() => root.render(<Page open={second} />))
  act(() => window.studioOpenFiles!([{ name: 'Übersicht.TXT', data: btoa('\xc3\xa4b') }, { name: 'Foto.JPG', data: btoa('\xff\xd8') }]))
  expect(first).not.toHaveBeenCalled()
  expect(second.mock.calls).toEqual([[2]])
  const [text, photo] = given.files
  expect([text.name, text.size, photo.name, photo.type]).toEqual(['Übersicht.TXT', 3, 'Foto.JPG', 'image/jpeg'])
  const bytes = await new Promise((done) => { const r = new FileReader(); r.onload = () => done(r.result); r.readAsText(text) })
  expect(bytes).toBe('äb')
  // more of them before the chat could take the first ones, and only what it took is gone
  act(() => {
    window.studioOpenFiles!([{ name: 'a.txt', data: '' }])
    window.studioOpenFiles!([{ name: 'b.txt', data: '' }])
  })
  expect(given.files.map((file) => file.name)).toEqual(['Übersicht.TXT', 'Foto.JPG', 'a.txt', 'b.txt'])
  act(() => given.taken([text, photo]))
  expect(given.files.map((file) => file.name)).toEqual(['a.txt', 'b.txt'])
  act(() => root.unmount())
  expect(window.studioOpenFiles).toBeUndefined()
  vi.unstubAllGlobals()
})
