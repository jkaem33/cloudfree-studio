import { useState, type ReactNode } from 'react'
import { ChevronDown } from 'lucide-react'
import { useT } from '../i18n'
import { lineByLine, saveResult, type Form } from '../lib/results'
import { continueInChat } from '../state/area'
import { errorText } from '../state/studio'
import { MenuButton } from './ChatExtras'
import { Markdown } from './Markdown'
import { copyText, useCopyAllowed, useToast } from './ui'

/** A finished text on the page, in the box that calls it `md`. */
export function ResultText({ text, form, answer }: { text: string; form?: Form; answer?: boolean }) {
  return form === 'lines' ? <div className="result-lines">{text}</div> : <Markdown answer={answer} text={form === 'mixed' ? lineByLine(text) : text} />
}

/** What a person can do with a finished text. The same buttons stand under every result of the workspace. */
export function ResultActions({ text, title, form, busy, use, children }: {
  text: string
  /** The name of the file, and the title of the Word document. */
  title: string
  form?: Form
  busy?: boolean
  /** Takes it as the next input. Without it the tool has none. */
  use?: (text: string) => void
  children?: ReactNode
}) {
  const t = useT()
  const toast = useToast()
  const mayCopy = useCopyAllowed()
  const [saving, setSaving] = useState(false)
  const save = async (format: 'docx' | 'txt') => {
    setSaving(true)
    try { await saveResult(text, title, format, form) }
    catch (e) { toast(errorText(e), 'error') }
    finally { setSaving(false) }
  }
  return <div className="library-tools result-actions">
    {children}
    {mayCopy && <button type="button" className="btn btn--secondary btn--sm" onClick={() => void copyText(text).then(done => { if (done) toast(t('work.copied')) })}>{t('work.copyText')}</button>}
    <MenuButton label={t('work.result.save')} className="btn btn--secondary btn--sm" disabled={saving} items={[
      { key: 'docx', label: t('work.result.word'), onSelect: () => void save('docx') },
      { key: 'txt', label: t('work.result.text'), onSelect: () => void save('txt') },
    ]}>{t('work.result.save')}<ChevronDown size={14} strokeWidth={1.75} aria-hidden /></MenuButton>
    <button type="button" className="btn btn--ghost btn--sm" disabled={busy} onClick={() => continueInChat(text)}>{t('work.result.chat')}</button>
    {use && <button type="button" className="btn btn--ghost btn--sm" disabled={busy} onClick={() => use(text)}>{t('models.workspace.copy')}</button>}
  </div>
}
