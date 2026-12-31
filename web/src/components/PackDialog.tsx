import { useCallback, useEffect, useId, useState, type ReactNode } from 'react'
import { Download, Lock, TriangleAlert, Undo2 } from 'lucide-react'
import { json, request } from '../api/client'
import { downloadText } from '../lib/chatExport'
import { redactDraft } from '../lib/redact'
import { SHORTCUTS, keyNames } from '../lib/shortcuts'
import { dateFormat, t, useT } from '../i18n'
import { errorText } from '../state/studio'
import { FileField } from './FileField'
import { MoreDialog } from './MoreDialog'
import { ErrorNote, Segmented, Spinner, useToast } from './ui'

interface Undo { at: string; name: string; count: number }
interface Contents {
  sections: { id: string; name: string; items: { key: string; name: string; text: string }[] }[]
  undo: Undo | null
}
type Choice = 'add' | 'keep' | 'replace' | 'both'
/** `on`: yours is a skill that is switched on; replacing switches it off. */
interface PreviewItem { name: string; text: string; state: 'new' | 'same' | 'exists'; here: string | null; on?: boolean }
/** `names`: those that found no room, `more` of them only counted. */
interface Left { section: string; name: string; reason: string; names?: string[]; more?: number }
export interface Preview {
  token: string
  name: string
  note: string
  studio: string
  created_at: string | null
  /** `room`: so many new ones still fit, of `max`. */
  sections: { id: string; name: string; both: boolean; items: PreviewItem[]; max?: number; room?: number }[]
  left: Left[]
}
interface Entry { section: string; name: string; do?: 'added' | 'replaced'; off?: boolean }
interface Result { added: number; replaced: number; failed: Left[]; done?: Entry[]; mine?: Entry[] }

/** What an import or its undo did. The page loads again in between, so that every list on it is new. */
const RESULT = 'studio.pack.result'
export type PackResult = { imported: Result } | { undone: number; kept: string[] }
export function packResult(): PackResult | null {
  try {
    return JSON.parse(sessionStorage.getItem(RESULT) ?? 'null') as PackResult | null
  } catch {
    return null
  }
}
function reloadWith(result: PackResult) {
  try {
    sessionStorage.setItem(RESULT, JSON.stringify(result))
  } catch {
    /* only the message about it is missing then */
  }
  window.location.reload()
}

/** "chat.find: mod+j" as the shortcut list says it. */
function shortcutLines(text: string): string {
  return text.split('\n').map((line) => {
    const [id, keys] = line.split(': ')
    const known = SHORTCUTS.find((s) => s.id === id)
    return known ? `${t(known.text)}: ${keys === '–' ? t('appMore.keys.none') : keyNames(keys).join(' ')}` : line
  }).join('\n')
}

function Text({ section, text, label }: { section: string; text: string; label: string }) {
  if (!text) return null
  return (
    <details className="pk-text">
      <summary>{label}</summary>
      <pre tabIndex={0}>{section === 'shortcuts' ? shortcutLines(text) : text}</pre>
    </details>
  )
}

const save = (path: string, body: unknown) => json(path, { method: 'POST', body: JSON.stringify(body) })
/** What the page has changed and not yet handed over belongs to the lists of the server as well. */
const flushed = () => window.studioFlush?.() ?? Promise.resolve()

export function PackDialog({ result, onClose }: { result: PackResult | null; onClose: () => void }) {
  const tr = useT()
  const [page, setPage] = useState<'export' | 'import'>(result ? 'import' : 'export')
  const [contents, setContents] = useState<Contents | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    try {
      await flushed()
      setContents(await json<Contents>('/api/pack'))
      setError(null)
    } catch (err) {
      setError(errorText(err))
    }
  }, [])
  useEffect(() => { void load() }, [load])
  useEffect(() => { try { sessionStorage.removeItem(RESULT) } catch { /* nothing kept */ } }, [])

  const run = async (work: () => Promise<void>) => {
    setBusy(true)
    setError(null)
    try {
      await work()
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <MoreDialog wide title={tr('appMore.pack.title')} onClose={onClose}>
      <div className="us-bar">
        <Segmented
          name="pack-page"
          size="sm"
          label={tr('appMore.pack.title')}
          value={page}
          onChange={setPage}
          options={[{ value: 'export', label: tr('appMore.pack.export') }, { value: 'import', label: tr('appMore.pack.import') }]}
        />
      </div>
      {error && <ErrorNote onRetry={contents ? undefined : () => void load()}>{error}</ErrorNote>}
      {page === 'export'
        ? contents ? <Export contents={contents} busy={busy} run={run} /> : !error && <p className="us-wait"><Spinner size={16} /></p>
        : <Import undo={contents?.undo ?? null} result={result} busy={busy} run={run} />}
    </MoreDialog>
  )
}

