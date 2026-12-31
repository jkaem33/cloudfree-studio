import { useEffect, useState } from 'react'
import type { MessageKey } from '../i18n'
import { shellApp } from './shellApp'

/**
 * System notifications and the tab title. Studio runs on http://localhost, which browsers
 * treat as a secure context, so the Notification API works without HTTPS. Both are opt-in
 * per browser (the permission belongs to the browser, not to Studio's server), so the
 * choice lives in this browser's localStorage.
 */
const KEY = 'studio.mitteilungen.v1'
const CHANGE = 'studio:mitteilungen'

export interface NotifyPrefs {
  /** System notification when an image job is done or failed (only while Studio is not in front). */
  fertig: boolean
  /** Progress in the tab title ("62 % · B-0004"). */
  titel: boolean
  /** System notification when a chat answer is ready and its chat is not in sight. */
  chat: boolean
}

const DEFAULTS: NotifyPrefs = { fertig: false, titel: true, chat: false }

export function loadNotifyPrefs(): NotifyPrefs {
  try {
    const raw = localStorage.getItem(KEY)
    if (!raw) return DEFAULTS
    const d = JSON.parse(raw) as Partial<NotifyPrefs>
    return { fertig: d.fertig === true, titel: d.titel !== false, chat: d.chat === true }
  } catch {
    return DEFAULTS
  }
}

export function saveNotifyPrefs(prefs: NotifyPrefs) {
  try {
    localStorage.setItem(KEY, JSON.stringify(prefs))
  } catch {
    /* private mode: the choice holds until reload */
  }
  window.dispatchEvent(new CustomEvent(CHANGE, { detail: prefs }))
}

/** The prefs, kept in sync across components and tabs. */
export function useNotifyPrefs(): [NotifyPrefs, (patch: Partial<NotifyPrefs>) => void] {
  const [prefs, setPrefs] = useState(loadNotifyPrefs)
  useEffect(() => {
    const on = () => setPrefs(loadNotifyPrefs())
    window.addEventListener(CHANGE, on)
    window.addEventListener('storage', on)
    return () => {
      window.removeEventListener(CHANGE, on)
      window.removeEventListener('storage', on)
    }
  }, [])
  const update = (patch: Partial<NotifyPrefs>) => saveNotifyPrefs({ ...loadNotifyPrefs(), ...patch })
  return [prefs, update]
}

export type Permission = NotificationPermission | 'unsupported'

export function notifyPermission(): Permission {
  // The app for Windows and Linux passes none on to the system, whatever its web view says
  return typeof Notification === 'undefined' || shellApp() === 'desktop' ? 'unsupported' : Notification.permission
}

/** Why none can come, in words for the place Studio runs in; null: they come, or Studio can still ask. */
export function notifyProblem(permission: Permission = notifyPermission()): MessageKey | null {
  if (permission === 'unsupported') return shellApp() ? 'shell.settings.notify.unsupportedApp' : 'shell.settings.notify.unsupported'
  if (permission === 'denied') return shellApp() === 'mac' ? 'shell.settings.notify.blockedMac' : 'shell.settings.notify.blocked'
  return null
}

/** Ask the browser once; resolves with what it answered. */
export async function askNotifyPermission(): Promise<Permission> {
  const known = notifyPermission()
  if (known !== 'default') return known
  try {
    return await Notification.requestPermission()
  } catch {
    return Notification.permission
  }
}

/** Studio is not what the owner looks at right now (other app, other tab, minimised). */
export function studioInBackground(): boolean {
  return document.visibilityState !== 'visible' || !document.hasFocus()
}

/**
 * Show a Mac notification when allowed and wanted. Returns the notification (or null).
 * `onOpen` runs when it is clicked: Studio comes to the front first.
 */
export function notifyMac(title: string, body: string, opts: NotifyOptions) {
  return loadNotifyPrefs().fertig ? show(title, body, opts) : null
}

/** The same for an answer in the chat, with its own switch. */
export function notifyChat(title: string, body: string, opts: NotifyOptions) {
  return loadNotifyPrefs().chat ? show(title, body, opts) : null
}

/** The same for a schedule: each one has its own switch, which the server keeps. */
export const notifySchedule = (title: string, body: string, opts: NotifyOptions) => show(title, body, opts)

interface NotifyOptions {
  tag: string
  icon?: string
  onOpen?: () => void
}

function show(title: string, body: string, opts: NotifyOptions) {
  if (notifyPermission() !== 'granted') return null
  try {
    const n = new Notification(title, { body, tag: opts.tag, icon: opts.icon, silent: false })
    n.onclick = () => {
      window.focus()
      opts.onOpen?.()
      n.close()
    }
    return n
  } catch {
    return null
  }
}
