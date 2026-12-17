// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { CompareOverlay, DownloadMenu, MaskCanvas } from './ViewerTools'
import { PhotoChip } from './ImageExtras'
import { ProjektTag } from './Projects'
import { setLang, t } from '../i18n'
import type { Projekt, StudioImage } from '../api/types'

/* Image-mode texts in both languages: English by default, German when chosen, and a switch re-renders. */

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  setLang('en', { persist: false })
})

const img = { id: 'i1', width: 1216, height: 896, sheet: 'B-0012', prompt: 'a lighthouse' } as unknown as StudioImage
const projekt = { id: 'p1', name: 'Lea', kontext: '', stil: 'soft watercolor', chats: 2, bilder: 1 } as unknown as Projekt

function view() {
  return (
    <>
      <CompareOverlay src="/x.png" />
      <PhotoChip onFile={() => {}} />
      <ProjektTag projekt={projekt} />
      <DownloadMenu img={img} />
      <MaskCanvas width={8} height={8} brush={10} onChange={() => {}} />
    </>
  )
}

const labels = () => [...host.querySelectorAll('[aria-label]')].map((el) => el.getAttribute('aria-label'))

describe('image texts', () => {
  it('render in English by default', () => {
    act(() => root.render(view()))
    const text = host.textContent ?? ''
    expect(text).toContain('Draft')
    expect(text).toContain('Final')
    expect(text).toContain('Photo')
    expect(text).toContain('Project: ')
    expect(text).toContain(', image style: soft watercolor')
    expect(text).toContain('Download')
    expect(labels()).toContain('Compare: draft on the left, final on the right')
    expect(labels()).toContain('Use your own photo')
    expect(labels()).toContain('Mark an area: paint over it with the mouse button held down')
    expect(host.querySelector('[role="slider"]')?.getAttribute('aria-valuetext')).toBe('50 % draft')
  })

  it('render in German and follow a language switch', () => {
    setLang('de', { persist: false })
    act(() => root.render(view()))
    let text = host.textContent ?? ''
    expect(text).toContain('Entwurf')
    expect(text).toContain('Foto')
    expect(text).toContain('Projekt: ')
    expect(text).toContain(', Bildstil: soft watercolor')
    expect(text).toContain('Herunterladen')
    expect(labels()).toContain('Vergleich: links der Entwurf, rechts das Final')
    expect(labels()).toContain('Eigenes Foto als Vorlage')

    act(() => setLang('en', { persist: false }))
    text = host.textContent ?? ''
    expect(text).toContain('Download')
    expect(labels()).toContain('Use your own photo')
  })

  it('counts with plurals in both languages', () => {
    expect(t('image.gallery.trashed', { count: 1, hint: '' })).toBe('1 image is in the Trash')
    expect(t('image.gallery.trashed', { count: 1234, hint: '' })).toBe('1,234 images are in the Trash')
    expect(t('image.jobs.queue.more', { count: 17 })).toBe('17 more waiting')
    expect(t('image.storyboard.render.queued', { count: 6 })).toBe('6 drafts queued')
    setLang('de', { persist: false })
    expect(t('image.gallery.trashed', { count: 1234, hint: '' })).toBe('1.234 Bilder liegen im Papierkorb')
    expect(t('image.jobs.queue.more', { count: 1 })).toBe('1 weiterer wartet')
    expect(t('image.storyboard.render.queued', { count: 1 })).toBe('1 Entwurf eingereiht')
  })
})
