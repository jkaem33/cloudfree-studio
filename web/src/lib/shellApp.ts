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
