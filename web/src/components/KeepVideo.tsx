import { useState } from 'react'
import { Check, Film } from 'lucide-react'
import { videosApi } from '../api/videos'
import { useT } from '../i18n'
import { errorText } from '../state/studio'
import { putVideo } from '../state/videos'
import { ErrorNote, Spinner } from './ui'

/** A film made in the workspace goes to the other videos, where it stays. Without it a film is gone with the page. */
export function KeepVideo({ film, onKept }: { film: Blob | string; onKept?: () => void }) {
  const t = useT()
  const [state, setState] = useState<'open' | 'busy' | 'done'>('open')
  const [error, setError] = useState<string | null>(null)
  const keep = async () => {
    setState('busy')
    setError(null)
    try {
      const blob = typeof film === 'string' ? await (await fetch(film)).blob() : film
      putVideo(await videosApi.keep(blob, t('video.keep.title')))
      setState('done')
      onKept?.()
    } catch (err) {
      setState('open')
      setError(errorText(err))
    }
  }
  return (
    <>
      <button type="button" className="btn btn--secondary btn--sm" disabled={state !== 'open'} onClick={() => void keep()}>
        {state === 'busy' ? <Spinner size={13} /> : state === 'done' ? <Check width={14} height={14} strokeWidth={2} aria-hidden /> : <Film width={14} height={14} strokeWidth={1.75} aria-hidden />}
        {t(state === 'done' ? 'video.keep.done' : 'video.keep.button')}
      </button>
      {error && <ErrorNote>{error}</ErrorNote>}
    </>
  )
}
