import { useId } from 'react'
import { Check, ChevronDown, FileSearch, Minus, X } from 'lucide-react'
import type { KnowledgePassage } from '../api/types'
import type { ResearchState } from '../api/sources'
import { useFolded } from '../lib/chatView'
import { duration, integer } from '../lib/format'
import { t as translate, useT } from '../i18n'
import { sourceName } from './Knowledge'
import { Markdown } from './Markdown'
import { IconButton, Spinner, cx } from './ui'
import './sources.css'

/** "4 searches, 14 passages in 5 files" */
function sums(r: ResearchState): string {
  return translate('sources.research.sums', {
    searches: translate('sources.research.searches', { count: r.questions.filter((q) => q.found != null).length }),
    passages: translate('sources.research.passages', { count: r.found }),
    files: translate('chat.knowledge.files', { count: r.files }),
  })
}

function step(r: ResearchState): string {
  if (r.step === 'search') return translate('sources.research.search', { round: r.round ?? 1, rounds: r.rounds })
  return translate(r.step === 'read' ? 'sources.research.read' : r.step === 'write' ? 'sources.research.write' : 'sources.research.plan')
}

/**
 * Research before an answer, under its question: step by step while it runs, one line afterwards
 * that opens to the searches, the notes and what stayed open. Stopped: the answer can still be
 * written from what was found.
 */
export function ResearchCard({ research, live, passages, onSource, onWrite, disabled }: {
  research: ResearchState
  /** It runs right now. Otherwise "running" means that it broke off. */
  live: boolean
  passages: KnowledgePassage[]
  onSource: (p: KnowledgePassage) => void
  /** Only for the last question without an answer. */
  onWrite?: () => void
  disabled?: boolean
}) {
  const t = useT()
  const [open, setOpen] = useFolded()
  const id = useId()
  const running = live && research.state === 'running'
  const passage = (n: number) => passages.find((p) => p.n === n)

  const searches = (
    <ul className="research__list">
      {research.questions.map((q, i) => (
        <li key={i}>
          <span className="research__mark" aria-hidden>
            {q.found ? <Check width={13} height={13} strokeWidth={2} /> : q.found === 0 ? <Minus width={13} height={13} strokeWidth={2} /> : running ? <Spinner size={12} /> : <X width={13} height={13} strokeWidth={2} />}
          </span>
          <span className="research__q">{q.text}</span>
          {q.found != null && <span className="research__n">{q.found ? t('sources.research.passages', { count: q.found }) : t('sources.research.nothing')}</span>}
        </li>
      ))}
    </ul>
  )
  const missing = research.open.length > 0 && (
    <div>
      <p className="research__title">{t('sources.research.open')}</p>
      <ul className="research__open">{research.open.map((o, i) => <li key={i}>{o}</li>)}</ul>
    </div>
  )

  if (running)
    return (
      <section className="research is-running" aria-label={t('sources.research.label')}>
        <p className="research__head">
          <Spinner size={14} />
          <span role="status">{step(research)}</span>
        </p>
        {research.questions.length > 0 && searches}
        {research.found > 0 && <p className="research__sums">{t('sources.research.soFar', { sums: sums(research) })}</p>}
        {missing}
      </section>
    )

  const stopped = research.state !== 'done'
  return (
    <div className="research-line">
      <button type="button" className="msg-sources__toggle research__toggle" aria-expanded={open} aria-controls={id} onClick={() => setOpen((o) => !o)}>
        <FileSearch width={14} height={14} strokeWidth={1.75} aria-hidden />
        <span>
          {t(stopped ? 'sources.research.stopped' : 'sources.research.done', { sums: sums(research) })}
          {!stopped && !!research.seconds && <> · {research.seconds < 60 ? t('common.unit.seconds', { n: integer(research.seconds) }) : duration(research.seconds)}</>}
        </span>
        <ChevronDown className={cx('msg-sources__chev', open && 'is-open')} width={14} height={14} strokeWidth={1.75} aria-hidden />
      </button>
      {open && (
        <div className="research research--detail" id={id}>
          {research.questions.length > 0 && <p className="research__title">{t('sources.research.searched')}</p>}
          {searches}
          {research.notes && (
            <div>
              <p className="research__title">{t('sources.research.notes')}</p>
              <Markdown
                text={research.notes}
                maxSource={passages.length}
                onSource={(n) => { const p = passage(n); if (p) onSource(p) }}
                sourceLabel={(n) => { const p = passage(n); return p ? t('chat.answer.showSource', { n: String(n), name: sourceName(p) }) : String(n) }}
              />
            </div>
          )}
          {missing}
        </div>
      )}
      {stopped && onWrite && (
        <button type="button" className="btn btn--secondary btn--sm" onClick={onWrite} disabled={disabled}>
          {t(research.found ? 'sources.research.writeNow' : 'sources.research.answerAnyway')}
        </button>
      )}
    </div>
  )
}

/** Above the message field: the next question starts with a research. */
export function ResearchChosen({ onRemove }: { onRemove: () => void }) {
  const t = useT()
  return (
    <p className="skill-chosen">
      <FileSearch width={14} height={14} strokeWidth={1.75} aria-hidden />
      <span>{t('sources.research.chosen')}</span>
      <IconButton label={t('sources.research.without')} size="sm" onClick={onRemove}>
        <X width={14} height={14} aria-hidden />
      </IconButton>
    </p>
  )
}
