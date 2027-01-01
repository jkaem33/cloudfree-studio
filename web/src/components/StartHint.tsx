import { Fragment } from 'react'
import { useT } from '../i18n'
import { startCommand } from '../lib/platform'

/** A sentence with the command that starts Studio. In a narrow place it breaks only between its words, never after the hyphen of
 *  "-ExecutionPolicy": somebody types it from here. */
export function StartHint({ text }: { text: 'shell.sidebar.offlineHint' | 'shell.settings.about.restartManual' | 'shell.settings.about.restartingManual' }) {
  const [before, after] = useT()(text, { command: '\n' }).split('\n')
  return <>{before}<code className="start-command">{startCommand().split(' ').map((word, i) => <Fragment key={word}>{i > 0 && ' '}<span>{word}</span></Fragment>)}</code>{after}</>
}
