import { useMemo, useState } from 'react'
import { useT } from '../i18n'
import type { LineComment } from '../lib/codeFiles'
import { diffLines, placesOf } from '../lib/diff'
import type { Place } from '../lib/editBlocks'
import { DiffView } from './DiffView'

/**
 * A proposal for one file: the difference with a tick at every changed place and comments on lines, and the decision.
 * Give it a `key` that changes with the proposal, so that ticks and comments belong to what the person sees.
 */
export function ProposalReview({ before, after, label, busy, maySend = true, onAccept, onReject, onSend }: {
  before: string
  after: string
  label: string
  busy: boolean
  /** May the model work on the comments now? */
  maySend?: boolean
  /** `left`: the places the person does not take. */
  onAccept: (left: Place[]) => void
  onReject: () => void
  onSend: (comments: LineComment[], left: Place[]) => void
}) {
  const t = useT()
  const places = useMemo(() => placesOf(diffLines(before, after)), [before, after])
  const [left, setLeft] = useState<ReadonlySet<number>>(new Set())
  const [comments, setComments] = useState<LineComment[]>([])
  const out = places.filter((_, n) => left.has(n))
  return <>
    <DiffView before={before} after={after} label={label} review={{
      left, comments, disabled: busy,
      toggle: n => setLeft(old => {
        const next = new Set(old)
        if (!next.delete(n)) next.add(n)
        return next
      }),
      comment: c => setComments(old => {
        const rest = old.filter(o => o.side !== c.side || o.line !== c.line)
        return c.text ? [...rest, c].sort((a, b) => a.line - b.line) : rest
      }),
    }} />
    <div className="library-tools">
      <button type="button" className="btn btn--primary" disabled={busy || (places.length > 0 && out.length === places.length)} onClick={() => onAccept(out)}>
        {t(out.length ? 'agent.code.take' : 'work.code.accept')}</button>
      {comments.length > 0 && <button type="button" className="btn btn--secondary" disabled={busy || !maySend} onClick={() => onSend(comments, out)}>
        {t('agent.code.send', { count: comments.length })}</button>}
      <button type="button" className="btn btn--secondary" disabled={busy} onClick={onReject}>{t('work.code.reject')}</button>
    </div>
  </>
}
