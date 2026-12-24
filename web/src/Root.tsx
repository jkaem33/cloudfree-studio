import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import { Crash } from './components/Crash'
import { useLang } from './i18n'
import { applyTheme, printLight } from './lib/theme'
import { keepPage } from './lib/history'

/** Re-renders the app when the UI language changes (memoised parts update through useT/useLang). */
function I18nRoot() {
  useLang()
  return <App />
}

export function start() {
  applyTheme()
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', applyTheme)
  window.addEventListener('beforeprint', printLight)
  window.addEventListener('afterprint', applyTheme)
  // After every other listener, so that Backspace still works where it has a meaning
  window.addEventListener('keydown', keepPage)
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <Crash>
        <I18nRoot />
      </Crash>
    </StrictMode>,
  )
}
