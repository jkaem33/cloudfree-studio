/** Paper is white: a page in the dark theme prints in the light one. */
export function printLight() {
  document.documentElement.dataset.theme = 'light'
}

export type Theme = 'light' | 'dark' | 'system'

export function themePreference(): Theme {
  const saved = localStorage.getItem('studio.theme')
  return saved === 'dark' || saved === 'system' ? saved : 'light'
}

/** The same rule stands in public/theme.js, which runs before the first paint. */
export function applyTheme() {
  const preference = themePreference()
  const dark = preference === 'dark' || (preference === 'system' && matchMedia('(prefers-color-scheme: dark)').matches)
  document.documentElement.dataset.theme = dark ? 'dark' : 'light'
  if (glassOff()) document.documentElement.dataset.glass = 'off'
  else delete document.documentElement.dataset.glass
  if (safeColors()) document.documentElement.dataset.colors = 'safe'
  else delete document.documentElement.dataset.colors
  document.documentElement.style.removeProperty('background-color') // set by theme.js for the first moment only
  // the browser's own bar and controls
  document.querySelector('meta[name="color-scheme"]')?.setAttribute('content', dark ? 'dark' : 'only light')
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', dark ? '#191a1c' : '#ffffff')
}

/** Settings and the command palette both set it, so an open settings page has to hear about it. */
export function setTheme(theme: Theme) {
  localStorage.setItem('studio.theme', theme)
  applyTheme()
  window.dispatchEvent(new Event('studio:theme'))
}

/**
 * "Reduce transparency": bars and menus without glass. WebKit does not tell a page about the
 * system's own setting. The Linux app starts without glass: its WebKit often draws no blur,
 * and content would show through sharply.
 */
export function glassOff(): boolean {
  const saved = localStorage.getItem('studio.glass')
  return saved ? saved === 'off' : /Linux/.test(navigator.userAgent) && !/Chrome|Firefox|Android/.test(navigator.userAgent)
}

export function setGlassOff(off: boolean) {
  localStorage.setItem('studio.glass', off ? 'off' : 'on')
  applyTheme()
  window.dispatchEvent(new Event('studio:theme'))
}

/** "Colors that are easier to tell apart": status, difference and chart colours for color-blind people (tokens.css). */
export function safeColors(): boolean {
  return localStorage.getItem('studio.colors') === 'safe'
}

export function setSafeColors(on: boolean) {
  if (on) localStorage.setItem('studio.colors', 'safe')
  else localStorage.removeItem('studio.colors')
  applyTheme()
  window.dispatchEvent(new Event('studio:theme'))
}

export function onTheme(listener: () => void) {
  window.addEventListener('studio:theme', listener)
  return () => window.removeEventListener('studio:theme', listener)
}
