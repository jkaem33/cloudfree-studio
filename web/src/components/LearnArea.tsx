import { useEffect, useId, useRef, useState } from 'react'
import { AudioLines, BookOpenCheck, Check, GalleryHorizontalEnd, Trash2, X } from 'lucide-react'
import { useT } from '../i18n'
import { chatDate } from '../lib/format'
import { useDraft } from '../lib/drafts'
import { freeName, LEARN_CHARS, readCards, readQuestions, savedSets, setsFull, storeSets, titleOf, type Card, type LearnKind, type LearnSet, type Question } from '../lib/learn'
import { runStep } from '../lib/step'
import { speechText } from '../lib/talk'
import { useUndoable } from '../lib/undoable'
import { Markdown } from './Markdown'
import { ModelsButton } from './ModelsButton'
import { Speech } from './Speech'
import { IconButton, cx } from './ui'
import { WorkText } from './WorkText'
import './learn.css'

const KINDS = ['quiz', 'cards', 'summary'] as const
const ICONS = { quiz: BookOpenCheck, cards: GalleryHorizontalEnd, summary: AudioLines }

/** Learn with one's own text: a quiz, flash cards or a summary to listen to. */
export function LearnArea({ busy, blocked, canInstall, model, read, fail, perform, progress, toSound }: {
  busy: boolean
  /** Why the model may not work, null: it may. */
  blocked: string | null
  /** The Models page can change that. */
  canInstall?: boolean
  model?: string
  read: (file: File) => Promise<string>
  fail: (error: unknown) => void
  perform: (task: (signal: AbortSignal) => Promise<void>) => Promise<void>
  progress: (text: string) => void
  /** Take the summary over as a text to speak and save as an audio file. */
  toSound: (text: string) => void
}) {
  const t = useT()
  const undoable = useUndoable()
  const [material, setMaterial] = useDraft('learn.text')
  const [name, setName] = useDraft('learn.name')
  const [sets, setSets] = useState(savedSets)
  const [openId, setOpenId] = useState<string | null>(null)
  const [reading, setReading] = useState(false)
  const list = useRef<HTMLElement>(null)
  /** Something was just made: once the work is over, the focus goes there. */
  const fresh = useRef(false)
  useEffect(() => {
    if (busy || !fresh.current) return
    fresh.current = false
    requestAnimationFrame(() => {
      const made = list.current?.querySelector<HTMLElement>('.learn__open')
      made?.scrollIntoView({ block: 'nearest' })
      made?.querySelector('h4')?.focus({ preventScroll: true })
    })
  }, [busy])
  const id = useId()
  const current = sets.find((s) => s.id === openId)

  const keep = (next: LearnSet[]) => {
    storeSets(next)
    setSets(next)
  }
  /** Gone at once, with a way back: it goes to where it stood, even if something new was made meanwhile. */
  const drop = (set: LearnSet) => {
    const at = sets.indexOf(set)
    try {
      keep(savedSets().filter((s) => s.id !== set.id))
      if (openId === set.id) setOpenId(null)
      undoable('gone', set.name, () => {
        const now = savedSets()
        try { keep([...now.slice(0, at), set, ...now.slice(at)]) } catch (err) { fail(err) }
      })
    } catch (err) { fail(err) }
    requestAnimationFrame(() => list.current?.querySelector<HTMLElement>('.learn__sets button, textarea')?.focus())
  }
  const take = async (files: File[]) => {
    setReading(true)
    try {
      const texts: string[] = []
      for (const file of files) texts.push(await read(file))
      setMaterial((now) => [now, ...texts].filter((x) => x.trim()).join('\n\n'))
      if (!name.trim()) setName(files[0].name.replace(/\.\w+$/, ''))
    } catch (err) {
      fail(err)
    } finally {
      setReading(false)
    }
  }

  const make = (kind: LearnKind) =>
    perform(async (signal) => {
      progress(t(`work.learn.making.${kind}`))
      const result = await runStep({ instruction: t(`work.learn.prompt.${kind}`), text: material, model }, signal)
      const now = savedSets()
      const set: LearnSet = { id: crypto.randomUUID(), kind, date: new Date().toISOString(), name: freeName(`${name.trim() || titleOf(material)} · ${t(`work.learn.kind.${kind}`)}`, now) }
      if (kind === 'quiz') set.questions = readQuestions(result.text)
      else if (kind === 'cards') set.cards = readCards(result.text)
      else set.summary = result.text.trim()
      if (!(set.questions ?? set.cards ?? set.summary)?.length) throw Error(t('work.learn.nothing'))
      keep([set, ...now])
      setOpenId(set.id)
      fresh.current = true
    })

  const reason = (material.length > LEARN_CHARS ? t('work.learn.tooLong', { max: LEARN_CHARS, count: material.length }) : setsFull(sets) ? t('work.learn.full') : null)

  const why = blocked || !material.trim() && t('work.learn.needText') || reason

  return (
    <section className="text-tool learn" ref={list}>
      <header className="tool-head"><h3>{t('work.learn.title')}</h3><p>{t('work.learn.hint')}</p></header>
      <div className="tool-split learn__split" data-with={sets.length > 0 || undefined}>
        <div className="learn__main">
          <div className="tool-form" hidden={!!current}>
            <WorkText label={t('work.learn.material')} placeholder={t('work.learn.placeholder')} rows={10} value={material} put={setMaterial}
              take={(files) => void take(files)} add={{ label: t('work.learn.files') }} disabled={busy || reading}>
              {!material && <button type="button" className="btn btn--ghost btn--sm" disabled={busy} onClick={() => { setMaterial(t('work.learn.example')); setName(t('work.learn.exampleName')) }}>{t('work.learn.try')}</button>}
            </WorkText>
            <label className="field-short">
              {t('work.learn.name')}
              <input type="text" maxLength={50} value={name} disabled={busy} placeholder={t('work.learn.nameExample')} onChange={(e) => setName(e.target.value)} />
            </label>
            <div className="choice-row" role="group" aria-label={t('work.learn.what')}>
              {KINDS.map((kind) => {
                const Icon = ICONS[kind]
                return (
                  <button key={kind} type="button" className="work-choice work-choice--go" disabled={busy || reading || !!why} aria-describedby={why ? id : undefined} onClick={() => void make(kind)}>
                    <Icon width={18} height={18} strokeWidth={1.75} aria-hidden />
                    <strong>{t(`work.learn.make.${kind}`)}</strong>
                    <span>{t(`work.learn.about.${kind}`)}</span>
                  </button>
                )
              })}
            </div>
            {why && <p id={id} className="tool-note">{why} {blocked && canInstall && <ModelsButton purpose="chat" />}</p>}
          </div>

          {current && (
            <div className="learn__open" key={current.id}>
              <header className="learn__head">
                <h4 tabIndex={-1}>{current.name}</h4>
                <button type="button" className="btn btn--secondary btn--sm" onClick={() => {
                  setOpenId(null)
                  requestAnimationFrame(() => list.current?.querySelector<HTMLElement>(`[data-set="${current.id}"] button`)?.focus())
                }}>{t('work.learn.close')}</button>
              </header>
              {current.questions && <Quiz questions={current.questions} />}
              {current.cards && <Cards cards={current.cards} />}
              {current.summary && (
                <>
                  <div className="library-tools">
                    <span className="learn__speech"><Speech text={current.summary} /></span>
                    <button type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={() => toSound(speechText(current.summary!))}>{t('work.learn.toSound')}</button>
                  </div>
                  <div className="learn__summary md"><Markdown text={current.summary} /></div>
                </>
              )}
              <p className="learn__check">{t('work.learn.check')}</p>
            </div>
          )}
        </div>

        {sets.length > 0 && (
          <section className="tool-side" aria-labelledby={id + 'saved'}>
            <h4 id={id + 'saved'}>{t('work.learn.saved')}</h4>
            <ul className="learn__sets">
              {sets.map((s) => {
                const Icon = ICONS[s.kind]
                return (
                  <li key={s.id} data-set={s.id}>
                    <button type="button" className="learn__set" aria-expanded={s.id === openId} onClick={() => setOpenId(s.id === openId ? null : s.id)}>
                      <Icon width={16} height={16} strokeWidth={1.75} aria-hidden />
                      <span><strong>{s.name}</strong> <span>{chatDate(s.date)}</span></span>
                    </button>
                    <IconButton label={t('work.learn.remove', { name: s.name })} size="sm" onClick={() => drop(s)}>
                      <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
                    </IconButton>
                  </li>
                )
              })}
            </ul>
          </section>
        )}
      </div>
    </section>
  )
}