type Run = (work: () => Promise<void>) => Promise<void>

function Export({ contents, busy, run }: { contents: Contents; busy: boolean; run: Run }) {
  const tr = useT()
  const toast = useToast()
  const id = useId()
  const [name, setName] = useState('')
  const [note, setNote] = useState('')
  const [chosen, setChosen] = useState<ReadonlySet<string>>(new Set())
  const sections = contents.sections.filter((s) => s.items.length)
  const mark = (keys: string[], on: boolean) => setChosen((old) => {
    const next = new Set(old)
    for (const key of keys) if (on) next.add(key); else next.delete(key)
    return next
  })
  if (!sections.length) return <><p className="bk__text">{tr('appMore.pack.openHint')}</p><p className="us-empty">{tr('appMore.pack.nothing')}</p></>

  const write = () => run(async () => {
    const res = await request('/api/pack/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, note, chosen: Object.fromEntries(sections.map((s) => [s.id, s.items.map((i) => i.key).filter((k) => chosen.has(k))])) }),
    })
    const file = decodeURIComponent(res.headers.get('content-disposition')?.match(/filename\*=UTF-8''([^;]+)/)?.[1] ?? 'studio.cfspack')
    downloadText(file, await res.text(), 'application/json')
    toast(tr('appMore.pack.written', { file }))
  })

  return (
    <>
      <p className="bk__text">{tr('appMore.pack.exportHint')}</p>
      {sections.map((s) => {
        const keys = s.items.map((i) => i.key)
        const all = keys.every((k) => chosen.has(k))
        return (
          <fieldset key={s.id} className="pk-sec">
            <legend>{s.name}</legend>
            {s.items.length > 1 && (
              <button type="button" className="link-btn pk-sec__all" onClick={() => mark(keys, !all)}>{tr(all ? 'appMore.pack.none' : 'appMore.pack.all')}</button>
            )}
            <ul>
              {s.items.map((item) => (
                <li key={item.key}>
                  <label className="bt-check">
                    <input type="checkbox" checked={chosen.has(item.key)} onChange={(e) => mark([item.key], e.target.checked)} />
                    <span>{item.name}</span>
                  </label>
                  {redactDraft(item.text) !== item.text && <p className="pk-warn"><TriangleAlert width={14} height={14} aria-hidden /> {tr('appMore.pack.personal')}</p>}
                  <Text section={s.id} text={item.text} label={tr('appMore.pack.show')} />
                </li>
              ))}
            </ul>
          </fieldset>
        )
      })}
      <p className="pk-never"><Lock width={15} height={15} aria-hidden /> {tr('appMore.pack.never')}</p>
      <div className="pk-fields">
        <label htmlFor={`${id}-n`}>{tr('appMore.pack.name')}</label>
        <input id={`${id}-n`} className="input" maxLength={80} value={name} onChange={(e) => setName(e.target.value)} />
        <label htmlFor={`${id}-t`}>{tr('appMore.pack.note')}</label>
        <textarea id={`${id}-t`} className="input" rows={2} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} />
      </div>
      <button type="button" className="btn btn--primary" disabled={!chosen.size || busy} onClick={() => void write()}>
        {busy ? <Spinner size={15} /> : <Download width={16} height={16} aria-hidden />}
        {chosen.size ? tr('appMore.pack.write', { count: chosen.size }) : tr('appMore.pack.choose')}
      </button>
    </>
  )
}

const first = (item: PreviewItem): Choice => (item.state === 'new' ? 'add' : 'keep')

