import { formatNumber, useT } from '../i18n'
import { downloadText } from '../lib/chatExport'
import type { StepRequest, StepResult } from '../lib/step'
import { Speech } from './Speech'

/** One result below the workspace. */
export interface Card extends StepResult {
  label: string
  /** The model in a comparison: each gets a column of its own. */
  group?: string
  /** What the text is about, e.g. the task an agent gave itself. */
  task?: string
  note?: string
  error?: string
  /** A cut-off answer keeps its step and the instructions that still wait (this one first). */
  step?: StepRequest
  rest?: string[]
}

export function WorkResults({ cards, busy, use, resume }: {
  cards: Card[]
  busy: boolean
  use: (text: string) => void
  resume: (card: Card) => void
}) {
  const t = useT()
  if (!cards.length) return null
  const groups = [...new Set(cards.map(card => card.group))]
  const compared = groups.length > 1
  const gib = (bytes: number) => formatNumber(bytes / 2 ** 30, { maximumFractionDigits: 1 })
  return <section className="work-results" tabIndex={-1} aria-label={t('models.workspace.output')}>
    <h3>{compared ? t('work.compare') : t('models.workspace.output')}</h3>
    {cards.some(card => card.stats) && <button className="btn btn--secondary btn--sm" disabled={busy}
      onClick={() => downloadText('Studio-benchmark.json', JSON.stringify(cards.map(({ label, stats }) => ({ model: label, stats })), null, 2), 'application/json')}>
      {t('models.workspace.metrics')}
    </button>}
    <div className={compared ? 'result-columns' : undefined}>
      {groups.map((group, column) => <section key={column} aria-label={group}>
        {compared && <h4>{group}</h4>}
        {cards.filter(card => card.group === group).map((card, index) => <article key={index}>
          <strong>{index + 1} · {card.label}</strong> {card.text && <Speech text={card.text} />}
          {card.stats?.tokens_per_second != null && <span> · {t('chat.answer.tokensPerSecond', { n: formatNumber(card.stats.tokens_per_second, { maximumFractionDigits: 1 }) })}</span>}
          {card.stats?.first_token_seconds != null && <span> · {t('chat.meter.firstToken')} {formatNumber(card.stats.first_token_seconds)} s</span>}
          {card.stats?.available_before != null && card.stats.available_after != null &&
            <p>{t('models.workspace.memory')} · {gib(card.stats.available_before)} → {gib(card.stats.available_after)} GiB</p>}
          {card.task && <p>{t('work.agent.plan', { value: card.task })}</p>}
          {card.error ? <p className="result-error">{t('work.cut.failed')}: {card.error}</p> : <pre>{card.text}</pre>}
          {card.note && <p>{card.note}</p>}
          {card.truncated && <p className="result-cut">{t('work.cut.note')} {(card.rest?.length ?? 0) > 1 && t('work.cut.chain')}</p>}
          <div className="library-tools">
            {card.truncated && card.step && <button className="btn btn--primary btn--sm" disabled={busy} onClick={() => resume(card)}>{t('work.cut.go')}</button>}
            {card.text && <button className="btn btn--secondary btn--sm" disabled={busy} onClick={() => use(card.text)}>{t('models.workspace.copy')}</button>}
          </div>
        </article>)}
      </section>)}
    </div>
  </section>
}