/** One question at a time. The wrong ones can be asked again at the end. */
function Quiz({ questions }: { questions: Question[] }) {
  const t = useT()
  const [round, setRound] = useState(() => questions.map((_, i) => i))
  const [at, setAt] = useState(0)
  const [chosen, setChosen] = useState<number | null>(null)
  const [wrong, setWrong] = useState<number[]>([])
  const root = useRef<HTMLDivElement>(null)
  const first = useRef(true)
  // the next question and the result take the focus; the button that led there is gone
  useEffect(() => {
    if (!first.current) root.current?.querySelector<HTMLElement>('[data-focus]')?.focus()
    first.current = false
  }, [at, round])
  const start = (indexes: number[]) => {
    setRound(indexes)
    setAt(0)
    setChosen(null)
    setWrong([])
  }
  if (at >= round.length) {
    return (
      <div ref={root} className="learn__result">
        <p tabIndex={-1} data-focus><strong>{t('work.learn.score', { right: round.length - wrong.length, count: round.length })}</strong></p>
        <div className="library-tools">
          {wrong.length > 0 && <button type="button" className="btn btn--primary btn--sm" onClick={() => start(wrong)}>{t('work.learn.again', { count: wrong.length })}</button>}
          <button type="button" className="btn btn--secondary btn--sm" onClick={() => start(questions.map((_, i) => i))}>{t('work.learn.restart')}</button>
        </div>
      </div>
    )
  }
  const q = questions[round[at]]
  return (
    <div ref={root}>
      <p className="learn__count">{t('work.learn.questionOf', { n: at + 1, count: round.length })}</p>
      <p className="learn__question" tabIndex={-1} data-focus id="learn-question">{q.question}</p>
      <div className="learn__options" role="group" aria-labelledby="learn-question">
        {q.options.map((option, i) => {
          const verdict = chosen === null ? null : i === q.right ? 'right' : i === chosen ? 'wrong' : null
          return (
            <button key={i} type="button" className={cx('learn__option', verdict && `is-${verdict}`)} aria-disabled={chosen !== null} aria-pressed={chosen === i} onClick={() => {
              if (chosen !== null) return
              setChosen(i)
              if (i !== q.right) setWrong((all) => [...all, round[at]])
            }}>
              <span className="learn__mark" aria-hidden>{verdict === 'right' ? <Check width={16} height={16} /> : verdict === 'wrong' ? <X width={16} height={16} /> : String.fromCharCode(65 + i)}</span>
              <span>{option}</span>
              {verdict && <span className="learn__verdict">{t(`work.learn.${verdict}`)}</span>}
            </button>
          )
        })}
      </div>
      <div role="status">
        {chosen !== null && <p className="learn__why"><strong>{t(chosen === q.right ? 'work.learn.right' : 'work.learn.wrong')}.</strong> {q.why}</p>}
      </div>
      {chosen !== null && (
        <button type="button" className="btn btn--primary btn--sm" onClick={() => { setChosen(null); setAt(at + 1) }}>
          {t(at + 1 < round.length ? 'work.learn.next' : 'work.learn.toScore')}
        </button>
      )}
    </div>
  )
}

