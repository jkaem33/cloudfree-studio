import { useEffect, useId, useRef, useState } from 'react'
import type { ThemedToken } from 'shiki/core'
import { Eye, Play, X } from 'lucide-react'
import { formatDate, useT } from '../i18n'
import { downloadText } from '../lib/chatExport'
import { fileText, MAX_CHARS, MAX_FILES, openFile, propose, readFile, type CodeFile, type LineComment } from '../lib/codeFiles'
import { addState, before, type CodeState } from '../lib/codeStates'
import { useDraft } from '../lib/drafts'
import { leaveOut, type Place } from '../lib/editBlocks'
import { shortPrompt } from '../lib/format'
import { cachedHighlight, highlight, HIGHLIGHT_MAX_CHARS } from '../lib/highlight'
import { runDocument, type OtherFile } from '../lib/htmlRun'
import { useUndoable } from '../lib/undoable'
import { useUnsaved } from '../lib/unsaved'
import { FileField } from './FileField'
import { HtmlRun } from './HtmlRun'
import { HtmlPreview } from './Markdown'
import { ModelsButton } from './ModelsButton'
import { ProposalReview } from './ProposalReview'
import { StatesPanel } from './StatesPanel'
import { Go } from './ToolPane'
import { useCopyAllowed } from './ui'

const language = (name: string) => name.split('.').at(-1)

/** Colours for the editor. While a newer text is being coloured, unchanged lines keep theirs. */
function useColours(code: string, lang: string | undefined): (ThemedToken[] | null)[] {
  const [done, setDone] = useState(() => ({ code, lang, lines: cachedHighlight(code, lang) }))
  useEffect(() => {
    let live = true
    // after a pause in typing, not for every letter
    const timer = window.setTimeout(() => {
      void highlight(code, lang).then(lines => { if (live) setDone({ code, lang, lines }) })
    }, 120)
    return () => { live = false; window.clearTimeout(timer) }
  }, [code, lang])
  const now = code.split('\n')
  if (!done.lines || done.lang !== lang) return now.map(() => null)
  const old = done.code.split('\n'), shift = old.length - now.length
  return now.map((line, i) => (old[i] === line ? done.lines![i] : old[i + shift] === line ? done.lines![i + shift] : null) ?? null)
}

function Editor({ file, readOnly, change }: { file: CodeFile; readOnly: boolean; change: (text: string) => void }) {
  const t = useT()
  const lines = file.text.split('\n')
  const colours = useColours(file.text, language(file.name))
  return <div className="code-editor">
    <pre className="code-editor__no" aria-hidden="true">{lines.map((_, i) => i + 1).join('\n')}</pre>
    <div className="code-editor__text">
      {/* a long file without colours is one piece: thousands of lines would make typing slow */}
      <pre aria-hidden="true">{file.text.length > HIGHLIGHT_MAX_CHARS ? file.text + '\n' : lines.map((line, i) => <span key={i}>
        {colours[i]?.map((token, n) => <span key={n} style={{ color: token.color }}>{token.content}</span>) ?? line}{'\n'}
      </span>)}</pre>
      <textarea wrap="off" spellCheck={false} autoCapitalize="off" autoCorrect="off" readOnly={readOnly} value={file.text}
        aria-label={t('work.code.editor', { name: file.name })} onChange={e => change(e.target.value)}
        onKeyDown={e => {
          if (e.key !== 'Enter' || e.shiftKey || e.metaKey || e.ctrlKey || e.altKey || e.nativeEvent.isComposing || readOnly) return
          // the new line starts where the current one does; insertText keeps the browser's undo
          const { value, selectionStart } = e.currentTarget
          const indent = /^[ \t]*/.exec(value.slice(value.lastIndexOf('\n', selectionStart - 1) + 1, selectionStart))![0]
          if (indent && document.execCommand?.('insertText', false, '\n' + indent)) e.preventDefault()
        }} />
    </div>
  </div>
}

