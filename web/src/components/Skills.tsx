import { useEffect, useState } from 'react'
import { ChevronDown, Download, Pencil, Plus, Trash2 } from 'lucide-react'
import { api } from '../api/client'
import { shareApi, skillExportUrl, type SkillUsage, type SkillUse } from '../api/share'
import type { Skill } from '../api/types'
import { errorText, useStatus } from '../state/studio'
import { formatDate, useT } from '../i18n'
import { downloadLink } from '../lib/chatExport'
import { importOffered } from '../lib/chatImport'
import { SKILL_ORDERS, idleFor, sortSkills, type SkillOrder } from '../lib/skillFiles'
import { DeleteConfirm, useFocusAfterRender } from './settingsParts'
import { SkillForm, type SkillFormDraft as Draft } from './SkillForm'
import { SkillImport } from './SkillImport'
import { SkillTemplates } from './SkillTemplates'
import { ConfirmDialog, ErrorNote, IconButton, Spinner } from './ui'

const EMPTY: Draft = { id: null, name: '', when: '', text: '', enabled: true }

/** How often a skill was used; one that lies idle stands out. */
function Usage({ use }: { use: SkillUse | undefined }) {
  const t = useT()
  if (!use) return null
  const count = use.model + use.hand
  const idle = idleFor(use)
  const day = (at: string | null) => (at ? formatDate(at, { dateStyle: 'medium' }) : '')
  return (
    <p className="sk-usage" title={count ? t('share.skills.usedHow', { model: use.model, hand: use.hand }) : undefined}>
      {idle && <span className="cs-badge">{t(`share.skills.${idle}`)}</span>}
      {count ? t('share.skills.used', { count, when: day(use.last) }) : t('share.skills.unused', { when: day(use.since) })}
    </p>
  )
}

