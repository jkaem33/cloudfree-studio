import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { framePage } from '../lib/documentFrame'
import type { WordPage } from '../lib/docx'
import { fitPages } from '../lib/docxFit'
import { useT } from '../i18n'
import type { PagesProps } from './DocumentPanel'

/** Two files with the same styles have the same frame: only a new one loads. */
let frames = 0
const EMPTY = { widths: [], height: 0 }
/** The pages of a Word file; an exported page is one. */
const pagesOf = (body: HTMLElement) => {
  const pages = [...body.querySelectorAll<HTMLElement>('section.docx')]
  return pages.length ? pages : [body]
}

/** A Word file or an exported page in a sealed frame (lib/documentFrame.ts). The box around it scrolls, the frame is as high as its content. */
export default function DocumentFrame({ bytes, kind, zoom, onZoom, onError, onLost, selectable }: Pick<PagesProps, 'bytes' | 'zoom' | 'onZoom' | 'onError' | 'selectable'> & {
  kind: 'docx' | 'html'
  /** Pictures in it that no browser can draw, or that are too large. */
  onLost: () => void
}) {
  const t = useT()
  const box = useRef<HTMLDivElement>(null)
  const frame = useRef<HTMLIFrameElement>(null)
  const [page, setPage] = useState<Omit<WordPage, 'fill'> & Partial<WordPage> & { key: number } | null>(null)
  /** Width of every page at zoom 1, none for a page that fits itself in, and height of the whole as it is now. */
  const [size, setSize] = useState<{ widths: number[]; height: number }>(EMPTY)
  const [room, setRoom] = useState(0)
  const report = useRef({ onError, onLost })
  report.current = { onError, onLost }

  useEffect(() => {
    let live = true
    const read = async (): Promise<Omit<WordPage, 'fill'> & Partial<WordPage>> => {
      if (kind === 'html') return { html: framePage(new TextDecoder().decode(bytes)), fonts: [], lost: 0 }
      return (await import('../lib/docx')).docxFrame(bytes)
    }
    read()
      .then((next) => {
        if (!live) return
        setSize(EMPTY)
        setPage({ ...next, key: ++frames })
      })
      .catch((err: unknown) => live && report.current.onError(err))
    return () => { live = false }
  }, [bytes, kind])

  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    const measure = () => setRoom(el.clientWidth)
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const watch = useRef<ResizeObserver | null>(null)
  useEffect(() => () => watch.current?.disconnect(), [])
  const loaded = useCallback(async () => {
    const doc = frame.current?.contentDocument
    const view = doc?.defaultView as (Window & typeof globalThis) | null | undefined
    if (!doc?.body || !view || !page) return
    for (const f of page.fonts) {
      try {
        const face = new view.FontFace(f.family, f.bytes, { weight: f.weight, style: f.style })
        doc.fonts.add(face)
      } catch {
        /* a font no browser reads: the next one in its list is used */
      }
    }
    let lost = page.lost
    try {
      lost += (await page.fill?.(doc)) ?? 0
    } catch (err) {
      if (frame.current?.contentDocument === doc) report.current.onError(err)
      return
    }
    if (frame.current?.contentDocument !== doc) return
    if (lost) report.current.onLost()
    const widths = [...doc.querySelectorAll<HTMLElement>('section.docx')].map((s) => s.offsetWidth)
    const measure = () => setSize({ widths, height: doc.body.offsetHeight })
    measure()
    watch.current?.disconnect()
    watch.current = new ResizeObserver(measure)
    watch.current.observe(doc.body)
  }, [page])

  // A click into the frame takes the focus, and Safari tells nobody about the keys pressed in there: Escape would be
  // dead. So the focus comes back, unless text is marked, which only the frame itself can copy.
  useEffect(() => {
    const timer = window.setInterval(() => {
      const el = frame.current
      if (el && document.activeElement === el && el.contentDocument?.getSelection()?.isCollapsed !== false) box.current?.focus({ preventScroll: true })
    }, 250)
    return () => window.clearInterval(timer)
  }, [])

  const { widths, height } = size
  const fit = useMemo(() => fitPages(widths, zoom, room), [widths, zoom, room])
  const { scale } = fit
  const width = Math.max(room, fit.width)
  const ready = height > 0

  /** What stands at the top edge, page and share of it, and in the middle from left to right, as a share of the width. It begins above the first page. */
  const place = useRef({ page: 0, share: -1, middle: 0.5 })
  /** Scale of the page people look at. */
  const [shown, setShown] = useState(0)
  useEffect(() => { if (ready) onZoom(scale * (fit.pages[shown] ?? 1)) }, [ready, scale, fit, shown, onZoom])
  const scrolled = () => {
    const el = box.current
    const body = frame.current?.contentDocument?.body
    if (!el || !body || !ready) return
    const pages = pagesOf(body)
    const at = (y: number) => Math.max(0, pages.findLastIndex((p) => p.offsetTop <= y / scale))
    const page = at(el.scrollTop)
    const share = (el.scrollTop / scale - pages[page].offsetTop) / (pages[page].offsetHeight * (fit.pages[page] ?? 1))
    place.current = { page, share, middle: (el.scrollLeft + el.clientWidth / 2) / el.scrollWidth }
    setShown(at(el.scrollTop + el.clientHeight / 3))
  }

  // it stays there when the zoom or the width changes
  useLayoutEffect(() => {
    const body = frame.current?.contentDocument?.body
    const el = box.current
    if (!body || !el || !page || !ready) return
    body.style.width = `${width / scale}px`
    body.style.transformOrigin = '0 0'
    body.style.transform = `scale(${scale})`
    const pages = pagesOf(body)
    fit.pages.forEach((k, i) => {
      // no CSS `zoom`: it would break the lines anew
      const less = k < 1 ? k - 1 : 0
      Object.assign(pages[i].style, less
        ? { transform: `scale(${k})`, transformOrigin: 'top', margin: `0 ${(less * widths[i]) / 2}px ${less * pages[i].offsetHeight}px` }
        : { transform: '', margin: '' })
    })
    if (body.offsetHeight !== height) {
      setSize({ widths, height: body.offsetHeight })
      return
    }
    const now = place.current
    if (width <= room) now.middle = 0.5
    const top = pages[now.page] ?? body
    el.scrollTop = (top.offsetTop + now.share * top.offsetHeight * (fit.pages[now.page] ?? 1)) * scale
    el.scrollLeft = now.middle * width - room / 2
  }, [page, ready, width, scale, fit, widths, height, room])

  return (
    <div className="dp-scroll dp-ground" ref={box} tabIndex={0} role="group" aria-label={t('chat.docs.document')}
      onScroll={scrolled}>
      {page && (
        <iframe
          key={page.key}
          ref={frame}
          className="dp-frame"
          title={t('chat.docs.document')}
          tabIndex={-1}
          sandbox="allow-same-origin"
          srcDoc={page.html}
          referrerPolicy="no-referrer"
          inert={!selectable}
          onLoad={() => void loaded()}
          style={{ width, height: ready ? height * scale : '100%', visibility: ready ? undefined : 'hidden' }}
        />
      )}
    </div>
  )
}
