import { useEffect, useMemo, useState } from 'react'
import { api } from '../api/client'
import type { ChatMessage, KnowledgeFolder } from '../api/types'
import { useT } from '../i18n'
import { errorText } from '../state/studio'

type Group = { name: string; ids: string[] }
const key = 'studio.knowledge.collections'
/** Folders for the next new chat; missing: all of them. Belongs to the "Knowledge" switch. */
const CHOICE_KEY = 'studio.knowledge.folders'

const isIds = (ids: unknown): ids is string[] =>
  Array.isArray(ids) && ids.length > 0 && ids.length <= 20 && ids.every((id) => typeof id === 'string')

function load(): Group[] {
  try {
    const saved = JSON.parse(localStorage.getItem(key) || '[]')
    if (Array.isArray(saved)) return saved.filter(g => typeof g?.name === 'string' && isIds(g.ids)).slice(0, 40)
  } catch { return [] }
  return []
}

function loadChoice(): string[] | undefined {
  try {
    const ids: unknown = JSON.parse(localStorage.getItem(CHOICE_KEY) || 'null')
    return isIds(ids) ? ids : undefined
  } catch { return undefined }
}

/**
 * Which folders "Knowledge" searches. A chat goes on with the folders of its last question to
 * them, also after a reload; a new chat starts with what was chosen last. Never wider than that.
 */
export function useFolderChoice(chatId: string | null, messages: ChatMessage[]) {
  const [choice, setChoice] = useState<{ chat: string | null; ids?: string[] } | null>(null)
  const [stored, setStored] = useState(loadChoice)
  const asked = useMemo(() => [...messages].reverse().find(m => m.role === 'user' && (m.wissen || m.knowledge_folders)), [messages])
  const value = choice?.chat === chatId ? choice.ids : asked ? asked.knowledge_folders : stored
  const change = (ids?: string[]) => {
    setChoice({ chat: chatId, ids })
    setStored(ids)
    try {
      if (ids) localStorage.setItem(CHOICE_KEY, JSON.stringify(ids))
      else localStorage.removeItem(CHOICE_KEY)
    } catch { /* storage full: the choice still holds in this window */ }
  }
  return [value, change] as const
}

export function Collections({ value, change, disabled, shared }: {
  value?: string[]; change: (ids?: string[]) => void; disabled?: boolean
  /** Number of shared folders: a change reads the list again, also while this is closed. */
  shared?: number
}) {
  const t = useT()
  const [folders, setFolders] = useState<KnowledgeFolder[] | null>(null)
  const [groups, setGroups] = useState(load)
  const [name, setName] = useState('')
  const [error, setError] = useState('')
  const selected = value && groups.find(g => g.ids.length === value.length && g.ids.every(id => value.includes(id)))
  const gone = (ids?: string[]) => folders && ids ? ids.filter(id => !folders.some(f => f.id === id)) : []
  const missing = gone(value)

  async function refresh() {
    setGroups(load())
    setError('')
    try { setFolders((await api.knowledge()).ordner) }
    catch (e) { setError(errorText(e)) }
  }
  useEffect(() => { void refresh() }, [shared])

  /** Changes the stored list, not the one read earlier: another window may have added a collection. */
  function store(edit: (groups: Group[]) => Group[]) {
    const next = edit(load())
    try {
      localStorage.setItem(key, JSON.stringify(next))
      setGroups(next)
      setName('')
    } catch (e) { setError(errorText(e)) }
  }
  const toggle = (id: string, on: boolean) => change(on ? [...(value || []), id] : value?.filter(v => v !== id))
  return <details className="knowledge-collections" onToggle={e => { if (e.currentTarget.open) void refresh() }}>
    <summary>{t('models.workspace.collection')} · {selected?.name || (value ? t('models.workspace.customGroup') + ' (' + value.length + ')' : t('models.workspace.allFolders'))}
      {!!missing.length && <strong> · {t('chatMore.folders.goneShort', { count: missing.length })}</strong>}</summary>
    <fieldset disabled={disabled}>
      <p>{t('models.workspace.groupHint')}</p>
      {!!missing.length && <p role="status">{t('chatMore.folders.gone', { count: missing.length })}</p>}
      <select aria-label={t('models.workspace.collection')} value={value ? groups.indexOf(selected!) : -2}
        onChange={e => change(groups[+e.target.value]?.ids)}>
        <option value="-2">{t('models.workspace.allFolders')}</option>
        <option disabled value="-1">{t('models.workspace.customGroup')}</option>
        {groups.map((g,i) => <option value={i} key={i}>{g.name}{gone(g.ids).length ? ' · ' + t('chatMore.folders.goneShort', { count: gone(g.ids).length }) : ''}</option>)}
      </select>
      {(folders ?? []).map(f => <label key={f.id}>
        <input type="checkbox" checked={!!value?.includes(f.id)}
          disabled={value?.length === 1 && value.includes(f.id)}
          onChange={e => toggle(f.id, e.target.checked)}/>
        {' '}{f.anzeige || f.name}
      </label>)}
      {missing.map(id => <label key={id}>
        <input type="checkbox" checked disabled={value?.length === 1} onChange={() => toggle(id, false)}/>
        {' '}{t('chatMore.folders.goneItem')}
      </label>)}
      {value && !selected && <div>
        <input className="input" maxLength={70} value={name} onChange={e => setName(e.target.value)}
          placeholder={t('models.workspace.groupName')} aria-label={t('models.workspace.groupName')}/>
        <button type="button" className="btn btn--secondary btn--sm"
          disabled={!name.trim() || groups.length >= 40 || groups.some(g => g.name === name.trim())}
          onClick={() => store(all => [...all.filter(g => g.name !== name.trim()), {name:name.trim(), ids:value}])}>{t('models.workspace.saveGroup')}</button>
      </div>}
      {selected && <button type="button" className="btn btn--secondary btn--sm" onClick={() => {
        if (confirm(t('models.workspace.confirmGroup'))) store(all => all.filter(g => g.name !== selected.name))
      }}>{t('models.workspace.removeGroup')}</button>}
      {error && <p role="alert">{error}</p>}
    </fieldset>
  </details>
}