/** Several open files with line numbers and colours. The model only proposes; every file is accepted or rejected by the person. */
export function CodeArea({ busy, blocked, canInstall, model, perform, progress }: {
  busy: boolean
  /** Why the model may not work here, null: it may. */
  blocked: string | null
  /** The Models page can change that. */
  canInstall?: boolean
  model?: string
  perform: (task: (signal: AbortSignal) => Promise<void>) => Promise<void>
  progress: (text: string) => void
}) {
  const t = useT()
  const undoable = useUndoable()
  const id = useId()
  const [files, setFiles] = useState<CodeFile[]>([])
  const [shown, show] = useState('')
  const [fresh, setFresh] = useDraft('work.file')
  const [task, setTask] = useDraft('work.code')
  useUnsaved(files.some(f => f.text !== f.saved))
  const [said, say] = useState('')
  const [states, setStates] = useState<CodeState[]>([])
  /** The page of an HTML file, still or running: as it was when the person asked for it. */
  const [page, setPage] = useState<{ name: string; running: boolean; code: string; others: OtherFile[] } | null>(null)
  const mayRun = useCopyAllowed() // not in Enterprise
  const panel = useRef<HTMLDivElement>(null)
  const file = files.find(f => f.name === shown) ?? files[0]
  const patch = (name: string, changes: Partial<CodeFile>) => setFiles(old => old.map(f => f.name === name ? { ...f, ...changes } : f))

  function add(added: CodeFile[]) {
    say('')
    if (files.length + added.length > MAX_FILES || added.some(f => f.text.length > MAX_CHARS || f.text.includes('\0'))) throw Error(t('work.code.limit'))
    if (new Set([...files, ...added].map(f => f.name)).size < files.length + added.length) throw Error(t('work.code.taken'))
    setFiles([...files, ...added])
    show(added[0].name)
  }
  function close(name: string) {
    const gone = files.find(f => f.name === name)!
    const at = files.indexOf(gone), rest = files.filter(f => f !== gone)
    setFiles(rest)
    show((rest[at] ?? rest[at - 1])?.name ?? '')
    if (gone.text !== gone.saved) undoable('gone', name, () => {
      setFiles(old => old.some(f => f.name === name) ? old : [...old.slice(0, at), gone, ...old.slice(at)])
      show(name)
    })
    requestAnimationFrame(() => panel.current?.querySelector<HTMLElement>('[role=tab][aria-selected=true], button')?.focus())
  }
  const ask = (chosen: CodeFile[]) => perform(async signal => {
    say('')
    for (const one of chosen) {
      progress(t('work.code.working', { name: one.name }))
      const proposal = await propose(one, task, signal, { model, part: (n, total) => progress(t('agent.code.part', { name: one.name, n, total })) })
      if (proposal === one.text) say(t('work.code.noChange', { name: one.name }))
      else { patch(one.name, { proposal }); show(one.name) }
    }
  })
  /** The model corrects its proposal. What the person had unticked is not in it any more. */
  const revise = (one: CodeFile, comments: LineComment[], left: Place[]) => perform(async signal => {
    const { name, text, proposal } = one
    say('')
    progress(t('work.code.working', { name }))
    const base = leaveOut(text, proposal!, left)
    const next = await propose(one, task, signal, { model, base, comments, part: (n, total) => progress(t('agent.code.part', { name, n, total })) })
    patch(name, { proposal: next === text ? undefined : next })
    say(t(next === base ? 'work.code.noChange' : 'agent.code.revised', { name }))
  })
  const remember = (what: Omit<CodeState, 'id' | 'at'>) => setStates(old => addState(old, { ...what, at: new Date().toISOString() }))
  const when = (at: string) => formatDate(at, { dateStyle: 'medium', timeStyle: 'short' })
  async function goBack(id: number) {
    const state = states.find(s => s.id === id)!, rows = before(states, id, files)
    remember({ back: state.at, task: '', files: rows.map(r => ({ name: r.name, text: r.before })) })
    setFiles(old => old.map(f => { const row = rows.find(r => r.name === f.name); return row ? { ...f, text: row.after, proposal: undefined, undo: undefined } : f }))
    say('')
    return t('agent.states.done', { when: when(state.at) })
  }
  const others = () => files.filter(f => f !== file).map(f => ({ name: f.name, text: f.text }))
  const open = (running: boolean) => setPage({ name: file.name, running, code: file.text, others: others() })
  function decide(accepted: boolean, left: Place[] = []) {
    const { name, text, proposal } = file
    patch(name, accepted ? { text: leaveOut(text, proposal!, left), undo: text, proposal: undefined } : { proposal: undefined })
    if (accepted) remember({ task, files: [{ name, text }] })
    say(t(accepted ? 'work.code.accepted' : 'work.code.rejected', { name }))
    // on to the next file with a proposal, otherwise back to the editor
    const next = files.find(f => f.name !== name && f.proposal !== undefined)
    if (next) show(next.name)
    requestAnimationFrame(() => panel.current?.querySelector<HTMLElement>(next ? '.code-proposal h4' : 'textarea')?.focus({ preventScroll: !next }))
  }
  const asking = busy || !!blocked || !task.trim() || files.some(f => f.proposal !== undefined)
  const isPage = !!file && /\.x?html?$/i.test(file.name)
  const shownPage = isPage && file.proposal === undefined && page?.name === file.name ? page : null
  return <section className="text-tool" ref={panel}>
    <header className="tool-head"><h3>{t('work.code.title')}</h3><p>{t('work.code.hint')}</p></header>
    <div className="tool-row code-open">
      <FileField label={t('work.code.open')} multiple disabled={busy} files={file ? undefined : []}
        onFiles={chosen => void perform(async () => add(await Promise.all(chosen.map(async f => {
          return openFile(f.name, f.size > MAX_CHARS * 4 ? '\0' : await readFile(f))
        }))))} />
      {!file && <span className="tool-note">{t('work.code.or')}</span>}
      <input type="text" aria-label={t('work.code.name')} placeholder={t('work.code.name')} maxLength={100} value={fresh} onChange={e => setFresh(e.target.value)} />
      <button type="button" className="btn btn--secondary btn--sm" disabled={busy || !fresh.trim()}
        onClick={() => void perform(async () => { add([openFile(fresh.trim(), '')]); setFresh('') })}>{t('work.code.create')}</button>
    </div>
    {file && <>
      <div className="code-tabs" role="tablist" aria-label={t('work.code.files')} onKeyDown={e => {
        const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key]
        if (!step) return
        e.preventDefault()
        const next = files[(files.indexOf(file) + step + files.length) % files.length]
        show(next.name)
        requestAnimationFrame(() => panel.current?.querySelector<HTMLElement>('[role=tab][aria-selected=true]')?.focus())
      }}>
        {files.map(f => <button key={f.name} type="button" role="tab" id={id + encodeURIComponent(f.name)} aria-selected={f === file} aria-controls={id}
          tabIndex={f === file ? 0 : -1} className="btn btn--secondary btn--sm" onClick={() => show(f.name)}>
          {f.name}{f.text !== f.saved && ' · ' + t('work.code.changed')}{f.proposal !== undefined && ' · ' + t('models.workspace.preview')}
        </button>)}
      </div>
      <div className="code-work" data-proposal={file.proposal !== undefined || undefined}>
      <div role="tabpanel" id={id} aria-labelledby={id + encodeURIComponent(file.name)}>
        {file.proposal === undefined
          ? shownPage?.running ? <HtmlRun code={shownPage.code} others={shownPage.others} onStop={() => setPage(null)} onAgain={() => open(true)}
              onError={text => { setTask(t('agent.code.fixTask', { text })); setPage(null) }} />
          : shownPage ? <HtmlPreview code={runDocument(shownPage.code, shownPage.others, false).page} />
          // own typing ends the quick way back: it would take the typed text along
          : <Editor key={file.name} file={file} readOnly={busy} change={text => patch(file.name, { text, undo: undefined })} />
          : <div className="code-proposal">
              <h4 tabIndex={-1}>{t('work.code.proposal', { name: file.name })}</h4>
              <ProposalReview key={file.name + '\n' + file.proposal} before={file.text} after={file.proposal} label={t('work.code.proposal', { name: file.name })}
                busy={busy} maySend={!blocked} onAccept={left => decide(true, left)} onReject={() => decide(false)}
                onSend={(comments, left) => void revise(file, comments, left)} />
            </div>}
        <div className="library-tools">
          <button type="button" className="btn btn--secondary btn--sm" disabled={file.proposal !== undefined}
            onClick={() => { downloadText(file.name, fileText(file), 'text/plain;charset=utf-8'); patch(file.name, { saved: file.text }) }}>{t('work.code.save')}</button>
          {file.undo !== undefined && file.proposal === undefined && <button type="button" className="btn btn--ghost btn--sm" disabled={busy}
            onClick={() => {
              remember({ task: '', back: new Date().toISOString(), files: [{ name: file.name, text: file.text }] })
              patch(file.name, { text: file.undo, undo: undefined })
            }}>{t('work.code.undo')}</button>}
          {isPage && file.proposal === undefined && !!file.text.trim() && <>
            <button type="button" className="btn btn--secondary btn--sm" aria-pressed={!!shownPage && !shownPage.running}
              onClick={() => shownPage && !shownPage.running ? setPage(null) : open(false)}><Eye size={14} aria-hidden /> {t('agent.code.still')}</button>
            {mayRun && <button type="button" className="btn btn--secondary btn--sm" aria-pressed={!!shownPage?.running} title={t('agent.run.startTitle')}
              onClick={() => shownPage?.running ? setPage(null) : open(true)}><Play size={14} aria-hidden /> {t('agent.run.start')}</button>}
          </>}
          <button type="button" className="btn btn--ghost btn--sm" disabled={busy} aria-label={t('work.code.close', { name: file.name })}
            onClick={() => close(file.name)}><X size={14} aria-hidden /> {t('models.workspace.close')}</button>
        </div>
      </div>
      <div className="tool-form code-task">
        <label>{t('work.code.task')}
          <textarea rows={3} maxLength={3000} value={task} disabled={busy} placeholder={t('work.code.taskExample')} onChange={e => setTask(e.target.value)} />
        </label>
        <Go label={t('work.code.ask')} disabled={busy} onClick={() => void ask([file])}
          why={blocked ? <>{blocked} {canInstall && <ModelsButton purpose="chat" />}</> : files.some(f => f.proposal !== undefined) ? t('work.code.decideFirst') : !task.trim() && t('work.code.needTask')}>
          {files.length > 1 && <button type="button" className="btn btn--secondary" disabled={asking} onClick={() => void ask(files)}>{t('work.code.all')}</button>}
        </Go>
      </div>
      </div>
    </>}
    <p role="status">{said}</p>
    {states.length > 0 && <StatesPanel busy={busy} rows={[...states].reverse().map(s => ({
      id: String(s.id), when: when(s.at), files: s.files.map(f => f.name),
      title: s.back ? t('agent.states.back', { when: when(s.back) }) : t('agent.states.before', { what: shortPrompt(s.task, 120) }),
    }))} look={async id => before(states, Number(id), files).map(f => ({ path: f.name, before: f.before, after: f.after }))} go={id => goBack(Number(id))} />}
  </section>
}
