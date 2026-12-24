// @vitest-environment jsdom
import { act, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { setLang } from '../i18n'
import { accepts, FileField } from './FileField'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLElement
let root: Root
const got = vi.fn<(files: File[]) => void>()

beforeEach(() => {
  got.mockClear()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  setLang('en', { persist: false })
})

const png = new File(['x'], 'lake.png', { type: 'image/png' })
const input = () => host.querySelector('input')!
const buttons = () => [...host.querySelectorAll('button')]
const choose = (...files: File[]) => act(async () => {
  Object.defineProperty(input(), 'files', { configurable: true, value: files })
  input().dispatchEvent(new Event('change', { bubbles: true }))
})
const drop = (...files: File[]) => act(async () => {
  const event = Object.assign(new Event('drop', { bubbles: true, cancelable: true }), { dataTransfer: { files, types: ['Files'] } })
  host.querySelector('.file-field')!.dispatchEvent(event)
  expect(event.defaultPrevented).toBe(true)
})
function Field({ disabled }: { disabled?: boolean }) {
  const [files, set] = useState<File[]>([])
  return <fieldset disabled={disabled}><FileField label="Start image" accept="image/png,.webp" files={files}
    onFiles={list => { got(list); set(list) }} onClear={() => set([])} /></fieldset>
}
const text = (ids: string) => ids.split(' ').map(id => document.getElementById(id)!.textContent).join(' ')

it('is a plain button that opens the file dialog', async () => {
  act(() => root.render(<FileField label="Open file" name="First text · Open file" onFiles={got} />))
  expect(host.textContent).toBe('Open file')
  expect(buttons()[0].getAttribute('aria-label')).toBe('First text · Open file')
  expect(input().hidden).toBe(true)
  const opened = vi.spyOn(input(), 'click').mockImplementation(() => {})
  act(() => buttons()[0].click())
  expect(opened).toHaveBeenCalled()
  await choose(png)
  await choose()
  expect(got.mock.calls).toEqual([[[png]]])
})

it('shows the chosen file in our own words, also to a screen reader, and lets go of it', async () => {
  setLang('de', { persist: false })
  act(() => root.render(<Field />))
  const button = buttons()[0]
  expect(text(button.getAttribute('aria-labelledby')!)).toBe('Start image Datei auswählen')
  expect(text(button.getAttribute('aria-describedby')!)).toBe('oder hier ablegen')
  await choose(png)
  expect(text(button.getAttribute('aria-describedby')!)).toBe('lake.png')
  expect(buttons()[1].getAttribute('aria-label')).toBe('lake.png entfernen')
  act(() => buttons()[1].click())
  expect(text(button.getAttribute('aria-describedby')!)).toBe('oder hier ablegen')
  expect(document.activeElement).toBe(button)
})

it('takes a dropped file, but only one that fits and only while it is enabled', async () => {
  act(() => root.render(<Field />))
  await drop(new File(['x'], 'notes.txt', { type: 'text/plain' }))
  expect(got).not.toHaveBeenCalled()
  expect(host.querySelector('[role=alert]')!.textContent).toContain('notes.txt')
  await drop(png, png)
  expect(got.mock.calls).toEqual([[[png]]])
  expect(host.querySelector('[role=alert]')).toBeNull()
  // the field around it can be disabled as well, while something runs
  act(() => root.render(<Field disabled />))
  await drop(png)
  expect(got).toHaveBeenCalledTimes(1)
})

it('compares by type and by ending', () => {
  expect(accepts('video/*,.mov', new File([''], 'A.MOV'))).toBe(true)
  expect(accepts('video/*,.mov', new File([''], 'a', { type: 'video/mp4' }))).toBe(true)
  expect(accepts('video/*,.mov', png)).toBe(false)
  expect(accepts(undefined, png)).toBe(true)
})

it('is the only file field in Studio', () => {
  const sources = import.meta.glob<string>(['../**/*.tsx', '!../**/*.test.tsx'], { query: '?raw', import: 'default', eager: true })
  const own = Object.entries(sources).filter(([, code]) => /type=["']file["']/.test(code)).map(([path]) => path)
  expect(own).toEqual(['./FileField.tsx'])
})
