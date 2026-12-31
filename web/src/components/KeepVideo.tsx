import { useState } from 'react'
import { Check, Film } from 'lucide-react'
import { videosApi } from '../api/videos'
import { useT } from '../i18n'
import { errorText } from '../state/studio'
import { putVideo } from '../state/videos'
import { ErrorNote, Spinner } from './ui'

/** A film made in the workspace goes to the other videos, where it stays. Without it a film is gone with the page. */
export function KeepVideo({ film, title, onKept }: { film: Blob; /** What it is called there. */ title: string; onKept?: () => void }) {
  const t = useT()
  const [state, setState] = useState<'open' | 'busy' | 'done'>('open')
  const [error, setError] = useState<string | null>(null)
  const keep = async () => {
    setState('busy')
    setError(null)
    try {
      putVideo(await videosApi.keep(film, title))
      setState('done')
      onKept?.()
    } catch (err) {
      setState('open')
      setError(errorText(err))
    }
  }
  if (state === 'done')
    return (
      <span className="tool-note" role="status">
        <Check width={14} height={14} strokeWidth={2} aria-hidden /> {t('video.keep.done')}
      </span>
    )
  return (
    <>
      <button type="button" className="btn btn--secondary btn--sm" disabled={state === 'busy'} onClick={() => void keep()}>
        {state === 'busy' ? <Spinner size={13} /> : <Film width={14} height={14} strokeWidth={1.75} aria-hidden />}
        {t('video.keep.button')}
      </button>
      {error && <ErrorNote>{error}</ErrorNote>}
    </>
  )
}