/** Flash cards: what was not known comes back at the end, until every card was known once. */
function Cards({ cards }: { cards: Card[] }) {
  const t = useT()
  const [queue, setQueue] = useState(() => cards.map((_, i) => i))
  const [turned, setTurned] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const first = useRef(true)
  useEffect(() => {
    if (!first.current) root.current?.querySelector<HTMLElement>('[data-focus]')?.focus()
    first.current = false
  }, [queue, turned])
  const next = (known: boolean) => {
    setTurned(false)
    setQueue(([now, ...rest]) => (known ? rest : [...rest, now]))
  }
  if (!queue.length) {
    return (
      <div ref={root} className="learn__result">
        <p tabIndex={-1} data-focus><strong>{t('work.learn.allKnown', { count: cards.length })}</strong></p>
        <button type="button" className="btn btn--secondary btn--sm" onClick={() => setQueue(cards.map((_, i) => i))}>{t('work.learn.restart')}</button>
      </div>
    )
  }
  const card = cards[queue[0]]
  return (
    <div ref={root}>
      <p className="learn__count">{t('work.learn.cardsLeft', { count: queue.length })}</p>
      <div className="learn__card">
        <p className="learn__question" tabIndex={-1} data-focus={turned ? undefined : ''}>{card.front}</p>
        {turned && <p className="learn__back" tabIndex={-1} data-focus>{card.back}</p>}
      </div>
      <div className="library-tools">
        {turned ? (
          <>
            <button type="button" className="btn btn--secondary btn--sm" onClick={() => next(false)}>{t('work.learn.notKnown')}</button>
            <button type="button" className="btn btn--primary btn--sm" onClick={() => next(true)}>{t('work.learn.known')}</button>
          </>
        ) : (
          <button type="button" className="btn btn--primary btn--sm" onClick={() => setTurned(true)}>{t('work.learn.turn')}</button>
        )}
      </div>
    </div>
  )
}
