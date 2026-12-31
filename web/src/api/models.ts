// Model manager API (server: studio_server/models.py, SPEC.md "Model manager and catalog").
// Network rule: Studio is offline. The only requests that reach the internet are the
// downloads the person starts here; the server fetches them from the catalog hosts.

import { request } from './client'

export type ModelRole = 'singing' | 'control' | 'music' | 'video' | 'tts' | 'asr' | 'diarization' | 'lora' | 'chat' | 'image' | 'helper' | 'dictation' | 'embedding' | 'upscale' | 'vision' | 'engine'
export type ModelBackend = 'mlx' | 'llamacpp' | 'drawthings' | 'sdcpp' | 'sherpa' | 'diffsinger' | 'acestep' | 'wav2lip' | 'vision'
export type ModelState =
  | 'not_installed'
  | 'partial'
  | 'queued'
  | 'downloading'
  | 'verifying'
  | 'installing'
  | 'paused'
  | 'failed'
  | 'installed'
export type FitLevel = 'good' | 'tight' | 'partial' | 'cpu' | 'too_large' | 'unsupported' | 'unknown'
export type FitReason =
  | 'fits_unified'
  | 'close_other_apps'
  | 'not_enough_memory'
  | 'fits_vram'
  | 'partial_offload'
  | 'cpu_only'
  | 'cpu_small'
  | 'mlx_needs_apple_silicon'
  | 'ram_unknown'
  | 'platform'
export type JobPhase = 'check' | 'download' | 'verify' | 'unpack'
export type JobErrorCode =
  | 'checksum'
  | 'network'
  | 'http'
  | 'host_not_allowed'
  | 'redirect_not_allowed'
  | 'disk_full'
  | 'not_writable'
  | 'drive_error'
  | 'unsafe_archive'
  | 'verify_failed'
  | 'too_large'
  | 'internal'

export interface ModelLicense {
  id: string
  name: string
  url: string
  requires_acceptance: boolean
  accepted: boolean
  accepted_at: string | null
  /** The terms limit what the model may be used for (catalog entries only). */
  restricted?: boolean
  /** Parts of the entry with terms of their own. */
  more?: { name: string; url: string }[]
}

export interface ModelFit {
  fit: FitLevel
  reason: FitReason | string
  needed_bytes?: number | null
}

export interface ModelJobError {
  code: JobErrorCode | string
  message: string
  /** verify_failed: the files that do not match */
  files?: string[]
  file?: string
  status?: number
  [key: string]: unknown
}

export interface ModelJob {
  kind: 'download' | 'verify'
  state: 'queued' | 'running' | 'paused' | 'failed' | 'done' | 'canceled'
  phase: JobPhase | null
  file: string | null
  bytes_done: number
  bytes_total: number
  progress: number | null
  speed_bps: number | null
  eta_seconds: number | null
  error: ModelJobError | null
  /** A file arrives from the own drive: it can be canceled, not paused. */
  importing?: boolean
  started_at: string | null
  finished_at: string | null
}

export interface ModelFile {
  path: string
  size: number
  state: 'missing' | 'partial' | 'complete'
  present_bytes: number
  verified: boolean
}

export type Compatibility = {
  level: 'tested' | 'compatible' | 'experimental' | 'limited' | 'incompatible'
  reason: 'architecture' | 'ready' | 'platform' | 'invalid' | 'space' | 'memory' | 'failed' | 'passed' | 'verify' | 'resources' | 'experimental'
  check?: 'checked' | 'mapped' | 'deferred' | 'passed' | 'failed' | 'invalid' | null
  engine: string
  architecture?: string
  download_bytes: number
  dependencies: string[]
}
export interface HubResults { repos: string[]; files: HubFile[]; issue?: 'license' | 'components' | 'format' | 'private' | 'not_chat' | 'revision' }

