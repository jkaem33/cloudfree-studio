import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { ArrowRight, Check, ChevronDown, ChevronLeft, ChevronRight, FoldVertical, ScrollText, Square } from 'lucide-react'
import type { NoteChoice } from '../api/sources'
import type { ChatContextInfo, Note } from '../api/types'
import { pagesIn } from '../lib/amount'
import { integer } from '../lib/format'
import { meterLevel, type MeterLevel } from '../lib/meter'
import { useUnsaved } from '../lib/unsaved'
import { getLocale, useT } from '../i18n'
import { ErrorNote, Spinner, cx, usePresence } from './ui'

/* ---------- small menu (header ⋯, composer chips) ---------- */

export interface MenuEntry {
  key: string
  label: ReactNode
  /** What it is called without the menu around it, in the command search ("Archive chat"). */
  name?: string
  icon?: ReactNode
  onSelect: () => void
  /** Radio items (answer style, persona): checked shows a tick. */
  checked?: boolean
  danger?: boolean
  disabled?: boolean
  /** Hairline above this item. */
  separated?: boolean
  hint?: ReactNode
  /** Not an item: the name of the group that follows. */
  heading?: boolean
  /** Opens these in the same menu, with a way back; `onSelect` is then `NOTHING`. */
  items?: MenuEntry[]
}

/** What `el` scrolls in. */
export function scrollArea(el: Element): Element {
  for (let box = el.parentElement; box; box = box.parentElement) {
    if (/auto|scroll/.test(getComputedStyle(box).overflowY)) return box
  }
  return el.ownerDocument.documentElement
}

export const NOTHING = () => {}
const BACK = '\u0000back'

/**
 * A trigger with a menu that opens from it (down-right in the header, upward from the
 * composer). Arrow keys move, Escape closes and returns focus, a click outside closes.
 * An item with `items` shows them in its place, with a way back (also ArrowRight, ArrowLeft and Escape).
 * `multi`: checkbox items toggle without closing the menu (several picks in one go).
 */
