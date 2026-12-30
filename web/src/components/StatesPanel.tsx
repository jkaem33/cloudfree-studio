import { useState } from 'react'
import { useT } from '../i18n'
import { plain } from '../lib/plainText'
import { DiffView } from './DiffView'
import { ErrorNote } from './ui'
import './folder-agent.css'

export interface StateRow { id: string; title: string; when: string; files: string[] }
export interface StateFile {
  path: string
  /** null: no text, or no copy of it. */
  before: string | null
  after: string | null
  /** What happens to it, in words, if the difference does not say it. */
  note?: string
  /** Somebody else changed it since: it only goes back if the person ticks it. */
  changed?: boolean
}

/** A list of earlier states. Going back first shows what that changes. */
export function StatesPanel({ rows, busy, look, go, children }: {
  rows: StateRow[]
  busy: boolean
  look: (id: string) => Promise<StateFile[]>
  /** `also`: the ticked files that somebody else changed. Answers with what to say about it. */
  go: (id: string, also: string[]) => Promise<string>
  children?: React.ReactNode
}) {
  const t = useT()
  const [open, setOpen] = useState<{ id: string; files: StateFile[] } | null>(null)
  const [also, setAlso] = useState<string[]>([])
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')
  const [said, say] = useState('')
  async function run(task: () => Promise<void>) {
    setWorking(true)
    setError('')
    say('')
    try {
      await task()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setWorking(false)
    }
  }
  const off = busy || working
  return <details className="states">
    <summary>{t('agent.states.title')}{rows.length > 0 && ` (${rows.length})`}</summary>
    <p>{t(rows.length ? 'agent.states.hint' : 'agent.states.none')}</p>
    <p role="status" className="states__said">{plain(said)}</p>
    <ol className="states__list">
      {rows.map(row => <li key={row.id}>
        <span className="states__what"><strong>{row.title}</strong>
          <span>{row.when} · {row.files.length > 3 ? t('agent.states.files', { count: row.files.length }) : plain(row.files.join(', '))}</span></span>
        <button type="button" className="btn btn--secondary btn--sm" disabled={off} aria-expanded={open?.id === row.id} onClick={() => {
          setAlso([])
          if (open?.id === row.id) setOpen(null)
          else void run(async () => setOpen({ id: row.id, files: await look(row.id) }))
        }}>{t(open?.id === row.id ? 'agent.states.hide' : 'agent.states.look')}</button>
        {open?.id === row.id && <div className="states__look">
          {!open.files.length && <p>{t('agent.states.nothing')}</p>}
          {open.files.map(file => <section key={file.path}>
            <h4>{plain(file.path)}</h4>
            {file.note && <p>{plain(file.note)}</p>}
            {file.changed && <label><input type="checkbox" checked={also.includes(file.path)} disabled={off}
              onChange={e => setAlso(old => e.target.checked ? [...old, file.path] : old.filter(p => p !== file.path))} /> {t('agent.states.changed')}</label>}
            {file.before !== null && file.after !== null && file.before !== file.after &&
              <DiffView before={file.before} after={file.after} label={file.path} />}
          </section>)}
          {open.files.length > 0 && <>
            <button type="button" className="btn btn--primary" disabled={off || open.files.every(f => f.changed && !also.includes(f.path))}
              onClick={() => void run(async () => { const text = await go(row.id, also); setOpen(null); say(text) })}>{t('agent.states.go')}</button>
            <p>{t('agent.states.goHint')}</p>
          </>}
        </div>}
      </li>)}
    </ol>
    {error && <ErrorNote>{error}</ErrorNote>}
    {children}
  </details>
}