export interface Model {
  render_target?: string | null
  /** stable-diffusion.cpp: this image model can follow an instruction about a picture. */
  edits?: boolean
  compatibility?: Compatibility
  id: string
  name: string
  variant: string
  role: ModelRole
  roles: ModelRole[]
  format: string
  backend: ModelBackend | string
  bundle: 'core' | 'extra' | 'optional' | string
  required: boolean
  vision: boolean
  description: string
  license: ModelLicense
  size_bytes: number
  /** still to download: the size to show */
  remaining_bytes: number
  /** space it needs on the disk (with room for unpacking): only for the check of the free space */
  missing_bytes: number
  min_ram_gb: number
  recommended_ram_gb: number
  platforms: string[]
  supported: boolean
  /** null for engines */
  fit: ModelFit | null
  /** Without a graphics card (fit "cpu"): about how long one picture or clip takes. */
  guide_seconds?: number | null
  recommended: boolean
  requires: { id: string; installed: boolean }[]
  install: 'complete' | 'partial' | 'missing'
  verified: boolean
  state: ModelState
  job: ModelJob | null
  active: boolean
  files: ModelFile[]
  /** False for an unpacked archive: nothing is left to compare with the checksum. */
  checkable?: boolean
  path: string
  /** The full folder on this computer. */
  folder?: string
  source: { repo?: string; revision?: string } | null
  /** No longer used by Studio (catalog `retired`): listed only while on disk, can only be removed. */
  retired?: boolean
  can_import?: boolean
}

export interface ActiveModels {
  chat: string | null
  source: 'setting' | 'default' | 'env' | 'auto' | 'none' | string
  backend: string | null
  /** Image model sd.cpp renders with (Windows/Linux); null with Draw Things. */
  image?: string | null
}

export interface ModelList {
  catalog: { schema: number; updated: string; hosts: string[] }
  platform: string
  backend: string
  active: ActiveModels
  disk_free_bytes: number | null
  models: Model[]
  /** Ids of added community models this version cannot use. */
  unusable?: string[]
  /** Files of added community models that stand in no list any more (it was damaged). */
  unlisted?: { id: string; size_bytes: number }[]
}

export interface Preset {
  ids: string[]
  chat: string | null
  image: string | null
  extras: string[]
  engines: string[]
  /** size of the whole set */
  download_bytes: number
  /** still to download: the size the welcome screen shows */
  remaining_bytes: number
  /** space it needs on the disk (with room for unpacking): only for the check of the free space */
  missing_bytes: number
  fits_disk: boolean
  /** ids whose license still needs acceptance */
  licenses: string[]
}

export type PresetName = 'recommended' | 'without_extras' | 'minimal'

export interface ModelOption {
  id: string
  name: string
  variant: string
  backend: string
  size_bytes: number
  fit: FitLevel | null
  reason: string | null
  recommended: boolean
  installed: boolean
  vision: boolean
  description: string
}

export interface HardwareSummary {
  os: string
  arch: string
  ram_bytes: number | null
  apple_silicon: boolean
  gpus: { name: string; vendor: string; vram_bytes: number | null }[]
  budget: { gpu_bytes: number | null; ram_bytes: number | null; unified: boolean; kind: string }
}

export interface Recommendations {
  platform: string
  hardware: HardwareSummary
  backend: string
  disk_free_bytes: number | null
  needs_setup: boolean
  onboarding_done: boolean
  presets: Record<PresetName, Preset>
  chat: ModelOption[]
  image: ModelOption[]
  extras: ModelOption[]
}

/** GET /api/hardware */
export interface Hardware {
  os: string
  os_version?: string | null
  arch: string
  cpu?: string | null
  cpu_cores?: number | null
  ram_bytes: number | null
  apple_silicon: boolean
  unified_memory?: boolean
  gpus: { name: string; vendor: string; vram_bytes: number | null; driver?: string | null; metal?: string | null; cores?: number | null }[]
  nvidia_smi?: boolean
  vulkan?: boolean
  metal?: boolean
  budget: { gpu_bytes: number | null; ram_bytes: number | null; unified: boolean; kind: string }
  disk_free_bytes: number | null
  recommended_backend: string
  llm_backend?: string | null
}

