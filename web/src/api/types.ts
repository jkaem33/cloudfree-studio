// Types for the Studio server API (see SPEC.md, section "API").
// Optional fields are ones SPEC.md does not pin down; the UI tolerates their absence.

export type LlmState = 'unloaded' | 'loading' | 'ready' | 'generating'
export type Workbench = 'frei' | 'text' | 'bild'
export type Preset = 'entwurf' | 'final'
export type JobState = 'wartet' | 'laedt_modell' | 'druckt' | 'fertig' | 'fehler' | 'abgebrochen'

export interface Job {
  id: string
  sheet: string
  prompt: string
  negative_prompt?: string
  preset: Preset
  width: number
  height: number
  seed: number
  state: JobState
  created_at: string
  started_at?: string | null
  finished_at?: string | null
  expected_seconds?: number | null
  progress?: number | null
  step_estimate?: number | null
  steps?: number | null
  image_id?: string | null
  error?: string | null
  parent_id?: string | null
  /** Optional hint while waiting, e.g. the image engine is not ready. */
  note?: string | null
  /** Real sampling step from the engine output; null while the model loads. */
  step?: number | null
  /** What the running job does right now. */
  phase?: JobPhase | null
  /** Seconds left: from the real step rate once 2+ steps are done, else from timing.json. */
  remaining_seconds?: number | null
  /** false when progress comes from real engine steps. */
  estimated?: boolean | null
  /** Engine that runs (or ran) this job; set when it starts. */
  engine?: string | null
  /** Display name of that engine as the server reports it. */
  engine_label?: string | null
}

export type JobPhase = 'wartet' | 'laedt_modell' | 'rechnet' | 'speichert'

/** The one image engine (draw-things-cli). Optional fields only to survive an older server. */
export interface EngineStatus {
  /** "drawthings" */
  id?: string
  /** "Draw Things Engine" */
  label?: string
  version?: string | null
  ready: boolean
  /** German problem text, null when ready. */
  detail: string | null
  models_missing: string[]
  /** Time per preset at 1216×896 (see EngineEstimate). */
  estimates?: Partial<Record<Preset, EngineEstimate>> | null
}

/** Why Qwen was last unloaded in this server run: idle timer, the owner, or an image job. */
export type LlmUnloadReason = 'leerlauf' | 'manuell' | 'bild'

export interface LlmStatus {
  model: string
  state: LlmState
  /** Minutes without use before Qwen unloads itself (STUDIO_LLM_IDLE_MINUTES); 0 = never. */
  idle_unload_minutes?: number
  /** ISO-8601 UTC time of the planned auto-unload; null when none is pending. */
  unload_at?: string | null
  last_unload_reason?: LlmUnloadReason | null
}

export interface Status {
  llm: LlmStatus
  /** The local image engine (headless binary). Optional only to survive an older server. */
  engine?: EngineStatus
  queue: { waiting: number; running: Job | null }
  workbench: Workbench
  /** Optional: learned durations in seconds per preset for 1216×896 (timing.json). */
  estimates?: Partial<Record<Preset, number>>
  /** Optional: total number of images in the gallery. */
  images_total?: number
}

export interface ChatSummary {
  id: string
  title: string
  updated_at: string
  preview?: string
}

export interface MessageStats {
  tokens?: number
  tokens_per_second?: number
  seconds?: number
  /** How long Qwen thought before answering (only with Denken on). */
  thinking_seconds?: number
}

export interface ChatMessage {
  id?: string
  role: 'user' | 'assistant'
  content: string
  thinking?: string | null
  stats?: MessageStats | null
  created_at?: string
  error?: string | null
  stopped?: boolean
}

export interface Chat extends ChatSummary {
  messages: ChatMessage[]
  /** The server is still writing an answer in this chat (it keeps going if the client disconnects). */
  generating?: boolean
}

export interface StudioImage {
  id: string
  /** File name in medien/bilder as the server stores it. */
  file?: string
  filename?: string
  url?: string
  /** Small WebP preview under /media/vorschau/. */
  thumb_url?: string
  prompt: string
  negative_prompt?: string
  preset: Preset
  width: number
  height: number
  seed: number
  seconds?: number | null
  duration_seconds?: number | null
  created_at: string
  job_id?: string | null
  sheet?: string | null
  parent_id?: string | null
  /** Engine id that produced the image ('drawthings'); older images carry a free label. */
  engine?: string | null
  /** Display name stored with the image; shown as given for an engine Studio no longer knows. */
  engine_label?: string | null
  model_name?: string | null
  steps?: number | null
}

export interface ImagePage {
  images: StudioImage[]
  next_cursor: string | null
  total?: number
}

export interface Session {
  local: boolean
  authenticated: boolean
}

export interface NewJob {
  prompt: string
  negative_prompt?: string
  preset: Preset
  width: number
  height: number
  seed?: number
  parent_id?: string
}

/**
 * The engine's time for one preset at 1216×896. "gemessen": the mean of `count` real runs
 * in Studio (wall clock, process start to end). "Richtwert": no run yet at this size, so a
 * guide value (count 0).
 */
export interface EngineEstimate {
  seconds: number
  count: number
  source: 'gemessen' | 'Richtwert'
}

