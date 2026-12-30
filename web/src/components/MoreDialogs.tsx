import { useCallback, useEffect, useState } from 'react'
import { MORE_EVENT, type MorePage } from '../state/more'
import { useStudio } from '../state/studio'
import { modalOpen } from './Controls'
import { PackDialog, packResult } from './PackDialog'
import { SelfCheck } from './SelfCheck'
import { Tour, TourOffer } from './Tour'
import { UsageOverview } from './UsageOverview'

/** The one place where the self-check, the overview, the tour and the packages open (state/more.ts). */
export function MoreDialogs() {
  const { status } = useStudio()
  // an import loads the page again: what it did is said here afterwards
  const [result, setResult] = useState(packResult)
  const [page, setPage] = useState<MorePage | null>(result ? 'pack' : null)
  useEffect(() => {
    const on = (e: Event) => {
      const wanted = (e as CustomEvent<MorePage>).detail
      // the menu or dialog with the entry closes in the same moment
      requestAnimationFrame(() => { if (!modalOpen()) setPage(wanted) })
    }
    window.addEventListener(MORE_EVENT, on)
    return () => window.removeEventListener(MORE_EVENT, on)
  }, [])
  const close = useCallback(() => {
    setPage(null)
    setResult(null)
  }, [])
  return (
    <>
      {page === 'check' && <SelfCheck version={status?.version ?? '–'} onClose={close} />}
      {page === 'usage' && <UsageOverview onClose={close} />}
      {page === 'pack' && <PackDialog result={result} onClose={close} />}
      {page === 'tour' ? <Tour onEnd={close} /> : <TourOffer />}
    </>
  )
}
