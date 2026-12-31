import { useState } from 'react'
import { useT } from '../i18n'
import { downloadText } from '../lib/chatExport'
import { useDraft } from '../lib/drafts'
import { runStep, type StepRequest } from '../lib/step'
import { useUnsaved } from '../lib/unsaved'
import { DiffView } from './DiffView'
import { FileField } from './FileField'
import { Go } from './ToolPane'

type Changed = { name: string; before: string; after: string; cut?: StepRequest; edited?: boolean }
const FORMATS = ['txt', 'md', 'json', 'csv']

/** One instruction for several text files. The files stay as they are; every result is looked at and saved as a copy. */
export function BatchFiles({ busy, blocked, profile, model, perform, progress, fail, children }: {
  busy: boolean
  blocked: React.ReactNode
  profile: string
  /** What the settings picked; without it the chosen chat model works. */
  model?: string
  /** 'own': the tool shows the result itself, the bar leads there. */
  perform: (task: (signal: AbortSignal) => Promise<void>, result?: 'own') => Promise<void>
  progress: (text: string) => void
  fail: (text: string) => void
  /** The further settings, between the button and the results. */
  children?: React.ReactNode
}) {
  const t = useT()
  const [instruction, setInstruction] = useDraft('work.batch')
  const [chosen, choose] = useState<File[]>([])
  const [files, setFiles] = useState<Changed[]>([])
  const [format, setFormat] = useState('txt')
  useUnsaved(files.some(file => file.edited))
  const update = (file: Changed, change: Partial<Changed>) => setFiles(old => old.map(row => row === file ? { ...row, ...change } : row))

  async function transform(signal: AbortSignal) {
    if (chosen.length > 10 || chosen.reduce((sum, file) => sum + file.size, 0) > 500_000) throw Error(t('models.workspace.batchHelp'))
    setFiles([])
    for (const file of chosen) {
      signal.throwIfAborted()
      const before = await file.text()
      if (before.includes('\0') || before.length > 100_000) throw Error(t('models.workspace.batchHelp'))
      progress(file.name)
      const step = { text: before, instruction, profile, ...(model && { model }) }
      const answer = await runStep(step, signal)
      setFiles(old => [...old, { name: file.name, before, after: answer.text, cut: answer.truncated ? step : undefined }])
    }
  }

  return <div className="tool-form">
    <div className="tool-pair"><FileField label={t('work.batch.files')} accept=".txt,.json,.css,.md,.csv,.ts,.js,.py" multiple files={chosen} disabled={busy}
      onFiles={choose} onClear={() => choose([])} />
      <p className="tool-note">{t('work.batch.limit')}</p></div>
    <label>{t('work.batch.instruction')}
      <textarea rows={3} disabled={busy} maxLength={4000} value={instruction} placeholder={t('work.batch.placeholder')} onChange={event => setInstruction(event.target.value)} />
    </label>
    <Go label={chosen.length ? t('work.batch.go', { count: chosen.length }) : t('work.batch.goAll')} disabled={busy} why={blocked || (!chosen.length || !instruction.trim()) && t('work.batch.need')} onClick={() => void perform(transform, 'own')} />
    {children}
    {files.length > 0 && <section className="batch-results" data-result tabIndex={-1} aria-label={t('work.batch.result')}>
      <div className="tool-row">
        <h4>{t('work.batch.result')}</h4>
        <label>{t('models.workspace.fileFormat')} <select value={format} onChange={event => setFormat(event.target.value)}>
          {FORMATS.map(ext => <option key={ext}>{ext}</option>)}
        </select></label>
        <button type="button" className="btn btn--ghost btn--sm" disabled={busy} onClick={() => setFiles([])}>{t('work.batch.clear')}</button>
      </div>
      {files.map((file, i) => <details key={i} open={!i}>
        <summary>{file.name}</summary>
        <DiffView before={file.before} after={file.after} label={file.name} />
        {file.cut && <><p className="result-cut">{t('work.cut.note')}</p>
          <button type="button" className="btn btn--primary btn--sm" disabled={busy} onClick={() => void perform(async signal => {
            const answer = await runStep(file.cut!, signal, file.after)
            update(file, { after: answer.text, cut: answer.truncated ? file.cut : undefined })
          })}>{t('work.cut.go')}</button></>}
        <label>{t('work.batch.edit')}
          <textarea rows={6} value={file.after} onChange={event => update(file, { after: event.target.value, cut: undefined, edited: true })} />
        </label>
        <button type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={() => {
          if (format === 'json') { try { JSON.parse(file.after) } catch { return fail(t('work.error.json')) } }
          downloadText(file.name + '.studio.' + format, file.after, 'text/plain')
          update(file, { edited: false })
        }}>{t('models.workspace.saveCopy')} · {format}</button>
      </details>)}
    </section>}
  </div>
}
