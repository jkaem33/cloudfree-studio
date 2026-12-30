import { useEffect, useRef } from 'react'
import type { Slide, SlideParagraph, Slides } from '../api/share'
import { useT } from '../i18n'
import type { Jump } from './DocumentPanel'
import { cx } from './ui'
import './slide-view.css'

/** The text of a presentation, slide by slide. Pictures, colors and the layout of the file are not shown, and it says so. */
export default function SlideView({ data, jump, onPage, onPages }: {
  data: Slides
  jump: Jump
  onPage: (page: number) => void
  onPages: (count: number) => void
}) {
  const t = useT()
  const box = useRef<HTMLDivElement>(null)
  const { slides, total } = data
  useEffect(() => onPages(slides.length), [slides, onPages])
  const { page } = jump
  /** Where a jump ended. At the end of the list its slide is not the one the position would name. */
  const landed = useRef(-1)
  useEffect(() => {
    const el = box.current
    const target = page ? el?.querySelector<HTMLElement>(`[data-page="${page}"]`) : null
    if (!el || !target || !page) return
    el.scrollTop = target.offsetTop - el.offsetTop - 12
    landed.current = el.scrollTop
    onPage(page)
  }, [jump, page, onPage])

  const follow = () => {
    const el = box.current
    if (!el || Math.abs(el.scrollTop - landed.current) < 2) return
    landed.current = -1
    const line = el.scrollTop + el.clientHeight / 3
    const atEnd = el.scrollTop + el.clientHeight >= el.scrollHeight - 2
    const all = [...el.querySelectorAll<HTMLElement>('[data-page]')]
    const now = atEnd ? all.at(-1) : all.find((s) => s.offsetTop - el.offsetTop + s.offsetHeight > line)
    if (now) onPage(Number(now.dataset.page))
  }

  return (
    <div className="dp-scroll sv" ref={box} tabIndex={0} role="group" aria-label={t('chat.docs.document')} onScroll={follow}>
      {slides.map((s) => <SlideCard key={s.n} slide={s} target={jump.marked && page === s.n} />)}
      <p className="sv-foot">
        {total > slides.length ? t('share.slides.cut', { shown: String(slides.length), total: String(total) }) : t('share.slides.onlyText')}
      </p>
    </div>
  )
}

function SlideCard({ slide, target }: { slide: Slide; target: boolean }) {
  const t = useT()
  const name = t('share.slides.slide', { n: String(slide.n) })
  return (
    <section className={cx('sv-slide', slide.hidden && 'is-hidden', target && 'is-target')} data-page={slide.n} aria-label={name}>
      <p className="sv-slide__n">
        <span>{name}</span>
        {slide.hidden && <span className="cs-badge">{t('share.slides.hidden')}</span>}
      </p>
      <div className="sv-paper">
        {slide.title && <h3 className="sv-title">{slide.title}</h3>}
        {groups(slide.blocks).map((g, i) =>
          'rows' in g ? <SlideTable key={i} rows={g.rows} />
            : g.bullets ? (
              <ul key={i} className="sv-list">
                {g.items.map((p, k) => <li key={k} data-level={p.level || undefined} style={{ marginInlineStart: `${Math.min(p.level, 5) * 1.25}em` }}>{p.text}</li>)}
              </ul>
            ) : g.items.map((p, k) => <p key={`${i}-${k}`} className="sv-text">{p.text}</p>))}
        {!slide.title && !slide.blocks.length && <p className="sv-empty">{t('share.slides.empty')}</p>}
      </div>
      {slide.pictures > 0 && <p className="sv-more">{t('share.slides.pictures', { count: slide.pictures })}</p>}
      {slide.notes && (
        <div className="sv-notes">
          <h4>{t('share.slides.notes')}</h4>
          <p>{slide.notes}</p>
        </div>
      )}
    </section>
  )
}

type Group = { rows: string[][] } | { bullets: boolean; items: SlideParagraph[] }

/** Points that follow each other are one list. */
function groups(blocks: Slide['blocks']): Group[] {
  const out: Group[] = []
  for (const block of blocks) {
    const last = out.at(-1)
    if ('rows' in block) out.push(block)
    else if (last && 'items' in last && last.bullets === block.bullet) last.items.push(block)
    else out.push({ bullets: block.bullet, items: [block] })
  }
  return out
}

function SlideTable({ rows }: { rows: string[][] }) {
  const [head, ...rest] = rows
  return (
    <div className="sv-table">
      <table>
        <thead><tr>{head?.map((c, i) => c ? <th key={i} scope="col">{c}</th> : <td key={i} />)}</tr></thead>
        <tbody>{rest.map((row, i) => <tr key={i}>{row.map((c, k) => <td key={k}>{c}</td>)}</tr>)}</tbody>
      </table>
    </div>
  )
}
