import { useCallback, useEffect } from 'react'
import { adoptServerLang, firstLang, getLang, hasStoredLang, setLang, useLang, useT } from '../i18n'
import { useStudio } from '../state/studio'

/** Once for the whole app: a page without an own choice follows this Studio, and a new Studio follows the browser. */
export function useFirstLanguage() {
  const { settings, patchSettings, connection } = useStudio()
  const { language, language_auto: auto } = settings ?? {}
  useEffect(() => {
    if (!auto || !language) return adoptServerLang(language)
    if (connection === 'offline') return
    // chosen in this browser before, with another Studio at the same address
    const known = hasStoredLang()
    const lang = known ? getLang() : firstLang(language)
    setLang(lang, { persist: false })
    if (known || lang !== language) patchSettings({ language: lang, language_auto: !known }).catch(() => undefined)
  }, [auto, language, connection, patchSettings])
}

/** Says which language Studio took by itself. `keep`: the person has seen it and went on. */
export function useLanguageNotice() {
  const { settings, patchSettings } = useStudio()
  const lang = useLang()
  const t = useT()
  const auto = !!settings?.language_auto
  const keep = useCallback(() => {
    if (auto) patchSettings({ language: getLang() }).catch(() => undefined)
  }, [auto, patchSettings])
  const other = lang === 'de' ? 'en' : 'de'
  const change = () => {
    setLang(other)
    patchSettings({ language: other }).catch(() => undefined)
  }
  return {
    keep,
    text: auto ? t('common.language.first') : null,
    button: auto && <button type="button" className="link-btn" lang={other} onClick={change}>{t('common.language.switchTo')}</button>,
  }
}
