import { memo, useEffect, useMemo, useRef, useState } from 'react'
import type { Slide, SlideParagraph, Slides } from '../api/share'
import { useT } from '../i18n'
import type { Jump } from './DocumentPanel'
import { cx } from './ui'
import './slide-view.css'

/** Paragraphs and cells that are added at once: a long presentation grows while somebody scrolls, like a sheet. */
const STEP = 4000
/** A jump draws up to this many before its slide too; what comes before those needs a click. */
const NEAR = 20_000
/** A chart of Excel has up to 255 columns, a table of PowerPoint 75. */
const COLUMNS = 300

const weigh = (block: Slide['blocks'][number]) => 'rows' in block ? block.rows.reduce((sum, row) => sum + 1 + Math.min(row.length, COLUMNS), 0) : 1
/** What a slide costs to draw. */
const weight = (slide: Slide) => slide.blocks.reduce((sum, block) => sum + weigh(block), 5)

/** What fits into `room`, from the slide at `from` on. A slide without an end stops in the middle. */
function part(slides: Slide[], from: number, room: number): { shown: Slide[]; more: boolean } {
  const shown: Slide[] = []
  for (const slide of slides.slice(from)) {
    if (room <= 0) return { shown, more: true }
    if (weight(slide) <= room) {
      shown.push(slide)
      room -= weight(slide)
      continue
    }
    room -= 5
    const blocks: Slide['blocks'] = []
    for (const block of slide.blocks) {
      if (blocks.length && room <= 0) break
      if ('rows' in block) {
        const rows: string[][] = []
        for (const row of block.rows) {
          if (rows.length && room <= 0) break
          rows.push(row)
          room -= weigh({ rows: [row] })
        }
        blocks.push({ rows })
      } else {
        blocks.push(block)
        room--
      }
    }
    return { shown: [...shown, { ...slide, blocks }], more: true }
  }
  return { shown, more: false }
}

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
  const [{ from, room }, draw] = useState({ from: 0, room: STEP })
  const { shown, more } = useMemo(() => part(slides, from, room), [slides, from, room])
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!more || !end.current) return
    // looks again after every step: a fast scroll can pass more than one
    const seen = new IntersectionObserver((e) => { if (e.some((x) => x.isIntersecting)) draw((d) => ({ ...d, room: d.room + STEP })) }, { root: box.current, rootMargin: '1200px' })
    seen.observe(end.current)
    return () => seen.disconnect()
  }, [more, shown])
  /** The way back to slides before the first one that is drawn. A jump from outside ends it. */
  const [back, goBack] = useState<{ after: Jump; to: Jump } | null>(null)
  const goal = back?.after === jump ? back.to : jump
  const { page } = goal
  /** Where a jump ended. At the end of the list its slide is not the one the position would name. */
  const landed = useRef(-1)
  const done = useRef<Jump | null>(null)
  useEffect(() => {
    const el = box.current
    const at = slides.findIndex((s) => s.n === page)
    if (!el || at < 0 || done.current === goal) return
    let first = at, before = 0
    while (first > 0 && before + weight(slides[first - 1]) <= NEAR) before += weight(slides[--first])
    const target = el.querySelector<HTMLElement>(`[data-page="${page}"]`)
    // without something below it, a slide cannot come to the top
    const ends = more && shown.at(-1)?.n === page && room < before + STEP
    if (!target || ends) return draw({ from: first, room: before + STEP })
    done.current = goal
    if (goal !== jump) el.focus({ preventScroll: true }) // its button may be gone
    el.scrollTop = target.offsetTop - el.offsetTop - 12
    landed.current = el.scrollTop
    onPage(slides[at].n)
  }, [jump, goal, page, slides, shown, more, room, onPage])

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
      {from > 0 && (
        <p className="sv-foot">
          <button type="button" className="btn btn--secondary btn--sm" onClick={() => goBack({ after: jump, to: { page: slides[from - 1].n, marked: false, seq: 0 } })}>{t('share.slides.earlier')}</button>
        </p>
      )}
      {shown.map((s) => <SlideCard key={s.n} slide={s} target={goal.marked && page === s.n} />)}
      {more ? <div ref={end} className="sv-end" aria-hidden /> : (
        <p className="sv-foot">
          {total > slides.length ? t('share.slides.cut', { shown: String(slides.length), total: String(total) }) : t('share.slides.onlyText')}
        </p>
      )}
    </div>
  )
}

const SlideCard = memo(function SlideCard({ slide, target }: { slide: Slide; target: boolean }) {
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
})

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
  const [head, ...rest] = rows.map((row) => row.length > COLUMNS ? [...row.slice(0, COLUMNS), '…'] : row)
  return (
    <div className="sv-table">
      <table>
        <thead><tr>{head?.map((c, i) => c ? <th key={i} scope="col">{c}</th> : <td key={i} />)}</tr></thead>
        <tbody>{rest.map((row, i) => <tr key={i}>{row.map((c, k) => <td key={k}>{c}</td>)}</tr>)}</tbody>
      </table>
    </div>
  )
}
