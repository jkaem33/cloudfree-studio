import { useEffect, useId, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { X } from 'lucide-react'
import { ApiError } from '../api/client'
import { shareApi, type ChatImportJob, type ImportChat } from '../api/share'
import { formatDate, useT } from '../i18n'
import { canTake, dateRange, firstChoice, importOpen } from '../lib/chatImport'
import { errorText } from '../state/studio'
import { FileField } from './FileField'
import { ErrorNote, IconButton, Spinner, useToastHost } from './ui'
import './chat-import.css'

const POLL_MS = 400
const ROWS = 200

const day = (at: string) => formatDate(at, { dateStyle: 'medium' })

/** Chats from ChatGPT, Claude and files: choose the file, choose the chats, take them over. Nothing is saved before. */
export function ChatImport({ onOpenChat }: { onOpenChat: (id: string) => void }) {
  const t = useT()
  const open = useSyncExternalStore(importOpen.subscribe, importOpen.get)
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  useToastHost(ref, open)
  /** While the file is on its way to the server. */
  const [sending, setSending] = useState<{ name: string; ctrl: AbortController } | null>(null)
  const [job, setJob] = useState<ChatImportJob | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [chosen, setChosen] = useState<Set<string>>(new Set())
  const jobRef = useRef(job)
  jobRef.current = job

  const focus = (selector: string) => requestAnimationFrame(() => (ref.current?.querySelector<HTMLElement>(selector) ?? ref.current)?.focus())
  /** Forgets the file, here and on the server. */
  const discard = () => {
    const now = jobRef.current
    sending?.ctrl.abort()
    setSending(null)
    setJob(null)
    if (now && now.state !== 'failed') void shareApi.discardImport(now.id).catch(() => {})
  }
  const close = () => {
    // a running import goes on: what is chosen is chosen
    if (jobRef.current?.state !== 'importing') discard()
    else setJob(null)
    setError(null)
    importOpen.set(false)
  }

  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) d.showModal()
    if (!open && d.open) d.close()
  }, [open])

  const arrived = (next: ChatImportJob) => {
    const before = jobRef.current?.state
    if (next.state === 'failed') {
      setError(next.error)
      setJob(null)
      focus('.file-field button')
      return
    }
    if (next.state === 'ready' && before !== 'ready') {
      setChosen(firstChoice(next))
      focus('.ci-found')
    }
    if (next.state === 'done' && before !== 'done') focus('.ci-done')
    setJob(next)
  }

  const working = job?.state === 'reading' || job?.state === 'importing'
  useEffect(() => {
    if (!working || !job) return
    let live = true
    const timer = window.setTimeout(async () => {
      try {
        const next = await shareApi.chatImport(job.id)
        if (live) arrived(next)
      } catch (err) {
        if (!live) return
        // the server restarted, or the file expired
        if (err instanceof ApiError && err.status === 404) {
          setError(errorText(err))
          setJob(null)
        } else setJob({ ...job }) // not reachable for a moment: ask again
      }
    }, POLL_MS)
    return () => {
      live = false
      window.clearTimeout(timer)
    }
  }, [job, working]) // eslint-disable-line react-hooks/exhaustive-deps

  const send = async (file: File) => {
    const ctrl = new AbortController()
    setError(null)
    setSending({ name: file.name, ctrl })
    focus('.ci-work')
    try {
      const next = await shareApi.sendExport(file, ctrl.signal)
      if (ctrl.signal.aborted) return void shareApi.discardImport(next.id).catch(() => {})
      setSending(null)
      arrived(next)
    } catch (err) {
      if (ctrl.signal.aborted) return
      setSending(null)
      setError(errorText(err))
      focus('.file-field button')
    }
  }
  const take = async () => {
    if (!job) return
    setError(null)
    try {
      arrived(await shareApi.takeChats(job.id, [...chosen]))
      focus('.ci-work')
    } catch (err) {
      setError(errorText(err))
    }
  }
  const again = () => {
    discard()
    setError(null)
    focus('.file-field button')
  }

  const name = sending?.name ?? job?.name ?? ''
  return (
    <dialog
      ref={ref}
      className="confirm bt-dialog cs-dialog ci"
      aria-labelledby={titleId}
      tabIndex={-1}
      onCancel={(e) => {
        if (e.target !== ref.current) return
        e.preventDefault()
        close()
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') e.stopPropagation()
      }}
    >
      {open && (
        <div className="bt">
          <header className="bt__head">
            <h2 id={titleId} className="confirm__title">{t('share.import.title')}</h2>
            <IconButton label={t('common.action.close')} size="sm" onClick={close}>
              <X width={16} height={16} aria-hidden />
            </IconButton>
          </header>
          <div className="bt__body cs-body cs-sec">
            {error && <ErrorNote>{error}</ErrorNote>}
            {sending || working ? (
              <div className="ci-work" tabIndex={-1}>
                <p role="status"><Spinner size={14} /> {t(sending ? 'share.import.copying' : job?.state === 'importing' ? 'share.import.storing' : 'share.import.reading', { name })}</p>
                {!sending && job && (
                  <>
                    <progress max={1} value={job.progress} aria-label={t('share.import.title')} />
                    <span>{t('share.import.percent', { n: Math.round(job.progress * 100) })}</span>
                  </>
                )}
                {job?.state !== 'importing' && <button type="button" className="btn btn--secondary btn--sm" onClick={again}>{t('common.action.cancel')}</button>}
              </div>
            ) : job?.state === 'ready' ? (
              <Preview job={job} chosen={chosen} setChosen={setChosen} />
            ) : job?.state === 'done' && job.result ? (
              <Done job={job} />
            ) : (
              <Start onFile={(file) => void send(file)} />
            )}
          </div>
          {job?.state === 'ready' && (
            <footer className="bt__foot ci-foot">
              <button type="button" className="btn btn--ghost btn--sm" onClick={again}>{t('share.import.otherFile')}</button>
              <button type="button" className="btn btn--primary btn--sm" disabled={!chosen.size} onClick={() => void take()}>
                {t('share.import.take', { count: chosen.size })}
              </button>
            </footer>
          )}
          {job?.state === 'done' && (
            <footer className="bt__foot ci-foot">
              <button type="button" className="btn btn--ghost btn--sm" onClick={again}>{t('share.import.otherFile')}</button>
              {job.result?.first && (
                <button type="button" className="btn btn--primary btn--sm" onClick={() => {
                  const first = job.result?.first
                  close()
                  if (first) onOpenChat(first)
                }}>
                  {t('share.import.openFirst')}
                </button>
              )}
            </footer>
          )}
        </div>
      )}
    </dialog>
  )
}

