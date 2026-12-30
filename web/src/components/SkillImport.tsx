import { useId, useRef, useState } from 'react'
import { X } from 'lucide-react'
import { api } from '../api/client'
import { shareApi, type SkillFile, type SkillText } from '../api/share'
import type { Skill } from '../api/types'
import { useT } from '../i18n'
import { freeName, problemField, sameName, sameSkill, skillProblems } from '../lib/skillFiles'
import { errorText } from '../state/studio'
import { FileField } from './FileField'
import { LIMITS, SkillForm, type SkillFormDraft } from './SkillForm'
import { ErrorNote, IconButton, Spinner, cx, useToast } from './ui'
import './skill-share.css'

const ACCEPT = '.md,.markdown,.txt,.text,.zip,.skill'

interface Found extends SkillText {
  key: number
  source: string
  /** Save it, once nothing is missing and it is not there already. */
  on: boolean
  /** What happens with one of the same name. Nothing of the person is replaced before they say so. */
  how: 'both' | 'replace'
  error?: string
}
interface Left {
  key: number
  name: string
  files: string[]
  count: number
}

let seq = 0

/** Skills from files: read, shown, and only saved with a click. */
export function SkillImport({ list, onSaved, onOpen }: {
  list: Skill[]
  onSaved: () => Promise<unknown>
  /** Something is waiting to be saved. */
  onOpen: (open: boolean) => void
}) {
  const t = useT()
  const toast = useToast()
  const id = useId()
  const root = useRef<HTMLDivElement>(null)
  const [found, setFound] = useState<Found[]>([])
  const [left, setLeft] = useState<Left[]>([])
  const [errors, setErrors] = useState<string[]>([])
  // foreign instructions wait for the person
  const [skillsOn, setSkillsOn] = useState(false)
  const [busy, setBusy] = useState(false)
  const [editing, setEditing] = useState<{ key: number; draft: SkillFormDraft } | null>(null)

  const show = (next: Found[]) => {
    setFound(next)
    onOpen(next.length > 0)
    if (!next.length) {
      setLeft([])
      setSkillsOn(false)
    }
  }
  const focus = (selector: string) => requestAnimationFrame(() => root.current?.querySelector<HTMLElement>(selector)?.focus())
  const patch = (key: number, change: Partial<Found>) => setFound((all) => all.map((f) => (f.key === key ? { ...f, ...change } : f)))

  const read = async (files: File[]) => {
    setBusy(true)
    const wrong: string[] = []
    const next: Found[] = []
    const rest: Left[] = []
    for (const file of files) {
      try {
        const got: SkillFile = await shareApi.readSkillFile(file)
        for (const { name, when, text, source } of got.skills) next.push({ key: ++seq, name, when, text, source, on: true, how: 'both' })
        if (got.left_out_count) rest.push({ key: ++seq, name: file.name, files: got.left_out, count: got.left_out_count })
      } catch (err) {
        wrong.push(t('share.skills.readFailed', { name: file.name, error: errorText(err) }))
      }
    }
    setErrors(wrong)
    setLeft((all) => [...all, ...rest])
    show([...found, ...next])
    setBusy(false)
    if (next.length) focus('.si-head')
  }

  const known = (f: Found) => {
    const mine = f.name.trim() ? sameName(f.name, list) : undefined
    return { mine, same: !!mine && sameSkill(mine, f) }
  }
  const ready = found.filter((f) => f.on && !skillProblems(f).length && !known(f).same)

  const save = async () => {
    setBusy(true)
    const taken = list.map((s) => s.name)
    const failed = new Map<number, string>()
    let count = 0
    for (const f of ready) {
      const { mine } = known(f)
      const text = { when: f.when, text: f.text, enabled: skillsOn, imported: true } as const
      try {
        if (mine && f.how === 'replace') await api.updateSkill(mine.id, text)
        else {
          const name = freeName(f.name, taken)
          await api.createSkill({ ...text, name })
          taken.push(name)
        }
        count += 1
      } catch (err) {
        failed.set(f.key, errorText(err))
      }
    }
    if (count) {
      toast(t('share.skills.saved', { count }))
      await onSaved()
    }
    // what could not be saved stays, with the reason
    show(found.filter((f) => failed.has(f.key) || skillProblems(f).length > 0).map((f) => ({ ...f, error: failed.get(f.key) })))
    setBusy(false)
    focus(failed.size ? '.si-head' : '.file-field button')
  }

  return (
    <div className="si" ref={root}>
      <FileField label={t('share.skills.file')} accept={ACCEPT} multiple files={[]} disabled={busy} onFiles={(files) => void read(files)} />
      <p className="si-hint">{t('share.skills.fileHint')}</p>
      {busy && !found.length && <p className="cs-loading" role="status"><Spinner size={14} /> {t('common.state.loading')}</p>}
      {errors.map((error, i) => <ErrorNote key={i}>{error}</ErrorNote>)}
      {found.length > 0 && (
        <section className="si-found" aria-labelledby={`${id}-h`}>
          <h3 id={`${id}-h`} className="si-head" tabIndex={-1}>{t('share.skills.preview', { count: found.length })}</h3>
          <p className="si-hint">{t('share.skills.previewWhy')}</p>
          <ul className="cs-list">
            {found.map((f) => {
              const { mine, same } = known(f)
              const problems = skillProblems(f)
              const name = f.name.trim() || t('share.skills.noName')
              if (editing?.key === f.key) return (
                <li key={f.key} className="cs-row cs-row--edit">
                  <SkillForm draft={editing.draft} setDraft={(draft) => setEditing({ key: f.key, draft })} busy={false} error={null} saveLabel={t('share.skills.take')} noSwitch
                    onCancel={() => { setEditing(null); focus(`[data-found="${f.key}"] [data-act="fix"]`) }}
                    onSave={() => {
                      const { name, when, text } = editing.draft
                      patch(f.key, { name: name.trim(), when: when.trim(), text: text.trim(), on: true, error: undefined })
                      setEditing(null)
                      focus(`[data-found="${f.key}"] [data-act="fix"]`)
                    }} />
                </li>
              )
              return (
                <li key={f.key} className="cs-row si-row" data-found={f.key}>
                  <input type="checkbox" className="si-check" aria-label={t('share.skills.choose', { name })} checked={f.on && !problems.length && !same}
                    disabled={busy || same || problems.length > 0} onChange={(e) => patch(f.key, { on: e.target.checked })} />
                  <div className="cs-row__main">
                    <div className="cs-row__title">
                      <span className="cs-row__name">{name}</span>
                      <span className="cs-badge si-source">{t('share.skills.from', { source: f.source })}</span>
                    </div>
                    {f.when && <p className="si-when">{f.when}</p>}
                    {problems.map((p) => (
                      <p key={p} className="si-problem">{t(`share.skills.missing.${p}`, { n: f[problemField(p)].length, max: LIMITS[problemField(p)] })}</p>
                    ))}
                    {f.error && <ErrorNote>{f.error}</ErrorNote>}
                    {f.text && (
                      <details className="si-text" open={found.length === 1}>
                        <summary>{t('share.skills.show')}</summary>
                        <pre tabIndex={0}>{f.text}</pre>
                      </details>
                    )}
                    {same && <p className="si-same">{t('share.skills.same')}</p>}
                    {mine && !same && (
                      <fieldset className="si-exists" disabled={busy}>
                        <legend className="sr-only">{t('share.skills.existsLabel', { name })}</legend>
                        <p>{t('share.skills.exists')}</p>
                        {(['both', 'replace'] as const).map((how) => (
                          <label key={how} className="bt-check">
                            <input type="radio" name={`${id}-${f.key}`} checked={f.how === how} onChange={() => patch(f.key, { how })} />
                            {how === 'both' ? t('share.skills.both', { name: freeName(f.name, list.map((s) => s.name)) }) : t('share.skills.replace')}
                          </label>
                        ))}
                      </fieldset>
                    )}
                    <button type="button" className={cx('btn btn--sm', problems.length ? 'btn--secondary' : 'btn--ghost', 'si-fix')} data-act="fix" disabled={busy}
                      aria-label={t('share.skills.fixNamed', { name })} onClick={() => setEditing({ key: f.key, draft: { id: null, name: f.name, when: f.when, text: f.text, enabled: true } })}>
                      {t('share.skills.fix')}
                    </button>
                  </div>
                  <IconButton label={t('common.file.remove', { name })} size="sm" disabled={busy} onClick={() => {
                    const rest = found.filter((x) => x.key !== f.key)
                    show(rest)
                    focus(rest.length ? '.si-head' : '.file-field button')
                  }}>
                    <X width={15} height={15} strokeWidth={1.75} aria-hidden />
                  </IconButton>
                </li>
              )
            })}
          </ul>
          {left.map((l) => (
            <p key={l.key} className="si-hint" role="note">
              {t('share.skills.leftOut', { count: l.count, name: l.name, files: l.files.join(', ') })} {t('share.skills.leftOutWhy')}
            </p>
          ))}
          <label className="bt-check si-on">
            <input type="checkbox" checked={skillsOn} disabled={busy} onChange={(e) => setSkillsOn(e.target.checked)} />
            {t('share.skills.switchOn')}
          </label>
          <div className="cs-form__actions">
            <button type="button" className="btn btn--ghost btn--sm" disabled={busy} onClick={() => { show([]); setErrors([]); focus('.file-field button') }}>{t('common.action.cancel')}</button>
            <button type="button" className="btn btn--primary btn--sm" disabled={busy || !ready.length || !!editing} onClick={() => void save()}>
              {busy && <Spinner size={13} />}
              {t('share.skills.save', { count: ready.length })}
            </button>
          </div>
        </section>
      )}
    </div>
  )
}
