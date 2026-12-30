import { formatNumber, useT } from '../i18n'
import { downloadText } from '../lib/chatExport'
import type { StepRequest, StepResult } from '../lib/step'
import { Markdown } from './Markdown'
import { Speech } from './Speech'
import { copyText, useCopyAllowed, useToast } from './ui'

/** One result below the tool that made it. */
export interface Card extends StepResult {
  label: string
  /** The model in a comparison: each gets a column of its own. */
  group?: string
  /** What the text is about: the instruction of a step, or the task an agent gave itself. */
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
  /** Takes a result as the next input. Without it the tool has none. */
  use?: (text: string) => void
  resume: (card: Card) => void
}) {
  const t = useT()
  const toast = useToast()
  const mayCopy = useCopyAllowed()
  if (!cards.length) return null
  const groups = [...new Set(cards.map(card => card.group))]
  const compared = groups.length > 1
  const gib = (bytes: number) => formatNumber(bytes / 2 ** 30, { maximumFractionDigits: 1 })
  const copy = (text: string) => void copyText(text).then(done => { if (done) toast(t('work.copied')) })
  return <section className="work-results" tabIndex={-1} aria-label={t('models.workspace.output')}>
    <h3>{compared ? t('work.compare') : t('models.workspace.output')}</h3>
    <div className={compared ? 'result-columns' : undefined}>
      {groups.map((group, column) => <section key={column} aria-label={group}>
        {compared && <h4>{group}</h4>}
        {cards.filter(card => card.group === group).map((card, index) => <article key={index} className="result-card">
          <header>
            <strong>{card.task && card.task !== card.text ? `${index + 1}. ${card.task}` : card.label}</strong>
            {card.text && <Speech text={card.text} />}
          </header>
          {card.error ? <p className="result-error">{t('work.cut.failed')}: {card.error}</p> : <div className="result-card__text md"><Markdown text={card.text} /></div>}
          {card.note && <p>{card.note}</p>}
          {card.truncated && <p className="result-cut">{t('work.cut.note')} {(card.rest?.length ?? 0) > 1 && t('work.cut.chain')}</p>}
          <div className="library-tools">
            {card.truncated && card.step && <button type="button" className="btn btn--primary btn--sm" disabled={busy} onClick={() => resume(card)}>{t('work.cut.go')}</button>}
            {card.text && <>
              {mayCopy && <button type="button" className="btn btn--secondary btn--sm" onClick={() => copy(card.text)}>{t('work.copyText')}</button>}
              <button type="button" className="btn btn--secondary btn--sm" onClick={() => downloadText('Studio.txt', card.text, 'text/plain')}>{t('work.saveText')}</button>
              {use && <button type="button" className="btn btn--ghost btn--sm" disabled={busy} onClick={() => use(card.text)}>{t('models.workspace.copy')}</button>}
            </>}
          </div>
          {card.stats && <details className="result-stats"><summary>{card.task ? card.label : t('models.workspace.measured')}</summary><p>{[
            card.stats.tokens_per_second != null && t('chat.answer.tokensPerSecond', { n: formatNumber(card.stats.tokens_per_second, { maximumFractionDigits: 1 }) }),
            card.stats.first_token_seconds != null && `${t('chat.meter.firstToken')} ${formatNumber(card.stats.first_token_seconds)} s`,
            card.stats.available_before != null && card.stats.available_after != null && `${t('models.workspace.memory')} ${gib(card.stats.available_before)} / ${gib(card.stats.available_after)} GiB`,
          ].filter(Boolean).join(' · ')}</p></details>}
        </article>)}
      </section>)}
    </div>
    {compared && cards.some(card => card.stats) && <button type="button" className="btn btn--ghost btn--sm" disabled={busy}
      onClick={() => downloadText('Studio-benchmark.json', JSON.stringify(cards.map(({ label, stats }) => ({ model: label, stats })), null, 2), 'application/json')}>
      {t('models.workspace.metrics')}
    </button>}
  </section>
}