export function MenuButton({
  label,
  className,
  children,
  items: all,
  placement = 'down',
  title,
  disabled,
  multi,
  float,
  onOpen,
}: {
  label: string
  className: string
  children: ReactNode
  items: MenuEntry[]
  placement?: 'down' | 'up'
  title?: string
  disabled?: boolean
  /** Checked items are independent switches (menuitemcheckbox), not one choice of many. */
  multi?: boolean
  /** In the browser's top layer: for a trigger inside a list that scrolls and would cut the menu off. It opens towards the inside of the list. */
  float?: boolean
  /** The menu is shown now: a moment to bring its items up to date. */
  onOpen?: () => void
}) {
  const [open, setOpen] = useState(false)
  const { mounted, closing } = usePresence(open, 120)
  const wrap = useRef<HTMLDivElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const menuId = useId()
  /** Key of the item whose own items are shown. */
  const [page, setPage] = useState<string | null>(null)
  const group = all.find((i) => i.key === page && i.items)
  const items: MenuEntry[] = group ? [{ key: BACK, onSelect: NOTHING, label: group.label, icon: <ChevronLeft width={15} height={15} strokeWidth={1.75} aria-hidden /> }, ...group.items!] : all
  /** Its longest group next to this page, in rows: that one needs room as well. */
  const longest = Math.max(1, ...all.map((i) => ((i.items?.length ?? -1) + 1) / all.length))
  const radio = items.some((i) => i.checked !== undefined)
  const back = useRef<(() => void) | null>(null)
  back.current = group ? () => goTo(null, group.key) : null
  /** The side with room: the wanted one, unless the menu does not fit there and the other has more. */
  const [side, setSide] = useState(placement)
  /** A floating menu goes to the right of its trigger. */
  const rightwards = useRef(false)
  const opened = useRef(onOpen)
  opened.current = onOpen
  useEffect(() => { if (open) opened.current?.() }, [open])
  const goTo = (next: string | null, focus?: string) => {
    setPage(next)
    requestAnimationFrame(() => {
      const list = [...(menu.current?.querySelectorAll<HTMLButtonElement>('[role^="menuitem"]:not(:disabled)') ?? [])]
      ;(focus ? list.find((b) => b.dataset.key === focus) : list[1] ?? list[0])?.focus()
    })
  }

  useEffect(() => {
    const t = trigger.current
    if (!open || !t) return
    // a tool of the workspace can stand in a window of its own
    const doc = t.ownerDocument
    setPage(null)
    requestAnimationFrame(() => {
      const items = [...(menu.current?.querySelectorAll<HTMLButtonElement>('[role^="menuitem"]:not(:disabled)') ?? [])]
      const checked = items.find((b) => b.getAttribute('aria-checked') === 'true')
      ;((multi ? undefined : checked) ?? items[0])?.focus()
    })
    const onDown = (e: PointerEvent) => {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        // preventDefault too: inside a modal <dialog> (viewer) Esc would otherwise also close it
        e.preventDefault()
        e.stopPropagation()
        if (back.current) return back.current()
        setOpen(false)
        trigger.current?.focus()
        return
      }
      if (e.key === 'ArrowLeft' && back.current) {
        e.preventDefault()
        return back.current()
      }
      const at = doc.activeElement as HTMLButtonElement | null
      const inside = !!menu.current?.contains(at)
      if (e.key === 'ArrowRight' && inside && at?.getAttribute('aria-haspopup') === 'menu') {
        e.preventDefault()
        at.click()
        return
      }
      if (e.key === 'Tab') {
        // back to the trigger first: the browser then continues Tab / Shift+Tab from there,
        // instead of from a menu item that is about to disappear (focus would fall to <body>)
        trigger.current?.focus()
        setOpen(false)
        return
      }
      // typeahead: a letter jumps to the next item whose label starts with it
      if (e.key.length === 1 && e.key !== ' ' && !e.metaKey && !e.ctrlKey && !e.altKey && inside) {
        const list = [...(menu.current?.querySelectorAll<HTMLButtonElement>('[role^="menuitem"]:not(:disabled)') ?? [])]
        const i = list.indexOf(at!)
        const locale = getLocale()
        const k = e.key.toLocaleLowerCase(locale)
        const hit = [...list.slice(i + 1), ...list.slice(0, i + 1)].find((b) =>
          (b.querySelector('.menu__label')?.textContent ?? '').trim().toLocaleLowerCase(locale).startsWith(k),
        )
        if (hit) {
          e.preventDefault()
          hit.focus()
        }
        return
      }
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Home' || e.key === 'End') {
        const list = [...(menu.current?.querySelectorAll<HTMLButtonElement>('[role^="menuitem"]:not(:disabled)') ?? [])]
        if (!list.length) return
        e.preventDefault()
        const i = list.indexOf(at!)
        const next =
          e.key === 'Home'
            ? 0
            : e.key === 'End'
              ? list.length - 1
              : (i + (e.key === 'ArrowDown' ? 1 : list.length - 1)) % list.length
        list[next]?.focus()
      }
    }
    // a floating menu does not move along with its trigger
    const onScroll = (e: Event) => { if ((e.target as Node).contains(t)) setOpen(false) }
    doc.addEventListener('pointerdown', onDown)
    doc.addEventListener('keydown', onKey, true)
    if (float) doc.addEventListener('scroll', onScroll, true)
    return () => {
      doc.removeEventListener('pointerdown', onDown)
      doc.removeEventListener('keydown', onKey, true)
      doc.removeEventListener('scroll', onScroll, true)
    }
  }, [open, multi, float])

  // keep the menu inside the window: choose its side, shift it sideways, cap its height to the room there
  useLayoutEffect(() => {
    const el = menu.current
    const t = trigger.current
    if (!mounted || !el || !t) return
    const view = t.ownerDocument.defaultView ?? window
    if (float && !el.matches(':popover-open')) el.showPopover?.()
    el.style.translate = ''
    el.style.maxHeight = ''
    const pad = 8
    const tr = t.getBoundingClientRect()
    const above = tr.top - 6 - pad
    const below = view.innerHeight - tr.bottom - 6 - pad
    const wanted = placement === 'up' ? above : below
    const other = placement === 'up' ? below : above
    const height = el.scrollHeight * longest
    const fits = !height || height + 2 <= wanted || other <= wanted
    const next = fits ? placement : placement === 'up' ? 'down' : 'up'
    // a group opens where the menu stands: it never jumps to the other side
    if (page === null && next !== side) {
      setSide(next)
      return
    }
    if (float) {
      if (page === null) rightwards.current = tr.right - el.offsetWidth < scrollArea(t).getBoundingClientRect().left + pad
      el.style.left = rightwards.current ? `${tr.left}px` : ''
      el.style.right = rightwards.current ? '' : `${Math.max(pad, view.innerWidth - tr.right)}px`
      el.style.transformOrigin = `${side === 'up' ? 'bottom' : 'top'} ${rightwards.current ? 'left' : 'right'}`
      el.style.top = side === 'up' ? '' : `${tr.bottom + 4}px`
      el.style.bottom = side === 'up' ? `${view.innerHeight - tr.top + 4}px` : ''
    }
    const r = el.getBoundingClientRect()
    let dx = 0
    if (r.right > view.innerWidth - pad) dx = view.innerWidth - pad - r.right
    if (r.left + dx < pad) dx = pad - r.left
    if (dx) el.style.translate = `${Math.round(dx)}px 0`
    el.style.maxHeight = `${Math.max(120, Math.floor(side === 'up' ? above : below))}px`
  }, [mounted, placement, side, page, float, longest])

  return (
    <div className="menu-anchor" ref={wrap}>
      <button
        ref={trigger}
        type="button"
        className={className}
        aria-label={label}
        title={title ?? label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        disabled={disabled}
        onClick={() => setOpen((o) => !o)}
        onKeyDown={(e) => {
          if (!open && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) {
            e.preventDefault()
            setOpen(true)
          }
        }}
      >
        {children}
      </button>
      {mounted && (
        <div
          ref={menu}
          id={menuId}
          role="menu"
          aria-label={label}
          popover={float ? 'manual' : undefined}
          className={cx('pop menu', float ? cx('menu--float menu--roomy', side === 'up' && 'menu--up') : cx('menu--anchored', side === 'up' ? 'menu--above menu--up' : 'menu--below', placement === 'up' && 'menu--start'))}
          data-closing={closing || undefined}
        >
          {items.map((it, i) => it.heading ? (
            <div key={it.key} role="separator" aria-label={String(it.label)} className="menu__heading">{it.label}</div>
          ) : (
            <button
              key={it.key}
              type="button"
              tabIndex={-1}
              data-key={it.key}
              aria-haspopup={it.items ? 'menu' : undefined}
              role={radio && it.checked !== undefined ? (multi ? 'menuitemcheckbox' : 'menuitemradio') : 'menuitem'}
              aria-checked={it.checked !== undefined ? it.checked : undefined}
              aria-labelledby={`${menuId}-${i}-l`}
              aria-describedby={it.hint ? `${menuId}-${i}-h` : undefined}
              className={cx('menu__item', it.danger && 'menu__item--danger', it.separated && 'menu__item--sep', it.key === BACK && 'menu__item--back')}
              disabled={it.disabled}
              onClick={() => {
                if (it.key === BACK) return back.current?.()
                if (it.items) return goTo(it.key)
                // independent switches: stay open for the next pick, focus stays on this item
                if (multi && it.checked !== undefined) {
                  it.onSelect()
                  return
                }
                setOpen(false)
                trigger.current?.focus()
                it.onSelect()
              }}
            >
              {it.checked !== undefined ? (
                <span className="menu__tick" aria-hidden>
                  {it.checked && <Check width={14} height={14} strokeWidth={2} />}
                </span>
              ) : (
                it.icon
              )}
              {/* label first: if both do not fit in one line, the hint moves below, the label is never cut */}
              <span className="menu__text">
                <span className="menu__label" id={`${menuId}-${i}-l`}>
                  {it.label}
                </span>
                {it.hint && (
                  <span className="menu__hint" id={`${menuId}-${i}-h`}>
                    {it.hint}
                  </span>
                )}
              </span>
              {it.items && <ChevronRight width={14} height={14} strokeWidth={1.75} aria-hidden className="menu__into" />}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

/** Chip in the composer bar that opens a menu upward (thinking, answer style, persona). */
export function ChipMenu({
  icon,
  text,
  tight,
  label,
  items,
  on,
  disabled,
  className,
}: {
  icon: ReactNode
  text: string
  /** Shorter text for a bar that would overflow; a chip without one folds or keeps its text. */
  tight?: string
  label: string
  items: MenuEntry[]
  on?: boolean
  disabled?: boolean
  className?: string
}) {
  // the name holds the words on the chip, so that "click Answer style" works by voice
  const name = label.toLowerCase().includes(text.toLowerCase()) ? label : `${label}: ${text}`
  return (
    <MenuButton label={name} title={label} className={cx('chip chip--menu', on && 'is-on', className)} items={items} placement="up" disabled={disabled}>
      {icon}
      <span className={cx('chip-label', tight && 'chip-label--roomy')}>{text}</span>
      {tight && <span className="chip-label chip-label--tight">{tight}</span>}
      <ChevronDown width={13} height={13} aria-hidden className="chip__chev" />
    </MenuButton>
  )
}

/* ---------- context level (the meter itself is ChatMeter.tsx) ---------- */

export function contextLevel(ctx: ChatContextInfo | null | undefined): MeterLevel {
  return meterLevel(ctx)
}

/** Tokens from which a chat noticeably adds to the memory in use (about a third of the full context). */
const LONG_FOR_SHORT_MEMORY = 24_000

/** Above the composer once a chat gets long: suggest "Summarize and continue in a new chat". */
export function LongChatNote({
  ctx,
  onSummarize,
  onCondense = null,
  disabled,
  memoryShort = false,
}: {
  ctx: ChatContextInfo
  onSummarize: () => void
  /** Makes room in this chat itself; null: not now. */
  onCondense?: (() => void) | null
  disabled: boolean
  /** The computer is really out of memory (pressure critical): say so, but never block the chat. */
  memoryShort?: boolean
}) {
  const t = useT()
  const level = contextLevel(ctx)
  const lowMemory = memoryShort && level !== 'full' && (ctx.tokens ?? 0) >= LONG_FOR_SHORT_MEMORY
  if (level !== 'warn' && level !== 'full' && !lowMemory) return null
  const vars = { used: integer(pagesIn(ctx.tokens ?? 0)), limit: integer(pagesIn(ctx.limit)) }
  return (
    // no live region: the text changes after every answer; ChatView announces level changes once
    <div className={cx('long-note', level === 'full' && 'is-full')}>
      <span className="long-note__text">
        {ctx.condenses && !lowMemory
          ? t(level === 'full' ? 'flow.condense.fullAuto' : 'flow.condense.longAuto', vars)
          : level === 'full'
          ? t('chat.context.longFull', vars)
          : lowMemory
            ? t('chat.context.lowMemory', vars)
            : t('chat.context.longWarn', vars)}
      </span>
      <span className="long-note__actions">
        {onCondense && (
          <button type="button" className="btn btn--secondary btn--xs" onClick={onCondense}>
            <FoldVertical width={13} height={13} aria-hidden />
            {t('flow.condense.menu')}
          </button>
        )}
        <button type="button" className={cx('btn btn--xs', onCondense ? 'btn--ghost' : 'btn--secondary')} onClick={onSummarize} disabled={disabled}>
          <ScrollText width={13} height={13} aria-hidden />
          {onCondense ? t('flow.condense.newChat') : t('chat.menu.summarize')}
        </button>
      </span>
    </div>
  )
}

/** While Qwen writes the summary (and when that failed). */
export function SummaryProgress({
  text,
  running,
  error,
  onCancel,
  onRetry,
}: {
  text: string
  running: boolean
  error: string | null
  onCancel: () => void
  onRetry: () => void
}) {
  const t = useT()
  const box = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const el = box.current
    if (el && running) el.scrollTop = el.scrollHeight
  }, [text, running])
  return (
    <section className="helper-card summary-card" aria-label={t('chat.summary.region')}>
      <div className="helper-card__head">
        <ScrollText width={15} height={15} aria-hidden className="helper-card__icon" />
        <span className="helper-card__title">{t('chat.menu.summarize')}</span>
      </div>
      {error ? (
        <ErrorNote onRetry={onRetry}>{error}</ErrorNote>
      ) : (
        <div className={cx('helper-card__text', running && 'is-streaming')} ref={box} aria-live="off">
          {text || (
            <span className="helper-card__status" role="status">
              <Spinner size={13} /> {t('chat.summary.running')}
            </span>
          )}
        </div>
      )}
      <div className="helper-card__actions">
        {running ? (
          <>
            <span className="summary-card__note">{t('chat.summary.after')}</span>
            <button type="button" className="btn btn--secondary btn--xs" onClick={onCancel}>
              <Square width={10} height={10} fill="currentColor" aria-hidden />
              {t('common.action.cancel')}
            </button>
          </>
        ) : (
          <button type="button" className="btn btn--ghost btn--sm" onClick={onCancel}>
            {t('common.action.close')}
          </button>
        )}
      </div>
    </section>
  )
}

/** Top of a chat that continues another one: where it came from and the summary Qwen got. */
export function ContinuedFrom({ title, summary, onOpen }: { title: string; summary: string; onOpen: () => void }) {
  const t = useT()
  const [open, setOpen] = useState(false)
  const id = useId()
  return (
    <div className="carry">
      <div className="carry__head">
        <button type="button" className="think__toggle" aria-expanded={open} aria-controls={id} onClick={() => setOpen((v) => !v)}>
          <ChevronRight width={14} height={14} aria-hidden className="think__chev" />
          <span>{t('chat.continued.from', { title })}</span>
        </button>
        <button type="button" className="link-btn carry__open" onClick={onOpen}>
          {t('chat.continued.openOld')}
        </button>
      </div>
      {open && (
        <div id={id} className="think__text carry__text">
          {summary}
        </div>
      )}
    </div>
  )
}

/** End of a chat that was continued elsewhere. */
export function ContinuedIn({ title, onOpen }: { title: string; onOpen: () => void }) {
  const t = useT()
  return (
    <div className="carry carry--end">
      <span className="carry__label">{t('chat.continued.in', { title: title || t('chat.continued.fallbackTitle') })}</span>
      <button type="button" className="btn btn--secondary btn--xs" onClick={onOpen}>
        {t('common.action.open')}
        <ArrowRight width={13} height={13} aria-hidden />
      </button>
    </div>
  )
}

/* ---------- "Remember this" (a note from a chat) ---------- */

export function NoteSuggest({
  initial,
  onSave,
  onDismiss,
  focus = false,
  title,
  hint,
  children,
  place = null,
  question,
}: {
  initial: string
  /** Gives back the notes to decide about first, if there are any. */
  onSave: (text: string, choice: NoteChoice) => Promise<Note[] | void>
  onDismiss: () => void
  /** Opened by the user (bookmark): focus the field with the draft selected, ready to edit. */
  focus?: boolean
  /** Instead of the usual words (Notes.tsx). */
  title?: string
  hint?: string
  children?: ReactNode
  /** Where the note will count: a question that was asked for another place is over. */
  place?: string | null
  /** What to ask about those notes; `save` answers. It goes away when the text changes. */
  question?: (known: Note[], busy: boolean, save: (choice: NoteChoice) => void) => ReactNode
}) {
  const t = useT()
  const [text, setText] = useState(initial)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [known, setKnown] = useState<Note[] | null>(null)
  const id = useId()
  const save = async (choice: NoteChoice) => {
    if (!text.trim()) return
    setBusy(true)
    setError(null)
    try {
      setKnown((await onSave(text.trim(), choice)) ?? null)
    } catch (err) {
      setError(err instanceof Error ? err.message : t('chat.note.failed'))
    } finally {
      setBusy(false)
    }
  }
  const inputRef = useRef<HTMLTextAreaElement>(null)
  useEffect(() => setText(initial), [initial])
  useEffect(() => setKnown(null), [place])
  useUnsaved(text !== initial)
  useEffect(() => {
    if (!focus) return
    const el = inputRef.current
    if (el) {
      el.focus()
      el.select()
    }
  }, [focus, initial])
  return (
    <form
      className="note-suggest"
      aria-labelledby={`${id}-t`}
      onSubmit={(e) => {
        e.preventDefault()
        void save({ ask: true })
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.preventDefault()
          e.stopPropagation()
          onDismiss()
        }
      }}
    >
      <p className="note-suggest__title" id={`${id}-t`}>
        {title ?? t('chat.note.title')}
      </p>
      {!known && <p className="note-suggest__hint">{hint ?? t('chat.note.hint')}</p>}
      {children}
      <div className="note-suggest__row">
        {/* as high as its text: the click on Save confirms every word */}
        <div className="note-suggest__text" data-text={text}>
          <textarea
            ref={inputRef}
            className="input"
            aria-label={t('chat.note.field')}
            rows={1}
            value={text}
            maxLength={500}
            onChange={(e) => {
              setText(e.target.value)
              setKnown(null)
            }}
            onKeyDown={(e) => {
              if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing) return
              e.preventDefault()
              e.currentTarget.form?.requestSubmit()
            }}
          />
        </div>
        <button type="button" className="btn btn--ghost btn--sm" onClick={onDismiss}>
          {t('chat.note.dismiss')}
        </button>
        {!known && (
          <button type="submit" className="btn btn--primary btn--sm" disabled={busy || !text.trim()}>
            {busy && <Spinner size={13} />}
            {t('chat.note.save')}
          </button>
        )}
      </div>
      {known && question?.(known, busy, (choice) => void save(choice))}
      {error && <ErrorNote>{error}</ErrorNote>}
    </form>
  )
}
