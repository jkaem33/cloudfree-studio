import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './styles/tokens.css'
import './styles/app.css'
import App from './App'
import { useLang } from './i18n'

/** Re-renders the app when the UI language changes (memoised parts update through useT/useLang). */
function I18nRoot() {
  useLang()
  return <App />
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <I18nRoot />
  </StrictMode>,
)
