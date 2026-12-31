import { useEffect, useId, useRef, useState } from 'react'
import { AudioLines, BookOpenCheck, Check, GalleryHorizontalEnd, Pencil, Trash2, X } from 'lucide-react'
import { useT } from '../i18n'
import { chatDate } from '../lib/format'
import { useDraft } from '../lib/drafts'
import { asked, freeName, LEARN_CHARS, placeOf, readCards, readQuestions, savedSets, setsFull, setText, storeSets, titleOf, type Card, type LearnKind, type LearnSet, type Question } from '../lib/learn'
import { runStep } from '../lib/step'
import { speechText } from '../lib/talk'
import { useUndoable } from '../lib/undoable'
import { ask, useUnsaved } from '../lib/unsaved'
import { Markdown } from './Markdown'
import { ModelsButton } from './ModelsButton'
import { ResultActions } from './ResultActions'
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
  /** What was typed into a question or card is still there: it goes only when the person says so. */
  const mayClose = () => !list.current?.querySelector('[data-unsaved]') || ask(list.current, t('work.learn.editDrop'))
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
  /** One set changes; the others stay as they are stored now. */
  const alter = (of: string, part: (set: LearnSet) => LearnSet) => {
    try { keep(savedSets().map((s) => (s.id === of ? part(s) : s))) } catch (err) { fail(err) }
  }
  /** What practicing does to a set. */
  function hands<T extends Question | Card>(set: LearnSet, key: 'questions' | 'cards'): Hands<T> {
    const change = (part: (items: T[]) => T[]) => alter(set.id, (now) => ({ ...now, [key]: part((now[key] ?? []) as T[]) }))
    const swap = (at: number, old: T, ...next: T[]) => change((items) => {
      const place = placeOf(items, old, at)
      return place < 0 ? items : [...items.slice(0, place), ...next, ...items.slice(place + 1)]
    })
    return {
      put: (at, old, next) => swap(at, old, next),
      remove: (at, old) => swap(at, old),
      insert: (at, item) => change((items) => [...items.slice(0, at), item, ...items.slice(at)]),
      finish: (right, count) => alter(set.id, (now) => ({ ...now, last: { right, count, date: new Date().toISOString() } })),
      empty: () => drop(set),
    }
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
                  if (!mayClose()) return
                  setOpenId(null)
                  requestAnimationFrame(() => list.current?.querySelector<HTMLElement>(`[data-set="${current.id}"] button`)?.focus())
                }}>{t('work.learn.close')}</button>
              </header>
              {current.questions && <Quiz questions={current.questions} last={current.last} hands={hands<Question>(current, 'questions')} />}
              {current.cards && <Cards cards={current.cards} last={current.last} hands={hands<Card>(current, 'cards')} />}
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
              <ResultActions text={setText(current, t)} title={current.name} busy={busy} />
            </div>
          )}
        </div>

        {sets.length > 0 && (
          <section className="tool-side" aria-labelledby={id + 'saved'}>
            <h4 id={id + 'saved'}>{t('work.learn.saved')}</h4>
            <ul className="learn__sets">
              {sets.map((s) => {
                const Icon = ICONS[s.kind]
                const hard = [...(s.questions ?? []), ...(s.cards ?? [])].filter((item) => item.hard).length
                return (
                  <li key={s.id} data-set={s.id}>
                    <button type="button" className="learn__set" aria-expanded={s.id === openId} onClick={() => { if (mayClose()) setOpenId(s.id === openId ? null : s.id) }}>
                      <Icon width={16} height={16} strokeWidth={1.75} aria-hidden />
                      <span><strong>{s.name}</strong> <span>{[chatDate(s.date), s.last && t('work.learn.last', { right: s.last.right, count: s.last.count }), hard && t('work.learn.hard', { count: hard })].filter(Boolean).join(' · ')}</span></span>
                    </button>
                    <IconButton label={t('work.learn.remove', { name: s.name })} size="sm" onClick={() => { if (s.id !== openId || mayClose()) drop(s) }}>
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

/** What practicing changes in the stored set. */
interface Hands<T> {
  put: (at: number, old: T, next: T) => void
  remove: (at: number, old: T) => void
  insert: (at: number, item: T) => void
  /** All of it was asked: `right` of them were known at the first try. */
  finish: (right: number, count: number) => void
  /** The last one is gone, and the set with it. */
  empty: () => void
}

/**
 * One round through a set. Something is hard until it is known at the first try; that is kept with the set, so
 * the hard ones can be practiced alone another day.
 */
function useRound<T extends Question | Card>(items: T[], hands: Hands<T>) {
  const undoable = useUndoable()
  const everything = () => items.map((_, i) => i)
  const [state, set] = useState(() => ({ round: everything(), at: 0, missed: [] as number[] }))
  const [editing, edit] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const { at, missed } = state
  const round = state.round.filter((i) => i in items)
  const count = new Set(round).size
  const index = round[at], item = index === undefined ? undefined : items[index]
  /** The focus goes to what comes next: the button that led there is gone. */
  const focus = () => requestAnimationFrame(() => root.current?.querySelector<HTMLElement>('[data-focus]')?.focus())
  const start = (indexes: number[]) => { set({ round: indexes, at: 0, missed: [] }); focus() }
  return {
    root, item, at, round, count, missed, editing, focus, start,
    hard: items.flatMap((entry, i) => (entry.hard ? [i] : [])),
    all: () => start(everything()),
    /** Was it known? Only the first try of a round counts. */
    judge(known: boolean) {
      if (round.slice(0, at).includes(index)) return
      if (!!item!.hard === known) hands.put(index, item!, { ...item!, hard: !known || undefined })
      if (!known) set((old) => ({ ...old, missed: [...old.missed, index] }))
      // the last one of a round through everything
      if (at === count - 1 && count === items.length) hands.finish(count - missed.length - (known ? 0 : 1), count)
    },
    /** On to the next one. `again`: this one comes back at the end. */
    next(again = false) {
      set((old) => ({ ...old, at: old.at + 1, round: again ? [...old.round, index] : old.round }))
      focus()
    },
    edit: (open: boolean) => { edit(open); if (!open) focus() },
    /** Another text: it is asked again, as if for the first time. */
    save(next: T) {
      hands.put(index, item!, { ...next, hard: undefined })
      set((old) => ({ ...old, missed: old.missed.filter((i) => i !== index) }))
      edit(false)
      focus()
    },
    remove() {
      const old = item!
      if (items.length === 1) return hands.empty()
      const without = (list: number[]) => list.filter((i) => i !== index).map((i) => (i > index ? i - 1 : i))
      const round = without(state.round)
      hands.remove(index, old)
      set({ round: round.length ? round : items.slice(1).map((_, i) => i), at: round.length ? without(state.round.slice(0, at)).length : 0, missed: without(missed) })
      focus()
      undoable('gone', asked(old), () => {
        hands.insert(index, old)
        const back = (list: number[]) => list.map((i) => (i >= index ? i + 1 : i))
        set((now) => ({ round: [...back(now.round.slice(0, now.at)), index, ...back(now.round.slice(now.at))], at: now.at, missed: back(now.missed) }))
      })
    },
  }
}

/** Above what is asked: how far it is, and the ways to put a wrong entry right or to take it away. */
function Head({ text, kind, edit, remove }: { text: string; kind: 'question' | 'card'; edit: () => void; remove: () => void }) {
  const t = useT()
  return (
    <div className="learn__row">
      <p className="learn__count">{text}</p>
      <IconButton label={t(`work.learn.edit.${kind}`)} size="sm" onClick={edit}><Pencil width={15} height={15} strokeWidth={1.75} aria-hidden /></IconButton>
      <IconButton label={t(`work.learn.delete.${kind}`)} size="sm" onClick={remove}><Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden /></IconButton>
    </div>
  )
}

/** At the beginning, when some were hard the last time: only those, if that is enough today. */
function HardFirst({ last, count, go }: { last?: LearnSet['last']; count: number; go: () => void }) {
  const t = useT()
  return (
    <div className="learn__hard">
      <p>{last && t('work.learn.lastTime', { right: last.right, count: last.count }) + ' '}{t('work.learn.hardHint')}</p>
      <button type="button" className="btn btn--secondary btn--sm" onClick={go}>{t('work.learn.practice', { count })}</button>
    </div>
  )
}

/** The fields of one question or card. */
function Edit({ fields, missing, save, close }: {
  fields: { label: string; value: string }[]
  /** What is not right yet, null: it can be saved. */
  missing: (values: string[]) => string | null
  save: (values: string[]) => void
  close: () => void
}) {
  const t = useT()
  const [values, set] = useState(() => fields.map((field) => field.value))
  const why = missing(values.map((value) => value.trim()))
  const id = useId()
  const changed = values.some((value, i) => value !== fields[i].value)
  const box = useRef<HTMLDivElement>(null)
  useUnsaved(changed)
  return (
    <div ref={box} className="tool-form learn__edit" data-unsaved={changed || undefined}>
      {fields.map((field, i) => (
        <label key={i}>
          {field.label}
          <textarea rows={i ? 1 : 2} maxLength={1000} data-focus={i ? undefined : ''} value={values[i]} onChange={(e) => set(values.map((old, n) => (n === i ? e.target.value : old)))} />
        </label>
      ))}
      {why && <p id={id} className="tool-note">{why}</p>}
      <div className="library-tools">
        <button type="button" className="btn btn--primary btn--sm" disabled={!!why} aria-describedby={why ? id : undefined} onClick={() => save(values.map((value) => value.trim()))}>{t('work.learn.save')}</button>
        <button type="button" className="btn btn--ghost btn--sm" onClick={() => { if (!changed || ask(box.current, t('work.learn.editDrop'))) close() }}>{t('common.action.cancel')}</button>
      </div>
    </div>
  )
}

/** One question at a time. The wrong ones can be asked again at the end. */
function Quiz({ questions, last, hands }: { questions: Question[]; last?: LearnSet['last']; hands: Hands<Question> }) {
  const t = useT()
  const practice = useRound(questions, hands)
  const { root, item: q, at, round, missed, hard } = practice
  const [chosen, setChosen] = useState<number | null>(null)
  if (!q) {
    return (
      <div ref={root} className="learn__result">
        <p tabIndex={-1} data-focus><strong>{t('work.learn.score', { right: round.length - missed.length, count: round.length })}</strong></p>
        <div className="library-tools">
          {missed.length > 0 ? <button type="button" className="btn btn--primary btn--sm" onClick={() => practice.start(missed)}>{t('work.learn.again', { count: missed.length })}</button>
            : hard.length > 0 && <button type="button" className="btn btn--primary btn--sm" onClick={() => practice.start(hard)}>{t('work.learn.practice', { count: hard.length })}</button>}
          <button type="button" className="btn btn--secondary btn--sm" onClick={practice.all}>{t('work.learn.restart')}</button>
        </div>
      </div>
    )
  }
  if (practice.editing) {
    const wrong = q.options.filter((_, i) => i !== q.right)
    return (
      <div ref={root}>
        <Edit close={() => practice.edit(false)} fields={[{ label: t('work.learn.field.question'), value: q.question }, { label: t('work.learn.field.right'), value: q.options[q.right] },
          ...wrong.map((value, i) => ({ label: t('work.learn.field.wrong', { n: i + 1 }), value })), { label: t('work.learn.field.why'), value: q.why }]}
          missing={([question, right, ...rest]) => question && right && rest.slice(0, -1).some((option) => option && option !== right) ? null : t('work.learn.need.question')}
          save={([question, right, ...rest]) => {
            const options = rest.slice(0, -1).filter((option) => option && option !== right), place = Math.min(q.right, options.length)
            setChosen(null)
            practice.save({ question, options: [...options.slice(0, place), right, ...options.slice(place)], right: place, why: rest.at(-1)! })
          }} />
      </div>
    )
  }
  return (
    <div ref={root}>
      {!at && chosen === null && hard.length > 0 && round.length === questions.length && <HardFirst last={last} count={hard.length} go={() => practice.start(hard)} />}
      <Head kind="question" text={t('work.learn.questionOf', { n: at + 1, count: round.length })} edit={() => { practice.edit(true); practice.focus() }} remove={() => { setChosen(null); practice.remove() }} />
      <p className="learn__question" tabIndex={-1} data-focus id="learn-question">{q.question}</p>
      <div className="learn__options" role="group" aria-labelledby="learn-question">
        {q.options.map((option, i) => {
          const verdict = chosen === null ? null : i === q.right ? 'right' : i === chosen ? 'wrong' : null
          return (
            <button key={i} type="button" className={cx('learn__option', verdict && `is-${verdict}`)} aria-disabled={chosen !== null} aria-pressed={chosen === i} onClick={() => {
              if (chosen !== null) return
              setChosen(i)
              practice.judge(i === q.right)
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
        <button type="button" className="btn btn--primary btn--sm" onClick={() => { setChosen(null); practice.next() }}>
          {t(at + 1 < round.length ? 'work.learn.next' : 'work.learn.toScore')}
        </button>
      )}
    </div>
  )
}

/** Flash cards: what was not known comes back at the end, until every card was known once. */
function Cards({ cards, last, hands }: { cards: Card[]; last?: LearnSet['last']; hands: Hands<Card> }) {
  const t = useT()
  const practice = useRound(cards, hands)
  const { root, item: card, at, round, count, missed, hard } = practice
  const [turned, setTurned] = useState(false)
  if (!card) {
    return (
      <div ref={root} className="learn__result">
        <p tabIndex={-1} data-focus><strong>{t('work.learn.allKnown', { count })}</strong>{missed.length > 0 && ' ' + t('work.learn.firstTry', { count: count - missed.length })}</p>
        <div className="library-tools">
          {hard.length > 0 && <button type="button" className="btn btn--primary btn--sm" onClick={() => practice.start(hard)}>{t('work.learn.practice', { count: hard.length })}</button>}
          <button type="button" className="btn btn--secondary btn--sm" onClick={practice.all}>{t('work.learn.restart')}</button>
        </div>
      </div>
    )
  }
  if (practice.editing) {
    return (
      <div ref={root}>
        <Edit close={() => practice.edit(false)} fields={[{ label: t('work.learn.field.front'), value: card.front }, { label: t('work.learn.field.back'), value: card.back }]}
          missing={([front, back]) => (front && back ? null : t('work.learn.need.card'))} save={([front, back]) => { setTurned(false); practice.save({ front, back }) }} />
      </div>
    )
  }
  const answer = (known: boolean) => {
    setTurned(false)
    practice.judge(known)
    practice.next(!known)
  }
  return (
    <div ref={root}>
      {!at && !turned && hard.length > 0 && round.length === cards.length && <HardFirst last={last} count={hard.length} go={() => practice.start(hard)} />}
      <Head kind="card" text={t('work.learn.cardsLeft', { count: round.length - at })} edit={() => { practice.edit(true); practice.focus() }} remove={() => { setTurned(false); practice.remove() }} />
      <div className="learn__card">
        <p className="learn__question" tabIndex={-1} data-focus={turned ? undefined : ''}>{card.front}</p>
        {turned && <p className="learn__back" tabIndex={-1} data-focus>{card.back}</p>}
      </div>
      <div className="library-tools">
        {turned ? (
          <>
            <button type="button" className="btn btn--secondary btn--sm" onClick={() => answer(false)}>{t('work.learn.notKnown')}</button>
            <button type="button" className="btn btn--primary btn--sm" onClick={() => answer(true)}>{t('work.learn.known')}</button>
          </>
        ) : (
          <button type="button" className="btn btn--primary btn--sm" onClick={() => { setTurned(true); practice.focus() }}>{t('work.learn.turn')}</button>
        )}
      </div>
    </div>
  )
}
