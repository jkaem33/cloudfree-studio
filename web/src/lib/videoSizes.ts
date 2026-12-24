import {t} from '../i18n'

/** Sizes the server renders. Wan was trained for larger pictures: below 832 × 512 real clips had
 *  washed-out colors and blocks, so the small ones are only for a quick look. */
export const VIDEO_SIZES = ['832x512', '512x832', '512x512', '640x384', '384x640'] as const
export const VIDEO_SIZE = VIDEO_SIZES[0]

export function videoSizeLabel(size: string): string {
  const [width, height] = size.split('x').map(Number)
  const name = width + ' × ' + height
  return width * height < 832 * 512 ? t('models.workspace.videoRough', {size: name}) : name
}
