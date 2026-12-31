// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ToastProvider } from '../components/ui'
import { useSavedFiles } from './savedFiles'

function Page() {
  useSavedFiles()
  return null
}

let root: Root
beforeEach(() => {
  vi.useFakeTimers()
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  const host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  act(() => root.render(<ToastProvider><Page /></ToastProvider>))
})
afterEach(() => {
  act(() => root.unmount())
  document.body.replaceChildren()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

/** What the app for Windows and Linux runs in the page. */
const tell = (state: string, name = 'Studio.png') =>
  act(() => { window.dispatchEvent(new CustomEvent('studio:saved', { detail: { name, folder: 'Downloads', state } })) })
const toasts = () => [...document.querySelectorAll('.toast__text')].map((x) => x.textContent)

it('says where a small file went, once, with a way to the folder', () => {
  const open = vi.spyOn(window, 'open').mockReturnValue(null)
  tell('saving')
  act(() => { vi.advanceTimersByTime(200) })
  expect(toasts()).toEqual([])
  tell('saved')
  expect(toasts()).toEqual(['Saved in “Downloads”: Studio.png'])
  act(() => { vi.advanceTimersByTime(1000) })
  expect(toasts()).toHaveLength(1)
  act(() => document.querySelector<HTMLButtonElement>('.toast__btn')!.click())
  expect(open).toHaveBeenCalledWith('/app/downloads', '_blank')
  open.mockRestore()
})

it('does not say that a file is on its way when it is there already', () => {
  tell('saved')
  tell('saving')
  act(() => { vi.advanceTimersByTime(800) })
  expect(toasts()).toEqual(['Saved in “Downloads”: Studio.png'])
})

it('says that a large file is on its way, and nothing more after a failure', () => {
  tell('saving', 'Film.mp4')
  act(() => { vi.advanceTimersByTime(800) })
  expect(toasts()).toEqual(['Saving “Film.mp4” …'])
  tell('saving', 'Chat.docx')
  tell('failed', 'Chat.docx') // the app shows its own window then
  act(() => { vi.advanceTimersByTime(800) })
  expect(toasts()).toEqual(['Saving “Film.mp4” …'])
})
