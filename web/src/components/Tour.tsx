import { useCallback, useEffect, useEffectEvent, useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Check, X } from 'lucide-react'
import { api } from '../api/client'
import { TOUR, findTarget, look, place, rememberTour, tourSeen, type Box, type TourWorld } from '../lib/tour'
import { openMore } from '../state/more'
import { openModelsPage } from '../state/models'
import { useStudio } from '../state/studio'
import { useT } from '../i18n'
import { modalOpen } from './Controls'
import { useLanguageNotice } from './FirstLanguage'
import { useShortcutText } from './ShortcutKeys'
import { COARSE_QUERY, IconButton, useAnnounce, useMediaQuery } from './ui'
import './tour.css'

const TICK = 250
/** So long the card says "Done" before the next step. */
const PRAISE = 1100

interface View {
  box: Box | null
  world: TourWorld
  /** The control stands in the menu of a narrow window. */
  viaMenu: boolean
  /** A dialog of Studio is open: the tour waits behind it. */
  covered: boolean
}

const press = (selector: string) => findTarget([selector])?.click()

/** Brings the chat back on screen: over the switch, so that the open chat stays open. */
function toChat() {
  if (findTarget(['#composer-input'])) return
  press('.app.drawer-open .scrim')
  const link = findTarget(['.mode-switch__opt[href="/chat"]', '.tabbar .tab:nth-child(1)'])
  if (link) return link.click()
  window.history.pushState(null, '', '/chat')
  window.dispatchEvent(new PopStateEvent('popstate'))
}

/**
 * The tour: a card beside the real control, never in front of the page. Everything stays usable, and a
 * step is over as soon as the person has done it, or with "Next".
 */
export function Tour({ onEnd }: { onEnd: () => void }) {
  const t = useT()
  const keys = useShortcutText()
  const { status, jobs } = useStudio()
  const touch = useMediaQuery(COARSE_QUERY)
  const [at, setAt] = useState(0)
  const [view, setView] = useState<View | null>(null)
  const [praise, setPraise] = useState(false)
  const start = useRef<TourWorld | null>(null)
  const last = useRef<TourWorld | null>(null)
  const card = useRef<HTMLElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const [size, setSize] = useState({ width: 340, height: 200 })
  const titleId = useId()
  const step = TOUR.at(at)
  const over = at >= TOUR.length

  const tick = useEffectEvent(() => {
    const world = look(jobs.length)
    const target = step ? findTarget(step.targets()) : null
    const rect = target?.getBoundingClientRect()
    const next: View = {
      box: rect ? { left: Math.round(rect.left), top: Math.round(rect.top), width: Math.round(rect.width), height: Math.round(rect.height) } : null,
      world,
      viaMenu: !!target?.classList.contains('pane-head__menu'),
      covered: document.querySelector('dialog[open]') !== null,
    }
    setView((old) => (JSON.stringify(old) === JSON.stringify(next) ? old : next))
    // started from the settings: the questions of the chat behind them are none that were asked now
    if (step?.page === 'chat' && !start.current && !world.chat) return
    start.current ??= world
    if (step && !praise && step.done(world, start.current, last.current ?? world)) setPraise(true)
    last.current = world
  })

  useEffect(() => {
    if (step?.page === 'chat') toChat()
    start.current = null
    last.current = null
    tick()
    const timer = window.setInterval(() => tick(), TICK)
    const now = () => tick()
    window.addEventListener('resize', now)
    window.addEventListener('scroll', now, true)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('resize', now)
      window.removeEventListener('scroll', now, true)
    }
  }, [step])

  // the control of this step scrolls into sight once; "Remember" shows only while the pointer is on it
  useEffect(() => {
    document.documentElement.dataset.tourStep = step?.id ?? ''
    if (step) findTarget(step.targets())?.scrollIntoView?.({ block: 'nearest' })
    return () => { delete document.documentElement.dataset.tourStep }
  }, [step])

  useEffect(() => {
    if (!praise) return
    const timer = window.setTimeout(() => { setPraise(false); setAt((n) => n + 1) }, PRAISE)
    return () => window.clearTimeout(timer)
  }, [praise])

  useLayoutEffect(() => {
    const el = card.current
    if (el && (el.offsetHeight !== size.height || el.offsetWidth !== size.width)) setSize({ width: el.offsetWidth, height: el.offsetHeight })
  }, [at, praise, view, size])

  // the person has started the tour: its first card gets the focus. Later cards only speak up (role="status").
  const visible = !!view && !view.covered
  const greeted = useRef(false)
  useEffect(() => {
    if (!visible || greeted.current) return
    greeted.current = true
    heading.current?.focus({ preventScroll: true })
  }, [visible])

  const end = useCallback(() => {
    const inside = card.current?.contains(document.activeElement)
    onEnd()
    if (inside) findTarget(['#composer-input', '#image-prompt', '.settings .pane-head__title'])?.focus({ preventScroll: true })
  }, [onEnd])
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.defaultPrevented || document.querySelector('dialog[open], [role="menu"]')) return
      e.preventDefault()
      end()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [end])

  if (!view || view.covered) return null
  const world = view.world
  const go = (n: number) => { setPraise(false); setAt(n) }

  let title: string, text: string, models = false
  if (!step) {
    title = t('appMore.tour.overTitle')
    const palette = keys('app.palette')
    text = touch || !palette ? t('appMore.tour.overTouch') : t('appMore.tour.overText', { palette })
  } else {
    title = t(`appMore.tour.step.${step.id}.title`)
    text = t(`appMore.tour.step.${step.id}.text`)
    if (step.id === 'ask' && status?.features?.chat.available === false) {
      models = true
      text = t('appMore.tour.step.ask.none')
    } else if (step.id === 'image' && status?.features && !status.features.images.available) {
      models = status.features.images.supported
      text = t(models ? 'appMore.tour.step.image.none' : 'appMore.tour.step.image.never')
    } else if (step.id === 'image' && world.imagePage) text = t('appMore.tour.step.image.order')
    else if (step.id === 'note' && world.noteCard) text = t('appMore.tour.step.note.save')
    else if (step.id === 'note' && !world.asked) text = t('appMore.tour.step.note.write')
  }
  const spot = place(view.box, size, { width: window.innerWidth, height: window.innerHeight })

  return createPortal(
    <>
      {view.box && (
        <div className="tour-ring" data-done={praise || undefined} aria-hidden
          style={{ left: view.box.left - 5, top: view.box.top - 5, width: view.box.width + 10, height: view.box.height + 10 }} />
      )}
      <section ref={card} className="tour-card" aria-labelledby={titleId} style={spot}>
        <header>
          <p className="tour-card__count">{step ? t('appMore.tour.count', { n: at + 1, of: TOUR.length }) : t('appMore.tour.name')}</p>
          <IconButton label={t('appMore.tour.leave')} size="sm" onClick={end}><X width={15} height={15} aria-hidden /></IconButton>
        </header>
        <h2 id={titleId} ref={heading} tabIndex={-1}>{title}</h2>
        <div role="status">
          <span className="sr-only">{title}. </span>
          {view.viaMenu && !praise && <p>{t('appMore.tour.menu')}</p>}
          <p>{praise ? <><Check width={15} height={15} aria-hidden /> {t('appMore.tour.done')}</> : text}</p>
        </div>
        <footer>
          {models ? (
            <button type="button" className="btn btn--secondary btn--sm" onClick={() => { end(); openModelsPage(step?.id === 'image' ? 'image' : 'chat') }}>{t('models.page.title')}</button>
          ) : step && view.box && (
            <button type="button" className="btn btn--ghost btn--sm" onClick={() => findTarget(step.targets())?.focus()}>{t('appMore.tour.focus')}</button>
          )}
          <span className="tour-card__steps">
            {at > 0 && !over && <button type="button" className="btn btn--ghost btn--sm" onClick={() => go(at - 1)}>{t('appMore.tour.back')}</button>}
            <button type="button" className="btn btn--primary btn--sm" onClick={() => (over ? end() : go(at + 1))}>
              {t(over ? 'appMore.tour.close' : 'appMore.tour.next')}
            </button>
          </span>
        </footer>
      </section>
    </>,
    document.body,
  )
}

