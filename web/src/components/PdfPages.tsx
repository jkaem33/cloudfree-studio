import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { PX_PER_POINT, TextLayer, hasHugePicture, openPdf, type PDFDocumentProxy, type PDFPageProxy } from '../lib/pdf'
import { PAGE_GAP, pageAt, pageScales, pageTops, pagesNear, sharpness, type PageSize } from '../lib/pdfLayout'
import { useT } from '../i18n'
import type { PagesProps } from './DocumentPanel'

/** Pages whose size is read before the first one shows; the rest follows in the background. */
const FIRST = 40

const sizeOf = (page: PDFPageProxy): PageSize => {
  const v = page.getViewport({ scale: PX_PER_POINT })
  return { w: v.width, h: v.height }
}

/** The pages of a PDF as they are. Only those near the visible part exist: a long PDF needs no more memory than a short one. */
export default function PdfPages({ bytes, zoom, onZoom, jump, onPage, onPages, onError, onLost, selectable }: PagesProps & { onLost: () => void }) {
  const [pdf, setPdf] = useState<PDFDocumentProxy | null>(null)
  const [sizes, setSizes] = useState<PageSize[]>([])
  const box = useRef<HTMLDivElement>(null)
  const [view, setView] = useState({ top: 0, height: 0, width: 0 })
  const report = useRef({ onPages, onError, onLost })
  report.current = { onPages, onError, onLost }

  useEffect(() => {
    let live = true
    const task = openPdf(bytes)
    const read = async () => {
      const doc = await task.promise
      const all: PageSize[] = []
      const show = () => {
        // sizes still missing: as the first page, corrected once they are known
        if (live) setSizes(Array.from({ length: doc.numPages }, (_, i) => all[i] ?? all[0]))
      }
      for (let n = 1; live && n <= doc.numPages; n++) {
        all.push(sizeOf(await doc.getPage(n)))
        if (n === Math.min(FIRST, doc.numPages)) {
          if (!live) return
          show()
          setPdf(doc)
          report.current.onPages(doc.numPages)
          if (hasHugePicture(bytes)) report.current.onLost()
        }
      }
      if (doc.numPages > FIRST) show()
    }
    read().catch((err: unknown) => {
      if (live) report.current.onError(err)
    })
    return () => {
      live = false
      setPdf(null)
      void task.destroy()
    }
  }, [bytes])

  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    const measure = () => setView((v) => ({ ...v, top: el.scrollTop, height: el.clientHeight, width: el.clientWidth }))
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const scales = useMemo(() => pageScales(sizes, zoom, view.width), [sizes, zoom, view.width])
  const tops = useMemo(() => pageTops(sizes, scales), [sizes, scales])
  const wide = useMemo(() => Math.max(view.width, Math.round(sizes.reduce((w, s, i) => Math.max(w, s.w * scales[i]), 0) + 2 * PAGE_GAP)), [sizes, scales, view.width])

  /** What stands at the top edge: page and share of it. It stays there when the zoom, the width or a page size changes. */
  const place = useRef({ page: 0, share: 0 })
  const goTo = useCallback((page: number, share = 0) => {
    const el = box.current
    if (!el || !tops[page + 1]) return
    el.scrollTop = tops[page] - PAGE_GAP / 2 + share * (tops[page + 1] - tops[page])
    place.current = { page, share }
    setView((v) => ({ ...v, top: el.scrollTop }))
  }, [tops])
  useLayoutEffect(() => { if (pdf) goTo(place.current.page, place.current.share) }, [pdf, goTo])
  /** What stands in the middle from left to right, as a share of the whole width: the pages lie around 0.5. */
  const middle = useRef(0.5)
  useLayoutEffect(() => {
    const el = box.current
    if (!el || !pdf) return
    if (wide <= view.width) middle.current = 0.5
    el.scrollLeft = middle.current * wide - view.width / 2
  }, [pdf, wide, view.width])
  const latest = useRef(goTo)
  latest.current = goTo
  useLayoutEffect(() => { if (pdf && jump.page) latest.current(Math.min(jump.page, pdf.numPages) - 1) }, [pdf, jump])

  const current = pdf ? pageAt(tops, view.top + view.height / 3) + 1 : 0
  useEffect(() => { if (current) onPage(current) }, [current, onPage])
  const scale = scales[current - 1]
  useEffect(() => { if (scale) onZoom(scale) }, [scale, onZoom])

  const [first, last] = pdf ? pagesNear(tops, view.top, view.height) : [0, -1]
  const t = useT()
  return (
    <div
      className="dp-scroll dp-ground"
      ref={box}
      tabIndex={0}
      role="group"
      aria-label={t('chat.docs.document')}
      onScroll={(e) => {
        const { scrollTop: top, scrollLeft, clientWidth, scrollWidth } = e.currentTarget
        const at = top + PAGE_GAP / 2
        const page = pageAt(tops, at)
        place.current = { page, share: Math.max(0, (at - tops[page]) / (tops[page + 1] - tops[page])) }
        middle.current = (scrollLeft + clientWidth / 2) / scrollWidth
        setView((v) => ({ ...v, top }))
      }}
    >
      {pdf && (
        <div className="pdf-pages" style={{ height: tops[tops.length - 1], minWidth: wide }}>
          {sizes.slice(first, last + 1).map((s, i) => {
            const n = first + i + 1
            return (
              <PdfPage key={n} pdf={pdf} n={n} top={tops[n - 1]} width={Math.round(s.w * scales[n - 1])} height={Math.round(s.h * scales[n - 1])}
                scale={scales[n - 1]} selectable={selectable} mark={jump.marked && jump.page === n ? jump.seq : 0} />
            )
          })}
        </div>
      )}
    </div>
  )
}

