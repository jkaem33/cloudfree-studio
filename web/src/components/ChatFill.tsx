import { useEffect, useState } from 'react'
import { ChevronRight, FoldVertical } from 'lucide-react'
import { flowApi, type ChatFill as Fill } from '../api/flow'
import { PAGE_TOKENS, pagesIn } from '../lib/amount'
import { errorText } from '../state/studio'
import { numberFormat, useT } from '../i18n'
import { Spinner } from './ui'
import './chat-flow.css'

/** In the chat meter: which part takes how much room. */
export function ChatFill({ chat, onCondense }: { chat: string; /** null: not now */ onCondense: (() => void) | null }) {
  const t = useT()
  const [fill, setFill] = useState<Fill | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    flowApi.fill(chat).then((f) => live && setFill(f), (err) => live && setError(errorText(err)))
    return () => { live = false }
  }, [chat])
  if (error) return <p className="pop__note">{t('flow.fill.failed', { error })}</p>
  if (!fill) return <p className="pop__note fill__wait" role="status"><Spinner size={12} /> {t('flow.fill.loading')}</p>
  const all = Math.max(1, fill.parts.reduce((sum, p) => sum + p.tokens, 0))
  const percent = numberFormat({ style: 'percent', maximumFractionDigits: 0 })
  const share = (tokens: number) => (tokens > 0 && tokens < all / 100 ? `< ${percent.format(0.01)}` : percent.format(tokens / all))
  return (
    <section className="fill" aria-label={t('flow.fill.title')}>
      <h3 className="fill__title">{t('flow.fill.title')}</h3>
      <ul className="fill__list">
        {fill.parts.map((p) => {
          const line = (
            <>
              <span className="fill__name">{t(`flow.fill.part.${p.key}`)}{(p.count ?? 0) > 1 && <span className="fill__count"> ({p.count})</span>}</span>
              <span className="fill__tokens">{share(p.tokens)}</span>
              <span className="fill__bar" aria-hidden><i style={{ transform: `scaleX(${Math.max(0.01, p.tokens / all)})` }} /></span>
            </>
          )
          return (
            <li key={p.key}>
              {p.items?.length ? (
                <details>
                  <summary className="fill__row"><ChevronRight width={12} height={12} aria-hidden className="fill__chev" />{line}</summary>
                  <ul className="fill__items">
                    {p.items.map((it, i) => <li key={i}><span>{it.name}</span><span>{share(it.tokens)}</span></li>)}
                  </ul>
                </details>
              ) : <div className="fill__row">{line}</div>}
            </li>
          )
        })}
        <li><div className="fill__row fill__row--free"><span className="fill__name">{t('flow.fill.free')}</span><span className="fill__tokens">{fill.free < PAGE_TOKENS ? t('flow.fill.noPage') : t('flow.fill.freePages', { count: pagesIn(fill.free) })}</span></div></li>
      </ul>
      <p className="pop__note">{t('flow.fill.estimate')}</p>
      {onCondense && fill.can_condense && (
        <button type="button" className="btn btn--secondary btn--sm" onClick={onCondense}>
          <FoldVertical width={14} height={14} strokeWidth={1.75} aria-hidden />
          {t('flow.fill.condense')}
        </button>
      )}
    </section>
  )
}