/** Once, in an empty Studio with a chat model: the offer to show around. It covers nothing and takes no focus. */
export function TourOffer() {
  const t = useT()
  const announce = useAnnounce()
  const { status, connection } = useStudio()
  const language = useLanguageNotice()
  const [open, setOpen] = useState(false)
  const ready = connection !== 'offline' && !!status?.models && !status.models.needs_setup
  useEffect(() => {
    if (!ready || open || tourSeen()) return
    let timer = 0
    let gone = false
    const offer = () => {
      if (gone) return
      // the welcome screen or another dialog is still open
      if (modalOpen() || document.querySelector('dialog[open]')) timer = window.setTimeout(offer, 1000)
      else {
        setOpen(true)
        announce(t('appMore.tour.offer'))
      }
    }
    timer = window.setTimeout(() => {
      api.chats().then((chats) => {
        if (gone) return
        // whoever has chats already knows the way: palette, settings and the shortcuts still have the tour
        if (chats.length) rememberTour()
        else offer()
      }).catch(() => undefined)
    }, 1200)
    return () => {
      gone = true
      window.clearTimeout(timer)
    }
  }, [ready, open, announce, t])
  const { keep } = language
  const close = useCallback(() => {
    rememberTour()
    keep()
    setOpen(false)
  }, [keep])
  // whoever starts to write has found the most important place: the offer gets out of the way
  useEffect(() => {
    if (!open) return
    const on = (e: Event) => {
      if (e.target instanceof HTMLTextAreaElement && e.target.value) close()
    }
    document.addEventListener('input', on)
    return () => document.removeEventListener('input', on)
  }, [open, close])
  if (!open) return null
  return createPortal(
    <section className="tour-card tour-card--offer" aria-label={t('appMore.tour.name')}>
      <p>{t('appMore.tour.offer')}</p>
      {language.text && <><p>{language.text}</p><p>{language.button}</p></>}
      <footer>
        <button type="button" className="btn btn--ghost btn--sm" onClick={close}>{t('appMore.tour.no')}</button>
        <button type="button" className="btn btn--primary btn--sm" onClick={() => { close(); openMore('tour') }}>{t('appMore.tour.start')}</button>
      </footer>
    </section>,
    document.body,
  )
}