function PdfPage({ pdf, n, top, width, height, scale, selectable, mark }: {
  pdf: PDFDocumentProxy
  n: number
  top: number
  width: number
  height: number
  scale: number
  selectable: boolean
  /** The page an answer named: a new number shows the mark again. */
  mark: number
}) {
  const t = useT()
  const paper = useRef<HTMLDivElement>(null)
  const text = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const host = paper.current
    const layer = text.current
    if (!host || !layer) return
    let live = true
    let stop = () => {}
    const draw = async () => {
      const page = await pdf.getPage(n)
      if (!live) return
      const viewport = page.getViewport({ scale: scale * PX_PER_POINT })
      const sharp = sharpness(viewport.width, viewport.height, window.devicePixelRatio || 1)
      const canvas = document.createElement('canvas')
      canvas.width = Math.max(1, Math.round(viewport.width * sharp))
      canvas.height = Math.max(1, Math.round(viewport.height * sharp))
      const render = page.render({ canvas, viewport, transform: sharp === 1 ? undefined : [sharp, 0, 0, sharp, 0, 0] })
      stop = () => render.cancel()
      try {
        await render.promise
      } catch (err) {
        canvas.width = canvas.height = 0
        throw err
      }
      if (!live) return
      // the old picture stays, stretched, until the sharp one is ready
      free(host)
      host.replaceChildren(canvas)
      if (selectable) {
        layer.replaceChildren()
        const words = new TextLayer({ textContentSource: page.streamTextContent(), container: layer, viewport })
        stop = () => words.cancel()
        await words.render()
      }
    }
    // while somebody drags the edge or steps through the zoom, only the last size is drawn
    const timer = window.setTimeout(() => {
      draw().catch((err: unknown) => {
        // left again before it was drawn, or one broken page: the others still show
        if (live) console.warn(`PDF page ${n}`, err)
      })
    }, host.hasChildNodes() ? 140 : 0)
    return () => {
      live = false
      window.clearTimeout(timer)
      stop()
    }
  }, [pdf, n, scale, selectable])

  // Safari gives the memory of a canvas back only when it has no size any more
  useEffect(() => {
    const host = paper.current
    return () => { if (host) free(host) }
  }, [])

  return (
    <div className="pdf-page" data-page={n} role="group" aria-label={t('chat.docs.page', { n: String(n) })}
      style={{ top, width, height, '--total-scale-factor': scale * PX_PER_POINT } as React.CSSProperties}>
      <div className="pdf-page__paper" ref={paper} />
      <div className="pdf-text" ref={text} />
      {mark > 0 && <span key={mark} className="pdf-page__mark" aria-hidden />}
    </div>
  )
}

function free(host: HTMLElement) {
  for (const canvas of host.querySelectorAll('canvas')) canvas.width = canvas.height = 0
}
