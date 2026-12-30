import { useEffect, useId, useRef, useState } from 'react'
import { ChevronDown, TriangleAlert } from 'lucide-react'
import type { ChatContextInfo, ChatMeterInfo } from '../api/types'
import { tokensShort } from '../lib/chatExport'
import { decimal, duration, integer } from '../lib/format'
import { meterLevel, meterPercent, meterShare } from '../lib/meter'
import { numberFormat, useT } from '../i18n'
import { ChatFill } from './ChatFill'
import { cx, usePresence } from './ui'

/** "19%" / "19 %": whole percent in the active language (may exceed 100). */
function percentText(n: number): string {
  return numberFormat({ style: 'percent', maximumFractionDigits: 0 }).format(n / 100)
}

/**
 * The chat meter in the chat header (2.1): how full Qwen's context is ("12k of 64k" with a bar,
 * a real `role="meter"`), and behind the chevron the speed and time of the answers. Fixed widths
 * and tabular numbers, so a new answer never moves the header. Near the limit the meter turns
 * amber, at the limit red, each with a warning icon and words (never colour alone).
 */
export function ChatMeter({ ctx, meter, chat = null, onCondense = null, asked = 0, quiet = false, never = false }: {
  ctx: ChatContextInfo | null | undefined
  meter: ChatMeterInfo
  /** The open chat: its parts are listed, and it can be condensed from here. */
  chat?: string | null
  onCondense?: (() => void) | null
  /** Counts up when the person asks for it in the menu: the details open. */
  asked?: number
  /** Only while the details are open or the chat is getting full: numbers help nobody before that. */
  quiet?: boolean
  /** No room for the warning either (phone): only while the details are open. */
  never?: boolean
}) {
  const t = useT()
  const [open, setOpen] = useState(false)
  const seen = useRef(asked)
  useEffect(() => {
    if (asked === seen.current) return
    seen.current = asked
    setOpen(true)
  }, [asked])
  const { mounted, closing } = usePresence(open, 120)
  const wrap = useRef<HTMLDivElement>(null)
  const pop = useRef<HTMLDivElement>(null)
  const button = useRef<HTMLButtonElement>(null)
  const popId = useId()
  const titleId = useId()

  useEffect(() => {
    if (!open) return
    requestAnimationFrame(() => pop.current?.focus())
    const onDown = (e: PointerEvent) => {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        setOpen(false)
        button.current?.focus()
      }
    }
    document.addEventListener('pointerdown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  if (!ctx || !(ctx.limit > 0)) return null
  const level = meterLevel(ctx)
  if (!mounted && (never || (quiet && level !== 'warn' && level !== 'full'))) return null
  const tokens = ctx.tokens ?? 0
  const about = ctx.estimated === true
  const used = tokensShort(tokens)
  const limit = tokensShort(ctx.limit)
  const percent = percentText(meterPercent(ctx))
  const vars = { used: integer(tokens), limit: integer(ctx.limit), percent }
  const state = level === 'full' ? ` ${t('chat.meter.stateFull')}` : level === 'warn' ? ` ${t('chat.meter.stateWarn')}` : ''
  const valueText = (about ? t('chat.meter.valueAbout', vars) : t('chat.meter.value', vars)) + state
  const last = meter.last
  const alert = level === 'warn' || level === 'full'

  return (
    <div className={cx('chat-meter', `chat-meter--${level}`)} ref={wrap}>
      {/* the visible meter is also a big click target for the details; keyboard uses the chevron */}
      <div
        className="chat-meter__value"
        role="meter"
        aria-label={t('chat.meter.label')}
        aria-valuemin={0}
        aria-valuemax={ctx.limit}
        aria-valuenow={Math.min(tokens, ctx.limit)}
        aria-valuetext={valueText}
        title={valueText}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="chat-meter__icon" aria-hidden>
          {alert && <TriangleAlert width={13} height={13} strokeWidth={2} />}
        </span>
        <span className="chat-meter__bar" aria-hidden>
          <i style={{ transform: `scaleX(${meterShare(ctx)})` }} />
        </span>
        <span className="chat-meter__text" aria-hidden>
          {about ? t('chat.meter.shortAbout', { used, limit }) : t('chat.meter.short', { used, limit })}
        </span>
      </div>
      <button
        ref={button}
        type="button"
        className="chat-meter__more"
        aria-label={t('chat.meter.details')}
        title={t('chat.meter.details')}
        aria-expanded={open}
        aria-controls={popId}
        onClick={() => setOpen((o) => !o)}
      >
        <ChevronDown width={14} height={14} aria-hidden />
      </button>
      {mounted && (
        <div
          ref={pop}
          id={popId}
          className="pop chat-meter__pop"
          role="dialog"
          aria-labelledby={titleId}
          tabIndex={-1}
          data-closing={closing || undefined}
        >
          <p className="pop__title" id={titleId}>
            {t('chat.meter.dialog')}
          </p>
          <span className="chat-meter__pop-bar" aria-hidden>
            <i style={{ transform: `scaleX(${meterShare(ctx)})` }} />
          </span>
          <dl className="chat-meter__facts">
            <div>
              <dt>{t('chat.meter.context')}</dt>
              <dd>{about ? t('chat.meter.contextAbout', vars) : t('chat.meter.contextValue', vars)}</dd>
            </div>
            {last && (
              <>
                <div>
                  <dt>{t('chat.meter.speed')}</dt>
                  <dd>{t('chat.meter.speedValue', { tps: decimal(last.tokens_per_second), tokens: integer(last.tokens) })}</dd>
                </div>
                <div>
                  <dt>{t('chat.meter.answerTime')}</dt>
                  <dd>
                    {last.thinking_seconds
                      ? t('chat.meter.answerThinking', { time: duration(last.seconds), thinking: duration(last.thinking_seconds) })
                      : duration(last.seconds)}
                  </dd>
                </div>
                {last.first_token_seconds != null && (
                  <div>
                    <dt>{t('chat.meter.firstToken')}</dt>
                    <dd>{duration(last.first_token_seconds)}</dd>
                  </div>
                )}
                <div>
                  <dt>{t('chat.meter.total')}</dt>
                  <dd>{t('chat.meter.totalValue', { count: meter.answers, time: duration(meter.total_seconds) })}</dd>
                </div>
              </>
            )}
          </dl>
          {!last && <p className="pop__note">{t('chat.meter.none')}</p>}
          {chat && <ChatFill chat={chat} onCondense={onCondense && (() => { setOpen(false); onCondense() })} />}
          {alert && !ctx.condenses && (
            <p className={cx('chat-meter__note', level === 'full' && 'is-full')}>
              <TriangleAlert width={14} height={14} aria-hidden className="chat-meter__note-icon" />
              {level === 'full' ? t('chat.meter.fullNote') : t('chat.meter.warnNote')}
            </p>
          )}
        </div>
      )}
    </div>
  )
}
