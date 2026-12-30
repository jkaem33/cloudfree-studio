import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { Square, X } from 'lucide-react'
import { api } from '../api/client'
import type { SkillDraft } from '../api/share'
import { chunkText, detailText, postStream } from '../api/sse'
import { useT } from '../i18n'
import { errorText } from '../state/studio'
import { SkillForm, type SkillFormDraft } from './SkillForm'
import { ConfirmDialog, ErrorNote, IconButton, Spinner, useToast, useToastHost } from './ui'
import './skill-share.css'

/** The chat model writes a skill from what was done and corrected in a chat; the person checks and saves it. */
export function SkillFromChat({ chatId, onClose, onSaved }: {
  /** null: closed. */
  chatId: string | null
  onClose: () => void
  onSaved: () => void
}) {
  const t = useT()
  const toast = useToast()
  const ref = useRef<HTMLDialogElement>(null)
  const box = useRef<HTMLDivElement>(null)
  const titleId = useId()
  useToastHost(ref, !!chatId)
  const [text, setText] = useState('')
  const [running, setRunning] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [draft, setDraft] = useState<SkillFormDraft | null>(null)
  const [foreign, setForeign] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [asking, setAsking] = useState(false)
  const run = useRef<AbortController | null>(null)

  const write = useCallback(async (chat: string) => {
    const ctrl = new AbortController()
    run.current?.abort()
    run.current = ctrl
    setText('')
    setError(null)
    setDraft(null)
    setSaveError(null)
    setRunning(true)
    let skill: SkillDraft | null | undefined
    let failed: string | null = null
    try {
      await postStream(`/api/chats/${encodeURIComponent(chat)}/skill-draft`, {}, (ev) => {
        if (run.current !== ctrl) return
        if (ev.event === 'token') setText((s) => s + chunkText(ev.data))
        else if (ev.event === 'done') {
          const done = ev.data as { skill?: SkillDraft | null; foreign?: boolean } | null
          skill = done?.skill ?? null
          setForeign(!!done?.foreign)
        } else if (ev.event === 'error') failed = detailText(ev.data, t('share.skills.noStream'))
      }, ctrl.signal)
    } catch (err) {
      failed = errorText(err) // closed by the person: nobody reads it any more
    }
    if (run.current !== ctrl) return
    setRunning(false)
    if (skill) setDraft({ id: null, name: skill.name, when: skill.when, text: skill.text, enabled: true })
    else setError(failed ?? t(skill === null ? 'share.skills.stopped' : 'share.skills.noStream'))
  }, [t])

  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (chatId && !d.open) d.showModal()
    if (!chatId && d.open) d.close()
    if (!chatId) return
    void write(chatId)
    return () => {
      // the server ends the run with the connection
      run.current?.abort()
      run.current = null
      setDraft(null)
      setAsking(false)
    }
  }, [chatId]) // eslint-disable-line react-hooks/exhaustive-deps -- another language must not write it again

  useLayoutEffect(() => {
    const el = box.current
    if (el) el.scrollTop = el.scrollHeight
  }, [text])

  const leave = () => (draft ? setAsking(true) : onClose())
  const save = async () => {
    if (!draft) return
    setSaving(true)
    setSaveError(null)
    try {
      const { id: _, ...fields } = draft
      await api.createSkill(fields)
      onSaved()
      onClose()
      toast(t('share.skills.fromChatSaved'))
    } catch (err) {
      setSaveError(errorText(err))
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
      <dialog
        ref={ref}
        className="confirm bt-dialog"
        aria-labelledby={titleId}
        onCancel={(e) => {
          if (e.target !== ref.current) return
          e.preventDefault()
          leave()
        }}
        onKeyDown={(e) => {
          if (e.key === 'Escape') e.stopPropagation()
        }}
      >
        {chatId && (
          <div className="bt">
            <header className="bt__head">
              <h2 id={titleId} className="confirm__title">{t('share.skills.fromChat')}</h2>
              <IconButton label={t('common.action.close')} size="sm" onClick={leave}>
                <X width={16} height={16} aria-hidden />
              </IconButton>
            </header>
            <div className="bt__body cs-body">
              <div className="cs-sec">
                {draft ? (
                  <>
                    <p className="cs-intro">{t('share.skills.check')}</p>
                    {foreign && <p className="sfc-note" role="note">{t('share.skills.foreign')}</p>}
                    <SkillForm draft={draft} setDraft={setDraft} busy={saving} error={saveError} onSave={() => void save()} onCancel={leave} />
                  </>
                ) : error ? (
                  <ErrorNote onRetry={() => chatId && void write(chatId)} retryLabel={t('share.skills.again')}>{error}</ErrorNote>
                ) : (
                  <>
                    <p className="cs-intro" role="status">{t('share.skills.writing')} {t('share.skills.writingWhy')}</p>
                    <div className="sfc-text" ref={box} aria-live="off">{text || <Spinner size={14} />}</div>
                    <div className="cs-form__actions">
                      <button type="button" className="btn btn--secondary btn--sm" disabled={!running} onClick={() => chatId && void api.stopChat(chatId).catch(() => {})}>
                        <Square width={10} height={10} fill="currentColor" aria-hidden />
                        {t('share.skills.stop')}
                      </button>
                    </div>
                  </>
                )}
              </div>
            </div>
          </div>
        )}
      </dialog>
      <ConfirmDialog open={asking} danger title={t('share.skills.discardTitle')} confirmLabel={t('share.skills.discard')} cancelLabel={t('chat.settings.keepEditing')}
        onCancel={() => setAsking(false)} onConfirm={() => { setAsking(false); onClose() }}>
        <p>{t('share.skills.discardText')}</p>
      </ConfirmDialog>
    </>
  )
}