/** Skills: instructions the chat model fetches by itself when a question calls for one. */
export function SkillsPanel({ onChanged, onDirty, onUse }: {
  onChanged?: () => void
  onDirty: (dirty: boolean) => void
  /** "Use now": it goes into the message field. */
  onUse?: (skill: Skill) => void
}) {
  const t = useT()
  const [list, setList] = useState<Skill[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [draft, setDraft] = useState<Draft | null>(null)
  const [origin, setOrigin] = useState<Draft | null>(null)
  const [busy, setBusy] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null)
  const [usage, setUsage] = useState<SkillUsage | null>(null)
  const [order, setOrder] = useState<SkillOrder>('added')
  const [reading, setReading] = useState(false)
  const [resetting, setResetting] = useState(false)
  const { root, focusNext } = useFocusAfterRender()
  // the strict profile of Enterprise passes no skills on and takes none in (the server refuses it)
  const asFiles = importOffered(useStatus())

  const dirty = reading || (!!draft && JSON.stringify(draft) !== JSON.stringify(origin))
  useEffect(() => onDirty(dirty), [dirty, onDirty])

  const load = async () => {
    setError(null)
    try {
      // without the counts the skills are still there
      const [skills, counts] = await Promise.all([api.skills(), shareApi.skillUsage().catch(() => null)])
      setList(skills)
      setUsage(counts)
    } catch (err) {
      setError(errorText(err))
    }
  }
  useEffect(() => {
    void load()
  }, [])

  const openDraft = (next: Draft) => {
    setFormError(null)
    setDraft(next)
    setOrigin(next)
  }
  const closeDraft = (focusId: string | null) => {
    setDraft(null)
    setOrigin(null)
    focusNext(focusId ? `[data-sid="${focusId}"] [data-act="edit"]` : '[data-act="add-skill"]')
  }

  const save = async () => {
    if (!draft) return
    setBusy(true)
    setFormError(null)
    const { id, ...fields } = draft
    try {
      const saved = id ? await api.updateSkill(id, fields) : await api.createSkill(fields)
      await load()
      closeDraft(saved.id)
      onChanged?.()
    } catch (err) {
      setFormError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  const change = async (work: () => Promise<unknown>) => {
    setBusy(true)
    setError(null)
    try {
      await work()
      await load()
      onChanged?.()
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }
  const remove = (id: string) => {
    const at = list?.findIndex((s) => s.id === id) ?? -1
    const next = list?.[at + 1] ?? list?.[at - 1]
    return change(async () => {
      await api.deleteSkill(id)
      setConfirmDelete(null)
      focusNext(next ? `[data-sid="${next.id}"] [data-act="edit"]` : '[data-act="add-skill"]')
    })
  }

  const form = draft && (
    <SkillForm key={draft.id ?? 'new'} draft={draft} setDraft={setDraft} busy={busy} error={formError} onSave={() => void save()} onCancel={() => closeDraft(draft.id)} />
  )
  return (
    <section className="cs-sec" aria-label={t('chatTools.skills.tab')} ref={root}>
      <p className="cs-intro">{t('chatTools.skills.intro')}</p>
      {error && <ErrorNote onRetry={list ? undefined : load}>{error}</ErrorNote>}
      {!list && !error && (
        <p className="cs-loading">
          <Spinner size={14} /> {t('common.state.loading')}
        </p>
      )}
      {list && list.length > 1 && !draft && (
        <div className="sk-bar">
          <label className="sk-order">
            {t('share.skills.order')}
            <span className="cs-select-wrap">
              <select className="input cs-select" value={order} onChange={(e) => setOrder(e.target.value as SkillOrder)}>
                {SKILL_ORDERS.map((o) => <option key={o} value={o}>{t(`share.skills.orders.${o}`)}</option>)}
              </select>
              <ChevronDown className="cs-select-wrap__chev" width={15} height={15} strokeWidth={1.75} aria-hidden />
            </span>
          </label>
        </div>
      )}
      {list && (
        <ul className="cs-list">
          {sortSkills(list, order, usage?.skills ?? {}).map((s) =>
            draft?.id === s.id ? (
              <li key={s.id} className="cs-row cs-row--edit" data-sid={s.id}>{form}</li>
            ) : (
              <li key={s.id} className="cs-row sk-row" data-sid={s.id}>
                <div className="cs-row__main">
                  <div className="cs-row__title">
                    <span className="cs-row__name">{s.name}</span>
                    {!s.enabled && <span className="cs-badge">{t('chatTools.skills.off')}</span>}
                  </div>
                  <p className="cs-row__text">{s.when}</p>
                  <Usage use={usage?.skills[s.id]} />
                  <label className="bt-check">
                    <input type="checkbox" checked={s.enabled} disabled={busy} onChange={(e) => void change(() => api.updateSkill(s.id, { enabled: e.target.checked }))} />
                    {t('chatTools.skills.automatic')}
                  </label>
                </div>
                {confirmDelete === s.id ? (
                  <DeleteConfirm
                    label={t('chat.personas.deleteAsk', { name: s.name })}
                    busy={busy}
                    onNo={() => {
                      setConfirmDelete(null)
                      focusNext(`[data-sid="${s.id}"] [data-act="delete"]`)
                    }}
                    onYes={() => void remove(s.id)}
                  />
                ) : (
                  <div className="cs-row__actions">
                    {onUse && (
                      <button type="button" className="btn btn--secondary btn--xs" aria-label={t('chatTools.skills.useLabel', { name: s.name })} title={t('chatTools.skills.useTitle')} onClick={() => onUse(s)}>
                        {t('chatTools.skills.use')}
                      </button>
                    )}
                    {asFiles && (
                      <IconButton label={t('share.skills.export', { name: s.name })} size="sm" onClick={() => downloadLink(skillExportUrl(s.id))}>
                        <Download width={15} height={15} strokeWidth={1.75} aria-hidden />
                      </IconButton>
                    )}
                    <IconButton label={t('chat.personas.edit', { name: s.name })} size="sm" data-act="edit" onClick={() => openDraft({ id: s.id, name: s.name, when: s.when, text: s.text, enabled: s.enabled })}>
                      <Pencil width={15} height={15} strokeWidth={1.75} aria-hidden />
                    </IconButton>
                    <IconButton label={t('chat.personas.delete', { name: s.name })} size="sm" data-act="delete" onClick={() => setConfirmDelete(s.id)}>
                      <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
                    </IconButton>
                  </div>
                )}
              </li>
            ),
          )}
          {draft && !draft.id && <li className="cs-row cs-row--edit">{form}</li>}
        </ul>
      )}
      {list && !draft && (
        <div className="sk-bar">
          <button type="button" className="btn btn--secondary btn--sm cs-add" data-act="add-skill" onClick={() => openDraft(EMPTY)}>
            <Plus width={15} height={15} aria-hidden />
            {t('chatTools.skills.add')}
          </button>
          {asFiles && list.length > 0 && (
            <button type="button" className="btn btn--ghost btn--sm" onClick={() => downloadLink(skillExportUrl())}>
              <Download width={15} height={15} strokeWidth={1.75} aria-hidden />
              {t('share.skills.exportAll')}
            </button>
          )}
        </div>
      )}
      {list && (
        // stays mounted while a skill is edited: skills read from a file wait there
        <div className="cs-sec" hidden={!!draft}>
          <SkillTemplates list={list} open={list.length === 0} onAdded={async () => { await load(); onChanged?.() }} />
          {asFiles && <SkillImport list={list} onOpen={setReading} onSaved={async () => { await load(); onChanged?.() }} />}
          {usage && list.length > 0 && (
            <p className="sk-foot">
              {usage.tokens > 0 && <>{t(`share.skills.list.${usage.tokens < 600 ? 'short' : usage.tokens < 2000 ? 'medium' : 'long'}`)} </>}
              {t('share.skills.usage')}{' '}
              {Object.values(usage.skills).some((u) => u.model + u.hand > 0) && (
                <button type="button" className="link-btn" onClick={() => setResetting(true)}>{t('share.skills.reset')}</button>
              )}
            </p>
          )}
        </div>
      )}
      <ConfirmDialog open={resetting} title={t('share.skills.resetTitle')} confirmLabel={t('share.skills.reset')} onCancel={() => setResetting(false)}
        onConfirm={() => {
          setResetting(false)
          focusNext('[data-act="add-skill"]')
          void change(async () => setUsage(await shareApi.resetSkillUsage()))
        }}>
        <p>{t('share.skills.resetText')}</p>
      </ConfirmDialog>
    </section>
  )
}
