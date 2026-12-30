import { useCallback, useEffect, useRef, useState } from 'react'
import { modelsApi, type Model, type ModelEvent, type ModelList } from '../api/models'
import type { Status } from '../api/types'
import { MODELS_EVENT, errorText, useStudio } from './studio'
import { applyEvent, isBusy } from '../lib/models'
import type { ModelPurpose } from '../lib/modelPurpose'
import { useLang } from '../i18n'

/** Window event: open the Models page (palette, model pill, settings, onboarding). */
export const MODELS_PAGE_EVENT = 'studio:open-models'
export const MODELS_PATH = '/models'
/** Window event: open the welcome screen with the set for this computer again (Models page). */
export const SETUP_EVENT = 'studio:setup'

export type { ModelPurpose }

let wanted: ModelPurpose | null = null
/** The purpose the page was opened at; read once by the page. */
export function takePurpose(): ModelPurpose | null {
  const purpose = wanted
  wanted = null
  return purpose
}

/** Opens the Models page, at one purpose if given. Also usable as a click handler: the event counts as no purpose. */
export function openModelsPage(purpose?: ModelPurpose | object) {
  wanted = typeof purpose === 'string' ? purpose : null
  window.dispatchEvent(new Event(MODELS_PAGE_EVENT))
}

/** States after which the whole list is fetched again (sizes, files, active model, free space). */
const SETTLED = new Set(['installed', 'not_installed', 'partial', 'paused', 'failed'])

/**
 * The model catalog with live progress: loaded while `enabled`, merged with the SSE "models"
 * events, fetched again when a job settles, the active chat model changes or the language
 * changes (descriptions come from the server in the UI language).
 */
export function useModelList(enabled: boolean) {
  const { status, connection } = useStudio()
  const lang = useLang()
  const [list, setList] = useState<ModelList | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const seq = useRef(0)
  const lastEvent = useRef(0)
  const reloadTimer = useRef<number | undefined>(undefined)

  const reload = useCallback(async () => {
    const n = ++seq.current
    setLoading(true)
    try {
      const data = await modelsApi.list()
      if (n !== seq.current) return null
      setList(data)
      setError(null)
      return data
    } catch (err) {
      if (n === seq.current) setError(errorText(err))
      return null
    } finally {
      if (n === seq.current) setLoading(false)
    }
  }, [])

  /** Several events settle at once (an engine, then its model): one reload for all. */
  const reloadSoon = useCallback(() => {
    window.clearTimeout(reloadTimer.current)
    reloadTimer.current = window.setTimeout(() => void reload(), 250)
  }, [reload])

  useEffect(() => () => window.clearTimeout(reloadTimer.current), [])

  useEffect(() => {
    if (enabled && connection !== 'offline') void reload()
  }, [enabled, connection, lang, reload])

  useEffect(() => {
    if (!enabled) return
    const on = (e: Event) => {
      const ev = (e as CustomEvent).detail as ModelEvent | undefined
      if (!ev || typeof ev.id !== 'string') return
      lastEvent.current = Date.now()
      setList((l) => (l ? { ...l, models: applyEvent(l.models, ev) } : l))
      if (SETTLED.has(ev.state)) reloadSoon()
    }
    window.addEventListener(MODELS_EVENT, on)
    return () => window.removeEventListener(MODELS_EVENT, on)
  }, [enabled, reloadSoon])

  // another tab or the Mac app switched the chat model
  const activeChat = status?.models?.active_chat
  const shownActive = list?.active.chat
  useEffect(() => {
    if (enabled && list && activeChat !== undefined && activeChat !== shownActive) reloadSoon()
  }, [enabled, list, activeChat, shownActive, reloadSoon])

  // safety net: while something runs and no event arrived for a while (SSE reconnecting), poll
  const busy = !!list?.models.some(isBusy)
  useEffect(() => {
    if (!enabled || !busy) return
    const id = window.setInterval(() => {
      if (Date.now() - lastEvent.current > 4000) void reload()
    }, 4000)
    return () => window.clearInterval(id)
  }, [enabled, busy, reload])

  /** Put an answer of an action (a fresh Model) into the list right away. */
  const replace = useCallback((m: Model) => {
    setList((l) => (l ? { ...l, models: l.models.map((x) => (x.id === m.id ? m : x)) } : l))
  }, [])

  return { list, error, loading, reload, reloadSoon, replace }
}

/**
 * Name of the image model stable-diffusion.cpp renders with (Windows/Linux), for the composer's
 * "Z-Image Turbo" line; null with Draw Things (the Mac names its fixed models itself) and until
 * the catalog entry has been read once.
 */
export function useImageModelName(status: Pick<Status, 'features'> | null | undefined): string | null {
  const images = status?.features?.images
  const id = images?.engine === 'sdcpp' ? (images.model ?? null) : null
  const [known, setKnown] = useState<{ id: string; name: string } | null>(null)
  useEffect(() => {
    if (!id || known?.id === id) return
    let cancelled = false
    modelsApi
      .get(id)
      .then((m) => !cancelled && setKnown({ id, name: m.name }))
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [id, known?.id])
  return id && known?.id === id ? known.name : null
}
