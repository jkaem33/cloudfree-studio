// Backup and restore (server: studio_server/backup_api.py). Everything stays on this computer.

import { request } from './client'

export type BackupKind = 'create' | 'verify' | 'restore'

export interface BackupResult {
  kind: BackupKind
  path: string
  ok: boolean
  files?: number
  detail?: string
  at: string
}

/** What the last start did with a backup that waited for it. */
export interface RestoreResult {
  at: string
  ok: boolean
  detail?: string
  /** Folder with the content from before. */
  kept?: string | null
}

/** The automatic backup (server: backup_auto.py). */
export interface BackupAuto {
  every: BackupEvery
  path: string | null
  keep: number
  keep_choices: number[]
  last: string | null
  /** Why the last try failed. */
  error: string | null
  next: string | null
  /** false: the drive with the folder is not there; the backup waits for it. */
  connected: boolean | null
}
export type BackupEvery = 'off' | 'day' | 'week'

/** GET /api/backup */
export interface BackupView {
  allowed: boolean
  reason: string | null
  running: { kind: BackupKind; path: string; done: number; total: number } | null
  last: BackupResult | null
  pending: { from: string; created_at: string | null; files: number } | null
  restored: RestoreResult | null
  kept: { path: string; name: string; ready: boolean }[]
  restart: 'auto' | 'manual'
  /** Missing on a server older than 3.2. */
  auto?: BackupAuto
}

export interface BackupFolders {
  path: string
  name: string
  display: string
  parent: string | null
  folders: { name: string; path: string; backup: boolean }[]
  more: number
  backup: boolean
  writable: boolean
  places: { name: string; path: string }[]
}

export interface BackupPlan {
  path: string
  name: string
  files: number
  bytes: number
  /** Space the copy needs on that drive, which counts in blocks. */
  needed: number
  free: number | null
  same_drive: boolean
}

const url = (action = '') => `/api/backup${action && `/${action}`}`

async function call<T>(action = '', body?: unknown, signal?: AbortSignal): Promise<T> {
  const init: RequestInit = body === undefined ? { signal } : { method: 'POST', body: JSON.stringify(body), signal }
  return (await (await request(url(action), init)).json()) as T
}

export const backupApi = {
  state: (signal?: AbortSignal) => call<BackupView>('', undefined, signal),
  folders: (path: string | null, signal?: AbortSignal) =>
    call<BackupFolders>(path ? `folders?path=${encodeURIComponent(path)}` : 'folders', undefined, signal),
  plan: (path: string) => call<BackupPlan>('plan', { path }),
  start: (kind: BackupKind, path: string) => call<BackupView>(kind, { path }),
  auto: (change: { every: BackupEvery; path?: string; keep?: number }) => call<BackupView>('auto', change),
  /** Stops what runs, or gives up a restore that waits for the restart. */
  cancel: () => call<BackupView>('cancel', {}),
  seen: () => call<BackupView>('seen', {}),
  restart: () => call<{ restarting: boolean }>('restart', {}),
}
