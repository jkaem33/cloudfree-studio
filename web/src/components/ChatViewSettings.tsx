import { useEffect, useId, useState } from 'react'
import type { Settings, SettingsPatch } from '../api/types'
import { askNotifyPermission, notifyPermission, useNotifyPrefs, type Permission } from '../lib/notify'
import { useT } from '../i18n'
import { useMannerOptions } from './Manners'
import { SelectRow, Switch, ToggleRow } from './Settings'
import { useToast } from './ui'

interface Rows {
  settings: Settings
  save: (key: string, patch: SettingsPatch) => Promise<unknown>
  row: (key: string) => { busy?: boolean; saved?: boolean; error?: string | null }
}

/** Settings > Chat: how it answers in new chats. */
export function MannerRow({ settings: s, save, row }: Rows) {
  const t = useT()
  const manners = useMannerOptions(true)
  const now = s.answer_manner ?? 'standard'
  return (
    <SelectRow label={t('chatView.settings.manner')} hint={t('chatView.settings.mannerHint')} options={manners}
      value={manners.some((m) => m.value === now) ? now : 'standard'}
      onChange={(v) => void save('answer_manner', { answer_manner: v === 'standard' ? null : v })} {...row('answer_manner')} />
  )
}

/** Settings > Chat: what Studio says beside a chat. */
export function ChatViewRows({ settings: s, save, row }: Rows) {
  const t = useT()
  return (
    <>
      <ToggleRow label={t('chatView.settings.followUps')} hint={t('chatView.settings.followUpsHint')} checked={s.chat_follow_ups !== false}
        onChange={(v) => void save('chat_follow_ups', { chat_follow_ups: v })} {...row('chat_follow_ups')} />
      <ToggleRow label={t('chatView.settings.recap')} hint={t('chatView.settings.recapHint')} checked={s.chat_recap !== false}
        onChange={(v) => void save('chat_recap', { chat_recap: v })} {...row('chat_recap')} />
      <ToggleRow label={t('chatView.settings.check')} hint={t('chatView.settings.checkHint')} checked={!!s.chat_check}
        onChange={(v) => void save('chat_check', { chat_check: v })} {...row('chat_check')} />
      <ToggleRow label={t('flow.condense.settings')} hint={t('flow.condense.settingsHint')} checked={s.auto_condense !== false}
        onChange={(v) => void save('auto_condense', { auto_condense: v })} {...row('auto_condense')} />
    </>
  )
}

/** Settings > Notifications: when an answer in the chat is ready. Belongs to this browser, like its permission. */
export function ChatNotifyRow() {
  const t = useT()
  const toast = useToast()
  const id = useId()
  const [prefs, setPrefs] = useNotifyPrefs()
  const [permission, setPermission] = useState<Permission>(notifyPermission)
  const [asking, setAsking] = useState(false)
  useEffect(() => {
    const on = () => setPermission(notifyPermission())
    window.addEventListener('focus', on)
    return () => window.removeEventListener('focus', on)
  }, [])
  const change = async (on: boolean) => {
    if (!on) return setPrefs({ chat: false })
    setAsking(true)
    const answer = await askNotifyPermission()
    setAsking(false)
    setPermission(answer)
    setPrefs({ chat: answer === 'granted' })
    if (answer === 'granted') toast(t('chatView.notify.on'))
  }
  const off = permission === 'denied' || permission === 'unsupported'
  return (
    <div className="set-row">
      <div className="set-row__text">
        <span className="set-row__label" id={`${id}-l`}>{t('chatView.notify.label')}</span>
        {/* why it cannot be switched on stands in the row above */}
        <p className="set-row__hint" id={`${id}-h`}>{t('chatView.notify.hint')}</p>
      </div>
      <div className="set-row__control">
        <Switch checked={prefs.chat && permission === 'granted'} onChange={(v) => void change(v)} labelledBy={`${id}-l`} describedBy={`${id}-h`} disabled={off || asking} />
      </div>
    </div>
  )
}