/** `models` block of /api/status */
export interface ModelsStatus {
  active_chat: string | null
  downloads: {
    id: string
    name: string
    kind: 'download' | 'verify'
    state: string
    progress: number | null
    bytes_done: number
    bytes_total: number
    speed_bps: number | null
    eta_seconds: number | null
  }[]
  network: boolean
  needs_setup: boolean
  /** A chat model is installed, but the active one is missing or incomplete (community models are never picked automatically). */
  choose_chat?: boolean
  /** Folder of the models while its drive is not connected, else null (missing on older servers). */
  drive_missing?: string | null
}

/** SSE event "models" */
export interface ModelEvent {
  id: string
  state: ModelState
  install: Model['install']
  verified: boolean
  job: ModelJob | null
}

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await request(path, init)
  const text = await res.text()
  return (text ? JSON.parse(text) : undefined) as T
}

const post = (data?: unknown): RequestInit => ({ method: 'POST', body: JSON.stringify(data ?? {}) })
const path = (id: string, action = '') => `/api/models/${encodeURIComponent(id)}${action ? `/${action}` : ''}`

export interface HubFile {
  compatibility?: Compatibility
  components?: { filename: string; size: number; sha256: string }[]
  weight_size?: number
  shards?: { filename: string; size: number; sha256: string }[]
  parts?: { filename: string; size: number; sha256: string }[]
  projector?: { filename: string; size: number; sha256: string } | null
  repo: string
  filename: string
  revision: string
  sha256: string
  size: number
  license: string
}

export const modelsApi = {
  setEmbedding: (id: string) => json<{ model: Model }>('/api/models/active', post({ role: 'embedding', id })),
  setDictation: (id: string) => json<{ model: Model }>('/api/models/active', post({ role: 'dictation', id })),
  searchHub: (query: string, format: string) => json<HubResults>('/api/models/hub/search', post({ query, format })),
  registerHub: (file: HubFile) => json<{ id: string }>('/api/models/hub/register', post(file)),
  list: () => json<ModelList>('/api/models'),
  get: (id: string) => json<Model>(path(id)),
  recommendations: () => json<Recommendations>('/api/models/recommendations'),
  hardware: (refresh = false) => json<Hardware>(`/api/hardware${refresh ? '?refresh=1' : ''}`),
  acceptLicense: (id: string, accepted = true) => json<Model>(path(id, 'license'), post({ accepted })),
  /** 202: queued ids (engines it needs come first). 409 license_required, 422 unsupported, 507 disk_full. */
  download: (id: string, acceptLicense = false) =>
    json<{ queued: string[]; model: Model }>(path(id, 'download'), post(acceptLicense ? { accept_license: true } : {})),
  resume: (id: string) => json<{ queued: string[]; model: Model }>(path(id, 'resume'), post()),
  pause: (id: string) => json<Model>(path(id, 'pause'), post()),
  cancel: (id: string) => json<Model>(path(id, 'cancel'), post()),
  verify: (id: string) => json<Model>(path(id, 'verify'), post()),
  /** Moves the files to the Trash. 409 active_model | job_running | in_use | not_installed. */
  remove: (id: string) =>
    json<{ id: string; trashed: string[]; notice?: string | null; model: Model }>(path(id), { method: 'DELETE' }),
  /** Takes an added community model off the list. 409 files_left: its files have to go first. */
  unregister: (id: string) => json<{ id: string }>(path(id, 'registration'), { method: 'DELETE' }),
  setActiveChat: (id: string) => json<{ active: ActiveModels; model: Model }>('/api/models/active', post({ role: 'chat', id })),
  /** sd.cpp image model (Windows/Linux). 422 not_image, 409 not_installed. */
  setActiveImage: (id: string) => json<{ active: ActiveModels; model: Model }>('/api/models/active', post({ role: 'image', id })),
  finishOnboarding: (done = true) => json<{ onboarding_done: boolean }>('/api/models/onboarding', post({ done })),
}
