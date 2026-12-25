import { getDocument, version, TextLayer, VerbosityLevel, GlobalWorkerOptions, type PDFDocumentLoadingTask, type PDFDocumentProxy, type PDFPageProxy } from 'pdfjs-dist/legacy/build/pdf.mjs'
import workerUrl from 'pdfjs-dist/legacy/build/pdf.worker.min.mjs?url'

/* Only PdfPages.tsx imports this file, so pdf.js loads with the first PDF somebody opens. */

export { TextLayer }
export type { PDFDocumentLoadingTask, PDFDocumentProxy, PDFPageProxy }

GlobalWorkerOptions.workerSrc = workerUrl

/** Character maps, fonts and decoders: files of Studio itself (`pdfFiles` in vite.config.ts). */
const FILES = import.meta.env.DEV ? '/node_modules/pdfjs-dist/' : `/assets/pdfjs-${version}/`

/** CSS pixels per PDF point: at zoom 1 a page has its real size. */
export const PX_PER_POINT = 96 / 72

/** Pixels of the largest picture that is drawn: an A3 page scanned at 600 dpi has 70 million. Each takes about 20 bytes of memory. */
const MAX_PICTURE = 75_000_000

/** pdf.js leaves out a larger picture and tells nobody. The size of every picture stands in the file as plain text. */
export function hasHugePicture(bytes: ArrayBuffer): boolean {
  const text = new TextDecoder('latin1').decode(bytes)
  for (const { index } of text.matchAll(/\/Subtype\s{0,9}\/Image\b/g)) {
    // its dictionary: from the start of the object to the data
    const before = text.slice(Math.max(0, index - 2000), index)
    const after = text.slice(index, index + 2000)
    const dict = before.slice(before.lastIndexOf(' obj') + 1) + after.split('stream', 1)[0]
    const size = (name: string) => Number(new RegExp(`/${name}\\s{0,9}(\\d+)`).exec(dict)?.[1] ?? 0)
    if (size('Width') * size('Height') > MAX_PICTURE) return true
  }
  return false
}

/** Opens a PDF. Scripts in it never run (that needs a part of pdf.js Studio does not ship), its links are only drawn. */
export function openPdf(bytes: ArrayBuffer): PDFDocumentLoadingTask {
  const files = new URL(FILES, window.location.href).href
  return getDocument({
    data: new Uint8Array(bytes.slice(0)), // pdf.js takes the bytes away, the panel may need them again
    cMapUrl: `${files}cmaps/`,
    standardFontDataUrl: `${files}standard_fonts/`,
    wasmUrl: `${files}wasm/`,
    useWasm: false,
    enableXfa: false,
    disableWorkerRendering: true,
    maxImageSize: MAX_PICTURE,
    verbosity: VerbosityLevel.ERRORS,
  })
}