function Import({ undo, result, busy, run }: { undo: Undo | null; result: PackResult | null; busy: boolean; run: Run }) {
  const tr = useT()
  const [preview, setPreview] = useState<Preview | null>(null)
  const [choices, setChoices] = useState<Record<string, Choice[]>>({})
  const [skillsOn, setSkillsOn] = useState(false)
  const read = (file: File) => run(async () => {
    setPreview(null)
    // the server says the same; a video chosen by mistake need not travel there first
    if (file.size > 2 * 1024 * 1024) throw Error(tr('appMore.pack.tooBig'))
    await flushed()
    const next = await json<Preview>('/api/pack/read', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: file })
    setPreview(next)
    setSkillsOn(false)
    setChoices(Object.fromEntries(next.sections.map((s) => [s.id, s.items.map(first)])))
  })
  const choose = (section: string, at: number, choice: Choice) =>
    setChoices((old) => ({ ...old, [section]: old[section].map((c, n) => (n === at ? choice : c)) }))
  const count = Object.values(choices).flat().filter((c) => c !== 'keep').length

  const apply = () => run(async () => {
    await flushed()
    if (!preview) return
    const done = (await save('/api/pack/apply', { token: preview.token, choices, skills_on: skillsOn })) as Result
    // the page is new afterwards: all that is missing is said there by name
    const mine = preview.sections.flatMap((s) => s.items.filter((item, n) => item.state === 'exists' && choices[s.id][n] === 'keep').map(({ name }) => ({ section: s.name, name })))
    reloadWith({ imported: { ...done, failed: [...done.failed, ...preview.left], mine } })
  })
  const met = preview?.sections.flatMap((s) => s.items.filter((item) => item.state === 'exists')).length ?? 0
  const chooseAll = (choice: 'keep' | 'replace') => setChoices((old) => Object.fromEntries(
    (preview?.sections ?? []).map((s) => [s.id, s.items.map((item, n) => (item.state === 'exists' ? choice : old[s.id][n]))]),
  ))
  const takeBack = () => run(async () => {
    await flushed()
    reloadWith((await save('/api/pack/undo', {})) as { undone: number; kept: string[] })
  })

  return (
    <>
      {result && !preview && <Done result={result} />}
      {undo && !preview && (
        <div className="pk-undo">
          <span>
            {tr('appMore.pack.last', {
              name: undo.name || tr('appMore.pack.unnamed'),
              date: dateFormat({ dateStyle: 'medium', timeStyle: 'short' }).format(new Date(undo.at)),
            })}
          </span>
          <button type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={() => void takeBack()}>
            <Undo2 width={15} height={15} aria-hidden /> {tr('appMore.pack.undo')}
          </button>
        </div>
      )}
      {result && !preview && 'imported' in result && <Names result={result.imported} />}
      <p className="bk__text">{tr('appMore.pack.importHint')}</p>
      <FileField label={tr('appMore.pack.file')} files={[]} accept=".cfspack,application/json" disabled={busy} onFiles={(files) => void read(files[0])} />
      {busy && !preview && <p className="us-wait"><Spinner size={16} /></p>}
      {preview && (
        <>
          <div className="pk-head" role="status">
            <h3>{preview.name || tr('appMore.pack.unnamed')}</h3>
            <p className="bt-sub">
              {[preview.studio && tr('appMore.pack.from', { version: preview.studio }), dateOf(preview.created_at)].filter(Boolean).join(', ')}
            </p>
            {preview.note && <blockquote>{preview.note}</blockquote>}
          </div>
          <p className="pk-warn pk-warn--box"><TriangleAlert width={16} height={16} aria-hidden /> <span>{tr('appMore.pack.foreign')}</span></p>
          <LeftOut left={preview.left} />
          {met > 1 && (
            <div className="pk-undo">
              <span>{tr('appMore.pack.exist', { count: met })}</span>
              <span className="pk-bulk">
                <button type="button" className="btn btn--secondary btn--sm" onClick={() => chooseAll('keep')}>{tr('appMore.pack.allMine')}</button>
                <button type="button" className="btn btn--secondary btn--sm" onClick={() => chooseAll('replace')}>{tr('appMore.pack.allTheirs')}</button>
              </span>
            </div>
          )}
          {preview.sections.map((s) => (
            <fieldset key={s.id} className="pk-sec">
              <legend>{s.name}</legend>
              <Room section={s} choices={choices[s.id]} />
              {s.id === 'instruction' && <p className="bt-sub">{tr('appMore.pack.instructionHint')}</p>}
              <ul>
                {s.items.map((item, n) => (
                  <Row key={n} section={s.id} both={s.both} item={item} choice={choices[s.id][n]} onChoose={(c) => choose(s.id, n, c)} />
                ))}
              </ul>
              {s.id === 'skills' && (
                <label className="bt-check">
                  <input type="checkbox" checked={skillsOn} onChange={(e) => setSkillsOn(e.target.checked)} />
                  {tr('appMore.pack.skillsOn')}
                </label>
              )}
              {s.id === 'skills' && !skillsOn && <GoesOff names={s.items.filter((item, n) => item.on && choices[s.id][n] === 'replace').map((item) => item.name)} />}
            </fieldset>
          ))}
          <button type="button" className="btn btn--primary" disabled={!count || busy} onClick={() => void apply()}>
            {busy && <Spinner size={15} />}
            {count ? tr('appMore.pack.take', { count }) : tr('appMore.pack.takeNone')}
          </button>
          <p className="bt-sub">{tr('appMore.pack.reload')}</p>
        </>
      )}
    </>
  )
}

/** What does not come along, by name and with the reason. */
function LeftOut({ left }: { left: Left[] }) {
  const tr = useT()
  if (!left.length) return null
  // twenty that found no room are one line with twenty names
  const lines: { said: string; names: string[] }[] = []
  for (const reason of new Set(left.filter((x) => !x.names).map((x) => x.reason))) {
    const names = left.filter((x) => !x.names && x.reason === reason).map((x) => x.name)
    lines.push(names.length > 1 ? { said: reason, names } : { said: `${names[0]}: ${reason}`, names: [] })
  }
  for (const { name, reason, names, more } of left) if (names) lines.push({ said: `${name}: ${reason}`, names: more ? [...names, tr('appMore.pack.more', { count: more })] : names })
  return (
    <section className="pk-sec">
      <h3>{tr('appMore.pack.left')}</h3>
      <ul>
        {lines.map(({ said, names }) => <li key={said}>{said}{names.length > 0 && <span className="pk-names">{names.join(', ')}</span>}</li>)}
      </ul>
    </section>
  )
}

