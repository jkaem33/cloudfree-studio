import {expect, it} from 'vitest'
import {VIDEO_SIZE, VIDEO_SIZES, videoSizeLabel} from './videoSizes'

it('starts with the size that gave clean clips and says which ones are rough', () => {
  expect(VIDEO_SIZE).toBe('832x512')
  expect(VIDEO_SIZES.map(videoSizeLabel)).toEqual(['832 × 512', '512 × 832',
    '512 × 512 · faster, but rough', '640 × 384 · faster, but rough', '384 × 640 · faster, but rough'])
})
