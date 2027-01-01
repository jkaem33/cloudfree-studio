import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react'
import { Redo2, Undo2, X } from 'lucide-react'
import { errorText } from '../state/studio'
import { corrected, looseConditions, lostConditions, lostLimits, newNumbers, otherDuties, passageAt, passageFits, passageFrom, passageRequest, rejoined, turned, undoubled } from '../lib/passage'
import { useHistory } from '../lib/history'
import { tooMuchMarkdown } from '../lib/markdownBlocks'
import { wordsIn } from '../lib/richText'
import { runStep, STEP_CHARS } from '../lib/step'
import { useUnsaved } from '../lib/unsaved'
import { useT } from '../i18n'
import { DiffView } from './DiffView'
import { Markdown } from './Markdown'
import { RichText, type RichTextHandle } from './RichText'
import { ErrorNote, IconButton, Segmented, Spinner, useToast, useToastHost } from './ui'
import './chats.css'

const QUICK = ['shorter', 'simpler', 'formal', 'correct'] as const
/** After this pause in typing the next words are a step of their own for "Undo". */
const PAUSE = 1500

/** An answer as a document: edit it by hand, or mark a passage and have only that one changed. */
export function AnswerEditor({ answer, onSave, onClose }: {
  /** The answer as saved; null: closed. */
  answer: string | null
  onSave: (text: string) => Promise<void>
  onClose: () => void
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const open = answer !== null
  useEffect(() => {
    const d = ref.current
    if (open && d && !d.open) d.showModal()
    if (!open && d?.open) d.close()
  }, [open])
  useToastHost(ref, open)
  const titleId = useId()
  const close = useRef<() => void>(onClose)
  return (
    <dialog
      ref={ref}
      className="confirm bt-dialog answer-editor"
      aria-labelledby={titleId}
      onCancel={(e) => {
        if (e.target !== ref.current) return
        e.preventDefault()
        close.current()
      }}
      onKeyDown={(e) => e.key === 'Escape' && e.stopPropagation()}
    >
      {open && <Editor answer={answer} onSave={onSave} onClose={onClose} titleId={titleId} requestClose={close} />}
    </dialog>
  )
}

function Editor({ answer, onSave, onClose, titleId, requestClose }: {
  answer: string
  onSave: (text: string) => Promise<void>
  onClose: () => void
  titleId: string
  requestClose: React.RefObject<() => void>
}) {
  const t = useT()
  const toast = useToast()
  const id = useId()
  const area = useRef<HTMLTextAreaElement>(null)
  const field = useRef<HTMLInputElement>(null)
  const page = useRef<RichTextHandle>(null)
  /** `at`: where the cursor was then. */
  const steps = useHistory({ text: answer, at: 0 })
  const { text } = steps.now
  const typed = useRef(0)
  const plainOnly = tooMuchMarkdown(text)
  const [chosen, setView] = useState<'page' | 'text'>('page')
  const view = plainOnly ? 'text' : chosen
  /** Marked passage; [n, n]: none, then the whole text is meant. */
  const [marked, setMarked] = useState<[number, number]>([0, 0])
  const [wish, setWish] = useState('')
  const [working, setWorking] = useState<AbortController | null>(null)
  const [comparing, setComparing] = useState(false)
  /** What the model suggests for one passage. Nothing changes until it is taken over. */
  const [offer, setOffer] = useState<{ start: number; end: number; text: string; checks: string[] } | null>(null)
  const [offerView, setOfferView] = useState<'new' | 'diff'>('new')
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [asking, setAsking] = useState(false)
  const dirty = text !== answer
  const locked = !!working || !!offer || saving
  useUnsaved(dirty)
  useEffect(() => () => working?.abort(), [working])

  requestClose.current = () => {
    if (asking) setAsking(false)
    else if (working) working.abort()
    else if (dirty) setAsking(true)
    else onClose()
  }

  const [start, end] = passageAt(text, ...marked)
  const some = !!text.slice(...marked).trim() && text.slice(start, end) !== text.trim()
  const passage = text.slice(start, end)
  const quoted = useMemo(() => (some ? (view === 'page' ? wordsIn(passage) : passage.replace(/\s+/g, ' ')) : ''), [some, view, passage])

  /** What the person should look at before taking the suggestion. `said`: what they asked for; numbers from there are not
   * made up, and who asks freely may want something to go. */
  const checksOf = (next: string, said: string) => {
    const list = (numbers: string[]) => numbers.slice(0, 8).join(' · ') + (numbers.length > 8 ? ' …' : '')
    const added = newNumbers(next, text + '\n' + said)
    const lost = said ? [] : newNumbers(passage, next)
    const not = said ? {} : turned(passage, next)
    const ifs = said ? [] : lostConditions(passage, next)
    const loose = said ? [] : looseConditions(passage, next).filter((found) => found.turned)
    const duties = said || not.gone || not.added ? [] : otherDuties(passage, next)
    const limits = said ? [] : lostLimits(passage, next)
    return [
      ...(added.length ? [t('chatTools.editor.numbers', { numbers: list(added) })] : []),
      ...(lost.length ? [t('chatTools.editor.numbersLost', { numbers: list(lost) })] : []),
      ...(not.gone ? [t('chatTools.editor.notGone', { word: not.gone })] : []),
      ...(not.added ? [t('chatTools.editor.notAdded', { word: not.added })] : []),
      ...(ifs.length ? [t('chatTools.editor.ifGone', { words: ifs.slice(0, 3).join(' · ') })] : []),
      ...(loose.length ? [t('chatTools.editor.ifLoose', { words: loose.slice(0, 3).map(({ words }) => words).join(' · ') })] : []),
      ...(limits.length ? [t('chatTools.editor.limitGone', { words: limits.map(({ word }) => word).join(' · ') })] : []),
      ...(duties.length ? [t('chatTools.editor.otherDuty', { words: duties.slice(0, 3).join(' · ') })] : []),
    ]
  }

  /** The suggestion after the model has made one sentence of each condition and what depends on it, has compared the suggestion with
   * the passage and has corrected single sentences. The passage itself: it found no other words with the same meaning. Not `sure`: it
   * did not get that far in `limit` milliseconds, or its answer fits nowhere. */
  const compared = async (next: string, limit: number, signal: AbortSignal): Promise<{ text: string; sure: boolean }> => {
    const late = new AbortController()
    const stop = () => late.abort()
    const timer = setTimeout(stop, limit)
    signal.addEventListener('abort', stop)
    const ask = async (instruction: string, parts: string[]) => {
      const step = { instruction, text: parts.join('\n'), profile: 'praezise' }
      if (step.text.length > STEP_CHARS) return ''
      try {
        const result = await runStep(step, late.signal)
        return result.truncated ? '' : result.text
      } catch {
        signal.throwIfAborted()
        return ''
      }
    }
    try {
      const apart = looseConditions(passage, next)
      if (apart.length) {
        const places = apart.map((place, i) => `<${i + 1}>${place.text}</${i + 1}>`)
        next = rejoined(next, apart, await ask(t('chatTools.editor.rejoin'), [t('chatTools.editor.old', { before: passage }), ...places]))
      }
      const hints = [...lostConditions(passage, next), ...lostLimits(passage, next).map(({ word, text }) => `${word}: ${text}`),
        ...looseConditions(passage, next).map(({ text }) => text), ...otherDuties(passage, next)]
      const answer = await ask(t('chatTools.editor.compare'), [t('chatTools.editor.versions', { before: passage, after: next }),
        ...(hints.length ? [t('chatTools.editor.hints', { list: hints.map((hint) => `- ${hint}`).join('\n') })] : [])])
      const better = corrected(next, answer)
      return { text: undoubled(better || next, passage), sure: !!better }
    } finally {
      clearTimeout(timer)
      signal.removeEventListener('abort', stop)
    }
  }

  /** `compare`: for a request that changes the meaning easily. */
  const change = async (instruction: string, said = '', compare = false) => {
    if (!instruction.trim() || locked || !passage) return
    if (!passageFits(passage.length)) {
      setError(t('chatTools.editor.tooLong'))
      return
    }
    const control = new AbortController()
    setWorking(control)
    setError(null)
    try {
      const began = performance.now()
      const result = await runStep({ instruction: t('chatTools.editor.prompt', { wish: instruction.trim() }), text: passageRequest(text, start, end), profile: 'praezise' }, control.signal)
      const next = passageFrom(result.text, passage)
      if (result.truncated) setError(t('chatTools.editor.cut'))
      else if (!next) setError(t('chatTools.editor.empty'))
      else if (!compare) setOffer({ start, end, text: next, checks: checksOf(next, said) })
      else if (next === passage) setError(t('chatTools.editor.same'))
      else {
        setComparing(true)
        const better = await compared(next, Math.max(20_000, 5 * (performance.now() - began)), control.signal)
        const checks = checksOf(better.text, said)
        if (better.text === passage) setError(t('chatTools.editor.same'))
        else setOffer({ start, end, text: better.text, checks: better.sure ? checks : [t('chatTools.editor.unsure'), ...checks] })
      }
    } catch (err) {
      if (!control.signal.aborted) setError(errorText(err))
    } finally {
      setWorking(null)
      setComparing(false)
    }
  }

  const write = (next: string, at: number, typing: boolean) => {
    if (performance.now() - typed.current > PAUSE) steps.settle()
    typed.current = performance.now()
    steps.change(() => ({ text: next, at }), typing ? 'typing' : undefined)
  }
  const select = (from: number, to: number) => {
    setMarked([from, to])
    requestAnimationFrame(() => {
      page.current?.select(from, to)
      area.current?.focus()
      area.current?.setSelectionRange(from, to)
    })
  }
  const take = () => {
    if (!offer) return
    steps.change(() => ({ text: text.slice(0, offer.start) + offer.text + text.slice(offer.end), at: offer.start }))
    setOffer(null)
    setWish('')
    select(offer.start, offer.start + offer.text.length)
  }
  const discard = () => {
    setOffer(null)
    requestAnimationFrame(() => field.current?.focus())
  }
  const step = (to: { text: string; at: number } | undefined, go: () => void) => {
    if (!to || locked) return
    go()
    select(to.at, to.at)
  }
  const undo = () => step(steps.past.at(-1), steps.undo)
  const redo = () => step(steps.future.at(-1), steps.redo)
  const save = async () => {
    setSaving(true)
    setError(null)
    try {
      await onSave(text)
      toast(t('chatTools.editor.saved'))
      onClose()
    } catch (err) {
      setError(errorText(err))
      setSaving(false)
    }
  }

  const bar = (buttons?: ReactNode) => (
    <div className="answer-editor__bar">
      {!plainOnly && (
        <Segmented
          options={[{ value: 'page', label: t('chatTools.editor.page') }, { value: 'text', label: t('chatTools.editor.text') }]}
          value={view}
          onChange={(next) => { setView(next); if (some) select(start, end) }}
          label={t('chatTools.editor.view')}
          name={`${id}-view`}
          size="sm"
        />
      )}
      {buttons}
      <div className="answer-editor__steps">
        <IconButton label={t('chatTools.editor.undo')} size="sm" disabled={locked || !steps.past.length} onClick={undo}>
          <Undo2 width={16} height={16} strokeWidth={1.75} aria-hidden />
        </IconButton>
        <IconButton label={t('chatTools.editor.redo')} size="sm" disabled={locked || !steps.future.length} onClick={redo}>
          <Redo2 width={16} height={16} strokeWidth={1.75} aria-hidden />
        </IconButton>
      </div>
    </div>
  )
  /** Undo for the page and the plain text; the field for the wish has its own. */
  const keys = (event: React.KeyboardEvent) => {
    const key = event.key.toLowerCase()
    if (!(event.metaKey || event.ctrlKey) || event.altKey || (key !== 'z' && !(key === 'y' && event.ctrlKey))) return
    event.preventDefault()
    if (event.shiftKey || key === 'y') redo()
    else undo()
  }

  return (
    <div className="bt">
      <header className="bt__head">
        <h2 id={titleId} className="confirm__title">{t('chatTools.editor.title')}</h2>
        <IconButton label={t('common.action.close')} size="sm" onClick={() => requestClose.current()}>
          <X width={16} height={16} aria-hidden />
        </IconButton>
      </header>
      {asking && (
        <div className="cs-discard" role="group" aria-labelledby={`${id}-ask`}>
          <p id={`${id}-ask`} className="cs-discard__text">{t('chat.settings.unsaved')}</p>
          <button type="button" className="btn btn--ghost btn--sm" autoFocus onClick={() => setAsking(false)}>{t('chat.settings.keepEditing')}</button>
          <button type="button" className="btn btn--danger btn--sm" onClick={onClose}>{t('chat.settings.discard')}</button>
        </div>
      )}
      {offer ? (
        <>
          <div className="answer-editor__bar">
            <Segmented
              options={[{ value: 'new', label: t('chatTools.editor.offerNew') }, { value: 'diff', label: t('chatTools.editor.offerDiff') }]}
              value={offerView}
              onChange={setOfferView}
              label={t('chatTools.editor.offerView')}
              name={`${id}-offer`}
              size="sm"
            />
          </div>
          <div className="bt__body answer-editor__body">
            {offer.checks.length > 0 && (
              <div id={`${id}-checks`} className="answer-editor__check">
                {offer.checks.map((check) => <p key={check}>{check}</p>)}
              </div>
            )}
            {offer.text === passage && offerView === 'new' && <p className="answer-editor__same">{t('chatTools.editor.nothing')}</p>}
            {offerView === 'new' ? (
              <section className="answer-editor__offer" aria-label={t('chatTools.editor.offer')}><Markdown text={offer.text} /></section>
            ) : (
              <DiffView before={passage} after={offer.text} label={t('chatTools.editor.offer')} />
            )}
          </div>
          <footer className="bt__foot dc-foot">
            <button type="button" className="btn btn--ghost btn--sm" onClick={discard}>{t('chatTools.editor.discard')}</button>
            <button type="button" className="btn btn--primary btn--sm" autoFocus aria-describedby={offer.checks.length ? `${id}-checks` : undefined} onClick={take}>{t('chatTools.editor.take')}</button>
          </footer>
        </>
      ) : (
        <>
          <div className="answer-editor__scroll">
            {view === 'page' ? (
              <div className="answer-editor__view" onKeyDown={keys} {...steps.events}>
                <RichText ref={page} text={text} label={t('chatTools.editor.title')} locked={locked} onWrite={write} onMark={(from, to) => setMarked([from, to])} bar={bar} />
              </div>
            ) : (
              <div className="answer-editor__view" onKeyDown={keys} {...steps.events}>
                {bar()}
                <textarea
                  ref={area}
                  className="input answer-editor__text"
                  aria-label={t('chatTools.editor.title')}
                  value={text}
                  readOnly={locked}
                  onChange={(e) => write(e.target.value, e.target.selectionEnd, true)}
                  onSelect={(e) => !locked && setMarked([e.currentTarget.selectionStart, e.currentTarget.selectionEnd])}
                />
              </div>
            )}
            {error && <div className="answer-editor__error"><ErrorNote>{error}</ErrorNote></div>}
            <form
              className="answer-editor__ask"
              onSubmit={(e) => {
                e.preventDefault()
                void change(wish, wish)
              }}
            >
              <label htmlFor={`${id}-wish`} className="answer-editor__scope">
                <strong>{some ? t('chatTools.editor.onlyPassage') : t('chatTools.editor.whole')}</strong>
                <span>{some ? t('chatTools.editor.quote', { text: quoted.length > 90 ? `${quoted.slice(0, 90)}…` : quoted }) : t('chatTools.editor.howTo')}</span>
              </label>
              <div className="answer-editor__row">
                <input
                  id={`${id}-wish`}
                  ref={field}
                  className="input"
                  value={wish}
                  maxLength={2000}
                  placeholder={t('chatTools.editor.placeholder')}
                  disabled={saving}
                  onChange={(e) => setWish(e.target.value)}
                />
                {working ? (
                  <button type="button" className="btn btn--secondary" onClick={() => working.abort()}>
                    <Spinner size={14} /> {t('chatTools.editor.stop')}
                  </button>
                ) : (
                  <button type="submit" className="btn btn--secondary" disabled={!wish.trim() || saving}>{t('chatTools.editor.change')}</button>
                )}
              </div>
              <div className="answer-editor__quick">
                {QUICK.map((q) => (
                  <button key={q} type="button" className="chip" disabled={locked} onClick={() => void change(t(`chatTools.editor.ask.${q}`), '', q === 'simpler')}>
                    {t(`chatTools.editor.quick.${q}`)}
                  </button>
                ))}
              </div>
              <span className="sr-only" role="status">{comparing ? t('chatTools.editor.comparing') : working ? t('chatTools.editor.working') : ''}</span>
            </form>
          </div>
          <footer className="bt__foot dc-foot">
            <button type="button" className="btn btn--ghost btn--sm" onClick={() => requestClose.current()}>{t('common.action.cancel')}</button>
            <button type="button" className="btn btn--primary btn--sm" disabled={!dirty || locked || !text.trim()} onClick={() => void save()}>
              {saving && <Spinner size={13} />}
              {t('common.action.save')}
            </button>
          </footer>
        </>
      )}
    </div>
  )
}