/** Said before the click: the server takes the first ones that fit and names the others afterwards. */
function Room({ section, choices }: { section: Preview['sections'][number]; choices: Choice[] }) {
  const tr = useT()
  const { room, max = 0 } = section
  if (room === undefined || choices.filter((c) => c === 'add' || c === 'both').length <= room) return null
  return <p className="pk-warn pk-warn--box"><TriangleAlert width={16} height={16} aria-hidden /> <span role="status">{room ? tr('appMore.pack.noRoom', { count: room, max }) : tr('appMore.pack.full', { max })}</span></p>
}

function GoesOff({ names }: { names: string[] }) {
  const tr = useT()
  return names.length ? <p className="pk-warn pk-warn--box"><TriangleAlert width={16} height={16} aria-hidden /> <span role="status">{tr('appMore.pack.goesOff', { names: names.join(', ') })}</span></p> : null
}

function dateOf(value: string | null): string {
  const date = value ? new Date(value) : null
  return date && !Number.isNaN(date.getTime()) ? dateFormat({ dateStyle: 'medium' }).format(date) : ''
}

function Row({ section, both, item, choice, onChoose }: {
  section: string
  both: boolean
  item: PreviewItem
  choice: Choice
  onChoose: (choice: Choice) => void
}) {
  const tr = useT()
  let control: ReactNode
  if (item.state === 'exists') {
    control = (
      <label className="pk-choice">
        <span>{item.name}</span>
        <select className="input" value={choice} onChange={(e) => onChoose(e.target.value as Choice)}>
          <option value="keep">{tr('appMore.pack.keep')}</option>
          <option value="replace">{tr('appMore.pack.replace')}</option>
          {both && <option value="both">{tr('appMore.pack.both')}</option>}
        </select>
      </label>
    )
  } else if (item.state === 'same') {
    control = <p className="pk-choice"><span>{item.name}</span> <span className="bt-sub">{tr('appMore.pack.same')}</span></p>
  } else {
    control = (
      <label className="bt-check">
        <input type="checkbox" checked={choice === 'add'} onChange={(e) => onChoose(e.target.checked ? 'add' : 'keep')} />
        <span>{item.name}</span>
      </label>
    )
  }
  return (
    <li>
      {control}
      <Text section={section} text={item.text} label={tr(item.here ? 'appMore.pack.showNew' : 'appMore.pack.show')} />
      {item.here && <Text section={section} text={item.here} label={tr('appMore.pack.showHere')} />}
    </li>
  )
}

function Done({ result }: { result: PackResult }) {
  const tr = useT()
  if (!('imported' in result)) {
    return (
      <div className="pk-done" role="status">
        <p>{tr('appMore.pack.undone', { count: result.undone })}</p>
        {result.kept.length > 0 && <p>{tr('appMore.pack.kept', { names: result.kept.join(', ') })}</p>}
      </div>
    )
  }
  return (
    <div className="pk-done" role="status">
      <p>{tr('appMore.pack.imported', { count: result.imported.added + result.imported.replaced })}</p>
    </div>
  )
}

/** Everything the import did and did not do, by name. */
function Names({ result }: { result: Result }) {
  const tr = useT()
  const { failed, done = [], mine = [] } = result
  return (
    <>
      <Named title={tr('appMore.pack.added')} entries={done.filter((e) => e.do === 'added')} />
      <Named title={tr('appMore.pack.replaced')} entries={done.filter((e) => e.do === 'replaced')} />
      <Named title={tr('appMore.pack.off')} hint={tr('appMore.pack.offHint')} entries={done.filter((e) => e.off)} />
      <Named title={tr('appMore.pack.mine')} entries={mine} />
      <LeftOut left={failed} />
    </>
  )
}

/** Names by section: "Skills: Minutes, Offers". */
function Named({ title, hint, entries }: { title: string; hint?: string; entries: Entry[] }) {
  if (!entries.length) return null
  const sections = [...new Set(entries.map((e) => e.section))]
  return (
    <section className="pk-sec">
      <h3>{title}</h3>
      {hint && <p className="bt-sub">{hint}</p>}
      <ul>{sections.map((s) => <li key={s}>{s}: {entries.filter((e) => e.section === s).map((e) => e.name).join(', ')}</li>)}</ul>
    </section>
  )
}
