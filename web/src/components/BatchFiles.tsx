import { useState } from 'react'
import { formatNumber, useT } from '../i18n'
import { changedFile, changedName, FORMATS, forModel, fromModel, type Changed, type Format } from '../lib/batchFiles'
import { downloadText } from '../lib/chatExport'
import { useDraft } from '../lib/drafts'
import { CHANGEABLE_FILES } from '../lib/readFiles'
import { runStep, STEP_CHARS, type StepRequest } from '../lib/step'
import type { Encoding } from '../lib/textFile'
import { useUndoable } from '../lib/undoable'
import { useUnsaved } from '../lib/unsaved'
import { errorText } from '../state/studio'
import { DiffView } from './DiffView'
import { FileField } from './FileField'
import { Go } from './ToolPane'

type Row = Changed & { cut?: StepRequest; edited?: boolean }
const MOST = 10

/** One instruction for several files. The files stay as they are; every result is looked at and saved as a new file. */
export function BatchFiles({ busy, blocked, profile, model, perform, progress, fail, read, children }: {
  busy: boolean
  blocked: React.ReactNode
  profile: string
  /** What the settings picked; without it the chosen chat model works. */
  model?: string
  /** 'own': the tool shows the result itself, the bar leads there. */
  perform: (task: (signal: AbortSignal) => Promise<void>, result?: 'own') => Promise<void>
  progress: (text: string) => void
  fail: (text: string) => void
  /** `encoding`: only of a text file. */
  read: (file: File, signal: AbortSignal) => Promise<{ text: string; encoding?: Encoding }>
  /** The further settings, between the button and the results. */
  children?: React.ReactNode
}) {
  const t = useT()
  const undoable = useUndoable()
  const [instruction, setInstruction] = useDraft('work.batch')
  const [chosen, choose] = useState<File[]>([])
  const [files, setFiles] = useState<Row[]>([])
  const [format, setFormat] = useState<Format>('same')
  const [saved, setSaved] = useState('')
  useUnsaved(files.some(file => file.edited))
  const update = (file: Row, change: Partial<Row>) => setFiles(old => old.map(row => row === file ? { ...row, ...change } : row))
  /** What stood here can come back: it may have been changed by hand. */
  function empty(what: 'gone' | 'replaced') {
    setSaved('')
    setFiles([])
    if (files.length) undoable(what, t('work.batch.result'), () => setFiles(now => [...files, ...now]))
  }

  async function transform(signal: AbortSignal) {
    empty('replaced')
    // a file that does not work costs only itself
    const refused = new Map<string, string[]>()
    for (const [i, file] of chosen.entries()) {
      signal.throwIfAborted()
      progress(t('work.batch.running', { n: i + 1, total: chosen.length, name: file.name }))
      try {
        const { text: found, encoding } = await read(file, signal), text = forModel(file.name, found)
        if (!text.trim()) throw Error(t('work.batch.noText'))
        if (text.length > STEP_CHARS) throw Error(t('work.batch.tooLong', { count: text.length, max: formatNumber(STEP_CHARS) }))
        const step = { text, instruction, profile, ...(model && { model }) }
        const answer = await runStep(step, signal)
        setFiles(old => [...old, {
          name: file.name, encoding, before: encoding ? found : text, cut: answer.truncated ? step : undefined,
          after: answer.truncated ? answer.text : fromModel(file.name, answer.text, text) }])
      } catch (e) {
        signal.throwIfAborted()
        const why = errorText(e)
        refused.set(why, [...refused.get(why) ?? [], file.name])
      }
    }
    if (refused.size) throw Error([...refused].map(([why, names]) => `${names.join(', ')}: ${why}`).join(' '))
  }

  async function save(rows: Row[], zip?: boolean) {
    const taken = new Set<string>(), made: { row: Row; name: string; data: Blob }[] = [], other: string[] = [], refused: string[] = []
    for (const row of rows) {
      try {
        const { data, other: changed } = await changedFile(row, format)
        const name = changedName(row, format, taken)
        made.push({ row, name, data })
        if (changed) other.push(name)
      } catch (e) { refused.push(rows.length > 1 ? `${row.name}: ${errorText(e)}` : errorText(e)) }
    }
    if (zip && made.length) {
      const pack = new (await import('jszip')).default()
      for (const { name, data } of made) pack.file(name, await data.arrayBuffer())
      downloadText(t('work.batch.zipName') + '.zip', await pack.generateAsync({ type: 'blob', compression: 'DEFLATE' }), 'application/zip')
    } else for (const { name, data } of made) downloadText(name, data, data.type)
    setFiles(old => old.map(row => made.some(one => one.row === row) ? { ...row, edited: false } : row))
    setSaved(other.length ? t('work.batch.otherEncoding', { names: other.join(', ') }) : '')
    if (refused.length) throw Error(refused.join(' '))
  }

  const why = blocked || chosen.length > MOST && t('work.batch.tooMany', { count: chosen.length, max: MOST }) || (!chosen.length || !instruction.trim()) && t('work.batch.need')
  return <div className="tool-form">
    <div className="tool-pair"><FileField label={t('work.batch.files')} accept={CHANGEABLE_FILES} multiple files={chosen} disabled={busy}
      onFiles={choose} onClear={() => choose([])} />
      <p className="tool-note">{t('work.batch.limit')}</p></div>
    <label>{t('work.batch.instruction')}
      <textarea rows={3} disabled={busy} maxLength={4000} value={instruction} placeholder={t('work.batch.placeholder')} onChange={event => setInstruction(event.target.value)} />
    </label>
    <Go label={chosen.length ? t('work.batch.go', { count: chosen.length }) : t('work.batch.goAll')} disabled={busy} why={why} onClick={() => void perform(transform, 'own')} />
    {children}
    {files.length > 0 && <section className="batch-results" data-result tabIndex={-1} aria-label={t('work.batch.result')}>
      <h4>{t('work.batch.result')}</h4>
      <p>{t('work.batch.copies')}</p>
      <div className="tool-row">
        <label>{t('work.batch.format')} <select value={format} onChange={event => { setFormat(event.target.value as Format); setSaved('') }}>
          {FORMATS.map(key => <option key={key} value={key}>{t(`work.batch.formats.${key}`)}</option>)}
        </select></label>
        {files.length > 1 && <button type="button" className="btn btn--primary btn--sm" disabled={busy} onClick={() => void perform(() => save(files, true))}>{t('work.batch.saveAll', { count: files.length })}</button>}
        <button type="button" className="btn btn--ghost btn--sm" disabled={busy} onClick={() => empty('gone')}>{t('work.batch.clear')}</button>
      </div>
      {saved && <p role="status">{saved}</p>}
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
        <button type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={() => void save([file]).catch(e => fail(errorText(e)))}>
          {t('work.batch.save', { name: changedName(file, format) })}</button>
      </details>)}
    </section>}
  </div>
}
