/**
 * How the browser records a film. MP4 only with AAC sound: Chrome puts Opus into a plain `video/mp4`, which QuickTime
 * and many televisions do not play. Without AAC (Chrome on Linux, Firefox) it is WebM, where Opus belongs. A plain
 * `video/mp4` comes last, for an older Safari: it has no WebM and always takes AAC. Browsers differ in how exactly
 * they want H.264 named.
 */
const TYPES = [
  'video/mp4;codecs=avc1,mp4a.40.2',
  'video/mp4;codecs=avc1.64003E,mp4a.40.2',
  'video/mp4;codecs=avc1.42E01E,mp4a.40.2',
  'video/webm;codecs=vp9,opus',
  'video/webm',
  'video/mp4',
]

/** What `MediaRecorder` is asked for, and the kind of file that comes out; null if this browser records no film. */
export function filmType(): { mime: string; type: string; ext: 'mp4' | 'webm' } | null {
  const mime = typeof MediaRecorder === 'undefined' ? undefined : TYPES.find((type) => MediaRecorder.isTypeSupported(type))
  if (!mime) return null
  const type = mime.split(';')[0]
  return { mime, type, ext: type === 'video/mp4' ? 'mp4' : 'webm' }
}
