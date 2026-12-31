import { formatNumber, useT } from '../i18n'
import { downloadText } from '../lib/chatExport'
import { lineByLine } from '../lib/results'
import type { StepRequest, StepResult } from '../lib/step'
import { Markdown } from './Markdown'
import { ResultActions } from './ResultActions'
import { Speech } from './Speech'

/** One result below the tool that made it. */
export interface Card extends StepResult {
  label: string
  /** The model in a comparison: each gets a column of its own. */
  group?: string
  /** What the text is about: the instruction of a step. */
  task?: string
  /** What stands above it instead of `task`; an empty one: nothing does. */
  title?: string
  /** On the way to the answer: folded below it. */
  part?: boolean
  /** Lines, not an answer: each keeps its place. */
  lines?: boolean
  note?: string
  error?: string
  /** A cut-off answer keeps its step and the instructions that still wait (this one first). */
  step?: StepRequest
  rest?: string[]
}

export function WorkResults({ cards, busy, use, resume, clear, proposed = false }: {
  cards: Card[]
  busy: boolean
  /** Takes a result as the next input. Without it the tool has none. */
  use?: (text: string) => void
  resume: (card: Card) => void
  clear: () => void
  /** The answer waits for a decision above, so it is not among the cards. */
  proposed?: boolean
}) {
  const t = useT()
  if (!cards.length) return null
  const parts = cards.filter(card => card.part), answers = cards.filter(card => !card.part)
  const groups = [...new Set(answers.map(card => card.group))]
  const compared = groups.length > 1
  const gib = (bytes: number) => formatNumber(bytes / 2 ** 30, { maximumFractionDigits: 1 })
  const show = (card: Card, index: number) => {
    const title = card.title ?? (card.task && card.task !== card.text ? card.task : undefined)
    return <article key={index} className="result-card">
      <header>
        <strong>{title === undefined ? card.label : title && (card.part || card.title === undefined ? `${index + 1}. ${title}` : title)}</strong>
        {card.text && <Speech text={card.text} />}
      </header>
      {card.error ? <p className="result-error">{t('work.cut.failed')}: {card.error}</p> : <div className="result-card__text md"><Markdown text={card.lines ? lineByLine(card.text) : card.text} /></div>}
      {card.note && <p>{card.note}</p>}
      {card.truncated && <p className="result-cut">{t('work.cut.note')} {(card.rest?.length ?? 0) > 1 && t('work.cut.chain')}</p>}
      {card.text && <ResultActions text={card.text} title={t('work.result.one')} lines={card.lines} busy={busy} use={use}>
        {card.truncated && card.step && <button type="button" className="btn btn--primary btn--sm" disabled={busy} onClick={() => resume(card)}>{t('work.cut.go')}</button>}
      </ResultActions>}
      {card.stats && <details className="result-stats"><summary>{card.task ? card.label : t('models.workspace.measured')}</summary><p>{[
        card.stats.tokens_per_second != null && t('chat.answer.tokensPerSecond', { n: formatNumber(card.stats.tokens_per_second, { maximumFractionDigits: 1 }) }),
        card.stats.first_token_seconds != null && `${t('chat.meter.firstToken')} ${formatNumber(card.stats.first_token_seconds)} s`,
        card.stats.available_before != null && card.stats.available_after != null && `${t('models.workspace.memory')} ${gib(card.stats.available_before)} / ${gib(card.stats.available_after)} GiB`,
      ].filter(Boolean).join(' · ')}</p></details>}
    </article>
  }
  return <section className="work-results" tabIndex={-1} aria-label={t('models.workspace.output')}>
    {!!answers.length && <>
      <h3>{t(compared ? 'work.compare' : answers.length > 1 ? 'models.workspace.output' : 'work.result.one')}</h3>
      <div className={compared ? 'result-columns' : undefined}>
        {groups.map((group, column) => <section key={column} aria-label={group}>
          {compared && <h4>{group}</h4>}
          {answers.filter(card => card.group === group).map(show)}
        </section>)}
      </div>
    </>}
    {/* until there is an answer, this is what can be seen of the work */}
    {!!parts.length && <details className="result-parts" open={!answers.length && !proposed}>
      <summary>{t('work.result.parts', { count: parts.length })}</summary>
      {parts.map(show)}
    </details>}
    <div className="library-tools">
      {compared && cards.some(card => card.stats) && <button type="button" className="btn btn--ghost btn--sm" disabled={busy}
        onClick={() => downloadText('Studio-benchmark.json', JSON.stringify(cards.map(({ label, stats }) => ({ model: label, stats })), null, 2), 'application/json')}>
        {t('models.workspace.metrics')}
      </button>}
      <button type="button" className="btn btn--ghost btn--sm" disabled={busy} onClick={clear}>{t('work.batch.clear')}</button>
    </div>
  </section>
}
