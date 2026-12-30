import { setVoicePrefs, useVoicePrefs } from '../lib/voicePrefs'
import { useT } from '../i18n'
import { ToggleRow } from './Settings'

/** Settings > Chat: send a dictation by itself. The same switch stands beside a running recording. */
export function VoiceRow() {
  const t = useT()
  const { send } = useVoicePrefs()
  return <ToggleRow label={t('appMore.dictate.send')} hint={t('appMore.dictate.sendLong')} checked={send} onChange={(v) => setVoicePrefs({ send: v })} />
}
