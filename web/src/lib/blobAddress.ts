/**
 * The address of a file the person picked, for the `src` of a picture or film.
 * A browser answers with `blob:` and an id; anything else, or a character of HTML in it, is never shown.
 */
export function blobAddress(file: Blob): string {
  const url = URL.createObjectURL(file)
  if (url.startsWith('blob:') && !/["'&<>]/.test(url)) return url
  URL.revokeObjectURL(url)
  return ''
}
