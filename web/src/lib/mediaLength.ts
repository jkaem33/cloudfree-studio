/** How long sound and video are, from what the file says about itself, before the browser decodes all of it. */

/** Sound of unknown length may have this many bytes. Half an hour in good quality is smaller. */
const UNKNOWN_BYTES = 20_000_000

/** A recording of the browser, also Studio's own film, does not say how long it is before one went to its end. */
export async function wholeLength(media: HTMLMediaElement) {
  if (media.duration === Infinity) await new Promise<void>((done) => {
    const timer = setTimeout(done, 10_000)
    media.ondurationchange = () => {
      if (media.duration === Infinity) return
      clearTimeout(timer)
      done()
    }
    media.currentTime = 1e7
  })
  return media.duration
}

/**
 * Refuses sound that is far too long, with the text `long`: a file of a few MB can hold many hours, and decoding
 * takes gigabytes for them. The length that was really decoded counts afterwards. This one can be an estimate
 * (an MP3 with a changing bit rate), so what is up to twice too long is still decoded.
 */
export async function refuseLong(file: Blob, seconds: number, long: string, unreadable: string) {
  const url = URL.createObjectURL(file)
  const media = new Audio()
  try {
    const length = await new Promise<number>((done) => {
      const timer = setTimeout(done, 10_000, NaN)
      media.onloadedmetadata = () => {
        clearTimeout(timer)
        done(wholeLength(media))
      }
      media.onerror = () => {
        clearTimeout(timer)
        done(NaN)
      }
      media.preload = 'metadata'
      media.src = url
    })
    if (Number.isFinite(length)) {
      if (length > 2 * seconds) throw Error(long)
    } else if (file.size > UNKNOWN_BYTES) throw Error(unreadable)
  } finally {
    media.onloadedmetadata = media.onerror = media.ondurationchange = null
    media.removeAttribute('src')
    media.load()
    URL.revokeObjectURL(url)
  }
}