function Start({ onFile }: { onFile: (file: File) => void }) {
  const t = useT()
  return (
    <>
      <p className="cs-intro">{t('share.import.intro')}</p>
      <ul className="ci-how">
        {(['chatgpt', 'claude', 'files'] as const).map((from) => <li key={from}>{t(`share.import.how.${from}`)}</li>)}
      </ul>
      <FileField label={t('share.import.file')} accept=".zip,.json,.md,.markdown,.txt" files={[]} onFiles={([file]) => onFile(file)} />
      <p className="cs-intro">{t('share.import.local')}</p>
    </>
  )
}

function Preview({ job, chosen, setChosen }: { job: ChatImportJob; chosen: Set<string>; setChosen: (next: Set<string>) => void }) {
  const t = useT()
  const [filter, setFilter] = useState('')
  const [rows, setRows] = useState(ROWS)
  const chats = useMemo(() => job.chats ?? [], [job.chats])
  const range = useMemo(() => dateRange(chats), [chats])
  const wanted = filter.trim().toLowerCase()
  const shown = useMemo(() => (wanted ? chats.filter((c) => c.title.toLowerCase().includes(wanted)) : chats), [chats, wanted])
  const open = useMemo(() => shown.filter(canTake), [shown])
  const nothing = !chats.some(canTake)
  const toggle = (keys: string[], on: boolean) => {
    const next = new Set(chosen)
    for (const key of keys) {
      if (on) next.add(key)
      else next.delete(key)
    }
    setChosen(next)
  }
  return (
    <>
      <h3 className="ci-found" tabIndex={-1}>
        {range ? t('share.import.found', { count: chats.length, from: day(range[0]), to: day(range[1]) }) : t('share.import.foundUndated', { count: chats.length })}
      </h3>
      <LeftOut job={job} />
      {nothing && <p className="ci-note" role="note">{t('share.import.allHere')}</p>}
      <div className="ci-bar">
        {chats.length > 8 && (
          <input type="search" className="input" value={filter} placeholder={t('share.import.filter')} aria-label={t('share.import.filter')}
            onChange={(e) => { setFilter(e.target.value); setRows(ROWS) }} />
        )}
        <button type="button" className="btn btn--ghost btn--sm" disabled={!open.length} onClick={() => toggle(open.map((c) => c.key), true)}>{t('share.import.all')}</button>
        <button type="button" className="btn btn--ghost btn--sm" disabled={!chosen.size} onClick={() => toggle(shown.map((c) => c.key), false)}>{t('share.import.none')}</button>
      </div>
      <ul className="cs-list ci-list" aria-label={t('share.import.list')}>
        {shown.slice(0, rows).map((c) => <Row key={c.key} chat={c} on={chosen.has(c.key)} onChange={(on) => toggle([c.key], on)} />)}
      </ul>
      {!shown.length && <p className="cs-empty">{t('share.import.noMatch')}</p>}
      {shown.length > rows && (
        <button type="button" className="link-btn" onClick={() => setRows(rows + ROWS)}>{t('share.import.more', { count: Math.min(ROWS, shown.length - rows) })}</button>
      )}
      <p className="cs-intro">{t('share.import.foreign')}</p>
    </>
  )
}

