import { useEffect } from 'react'
import { useToast } from '../components/ui'
import { t } from '../i18n'

declare global {
  interface Window {
    /** Set by the app for Windows and Linux before the page loads (`APP_MARK` in its main.rs). */
    __cloudfreeApp?: string
  }
}

/** Whose window shows this page: the app for the Mac, the one for Windows and Linux, or a browser (null). */
export function shellApp(): 'mac' | 'desktop' | null {
  if (window.__cloudfreeApp === 'desktop') return 'desktop'
  return navigator.userAgent.includes('CloudfreeApp/') ? 'mac' : null
}

/** What the app for Windows and Linux says about a file it puts into the Downloads folder (`tell_page` in its shell.rs). */
interface Saved {
  name: string
  folder: string
  state: 'saving' | 'saved' | 'failed'
}
/** An address the app takes for itself: it opens the folder and no window (`DOWNLOADS_PATH` in its shell.rs). */
const FOLDER = '/app/downloads'
/** A small file is there before this; a large one says that it is on its way, so nobody clicks again. */
const SLOW_MS = 700

/** That app has no bar for downloads like a browser and asks for no place like the Mac app: the page says where a file went. */
export function useSavedFiles() {
  const toast = useToast()
  useEffect(() => {
    const slow = new Map<string, number>()
    let over = { name: '', at: 0 }  // the two messages about a tiny file can arrive in the wrong order
    const listen = (e: Event) => {
      const { name, folder, state } = (e as CustomEvent<Saved>).detail
      window.clearTimeout(slow.get(name))
      slow.delete(name)
      if (state !== 'saving') over = { name, at: Date.now() }
      else if (over.name !== name || Date.now() - over.at > 1000)
        slow.set(name, window.setTimeout(() => toast(t('shell.saved.saving', { name })), SLOW_MS))
      if (state === 'saved')
        toast(t('shell.saved.done', { name, folder }), 'neutral', { label: t('shell.saved.open'), onClick: () => void window.open(FOLDER, '_blank') })
    }
    window.addEventListener('studio:saved', listen)
    return () => {
      window.removeEventListener('studio:saved', listen)
      slow.forEach((timer) => window.clearTimeout(timer))
    }
  }, [toast])
}
