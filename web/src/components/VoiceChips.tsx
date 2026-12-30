import { AudioLines, SendHorizontal } from 'lucide-react'
import { setVoicePrefs, useVoicePrefs } from '../lib/voicePrefs'
import { ariaKeys } from '../lib/shortcuts'
import { useT } from '../i18n'
import { useShortcutText } from './ShortcutKeys'
import { cx } from './ui'
import './talk.css'

/** Also the sign of the entry in the "+" menu and among the commands. */
export { AudioLines as TalkIcon }

/** Beside the microphone of the chat: speak with the chat model instead of dictating a text. */
export function TalkChip({ onTalk, disabled }: { onTalk: () => void; disabled?: boolean }) {
  const t = useT()
  const keys = useShortcutText()('chat.talk')
  return (
    <button
      type="button"
      className="chip chip--icon chip--talk"
      aria-label={t('appMore.talk.start')}
      aria-keyshortcuts={ariaKeys('chat.talk')}
      title={`${t('appMore.talk.startHint')}${keys ? ` (${keys})` : ''}`}
      disabled={disabled}
      onClick={onTalk}
    >
      <AudioLines width={16} height={16} strokeWidth={1.75} aria-hidden />
    </button>
  )
}

/** Beside a running recording: send the text as soon as it is written. The same switch as in Settings > Chat. */
export function SendAfterChip() {
  const t = useT()
  const { send } = useVoicePrefs()
  return (
    <button
      type="button"
      className={cx('chip chip--fold', send && 'is-on')}
      aria-pressed={send}
      aria-label={t('appMore.dictate.send')}
      title={`${t('appMore.dictate.send')}. ${t('appMore.dictate.sendHint')}`}
      onClick={() => setVoicePrefs({ send: !send })}
    >
      <SendHorizontal width={15} height={15} strokeWidth={1.75} aria-hidden />
      <span className="chip-label">{t('appMore.dictate.sendShort')}</span>
    </button>
  )
}
