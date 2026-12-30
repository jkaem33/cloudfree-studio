import { afterEach, expect, it, vi } from 'vitest'
import { filmType } from './filmType'

const browser = (supports: (type: string) => boolean) => vi.stubGlobal('MediaRecorder', class { static isTypeSupported = supports })
afterEach(() => vi.unstubAllGlobals())

it('records MP4 only with AAC', () => {
  // Chrome on a Mac or Windows: also takes a plain MP4, with Opus in it
  browser(() => true)
  expect(filmType()).toEqual({ mime: 'video/mp4;codecs=avc1,mp4a.40.2', type: 'video/mp4', ext: 'mp4' })
  // one that wants the profile of the pictures named
  browser((type) => !type.includes('avc1,'))
  expect(filmType()!.mime).toBe('video/mp4;codecs=avc1.64003E,mp4a.40.2')
})

it('takes WebM where MP4 would get Opus', () => {
  browser((type) => !type.includes('mp4a'))
  expect(filmType()).toEqual({ mime: 'video/webm;codecs=vp9,opus', type: 'video/webm', ext: 'webm' })
  browser((type) => type === 'video/webm')
  expect(filmType()!.ext).toBe('webm')
})

it('takes the plain MP4 of an older Safari, and says when nothing can be recorded', () => {
  browser((type) => type === 'video/mp4')
  expect(filmType()).toEqual({ mime: 'video/mp4', type: 'video/mp4', ext: 'mp4' })
  browser(() => false)
  expect(filmType()).toBeNull()
  vi.stubGlobal('MediaRecorder', undefined)
  expect(filmType()).toBeNull()
})