function Row({ chat, on, onChange }: { chat: ImportChat; on: boolean; onChange: (on: boolean) => void }) {
  const t = useT()
  const at = chat.updated_at ?? chat.created_at
  const facts = [
    at && day(at),
    t('share.import.messages', { count: chat.messages }),
    chat.attachments > 0 && t('share.import.attachments', { count: chat.attachments }),
  ].filter(Boolean)
  return (
    <li>
      <label className="ci-row">
        <input type="checkbox" checked={on} disabled={!canTake(chat)} onChange={(e) => onChange(e.target.checked)} />
        <span className="ci-row__main">
          <span className="ci-row__title">{chat.title || t('share.import.untitled')}</span>
          <span className="ci-row__facts">
            {facts.join(' · ')}
            {chat.status !== 'new' && <span className="cs-badge">{t(`share.import.status.${chat.status}`)}</span>}
          </span>
        </span>
      </label>
    </li>
  )
}

/** What of the file does not come along, and why. */
function LeftOut({ job }: { job: ChatImportJob }) {
  const t = useT()
  const skipped = job.skipped ?? []
  const count = skipped.reduce((n, s) => n + s.count, 0)
  return (
    <>
      {count > 0 && (
        <details className="ci-left">
          <summary>{t('share.import.skipped', { count })}</summary>
          <ul>
            {skipped.map((s) => (
              <li key={s.reason}>
                {t(`share.import.reasons.${s.reason}`, { count: s.count })}
                {s.titles.length > 0 && <span className="ci-left__titles"> ({t('share.import.forExample', { titles: s.titles.slice(0, 5).join(', ') })})</span>}
              </li>
            ))}
          </ul>
        </details>
      )}
      {!!job.others && <p className="cs-intro">{t('share.import.others', { count: job.others, names: (job.other_names ?? []).join(', ') })}</p>}
    </>
  )
}

function Done({ job }: { job: ChatImportJob }) {
  const t = useT()
  const { imported, updated, replaced = 0, left, failed } = job.result!
  return (
    <div className="ci-done" tabIndex={-1} role="status">
      {(imported > 0 || !updated) && <p><strong>{t('share.import.done.imported', { count: imported })}</strong></p>}
      {updated > 0 && <p>{t('share.import.done.updated', { count: updated })}</p>}
      {replaced > 0 && <p>{t('share.import.done.replaced', { count: replaced })}</p>}
      {left > 0 && <p>{t('share.import.done.left', { count: left })}</p>}
      {failed > 0 && <ErrorNote>{t('share.import.done.failed', { count: failed })}</ErrorNote>}
      {imported > 0 && <p>{t('share.import.done.where')}</p>}
      <LeftOut job={job} />
    </div>
  )
}
