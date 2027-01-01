// Types for the Studio server API (see SPEC.md, section "API").
// Optional fields are ones SPEC.md does not pin down; the UI tolerates their absence.

import type { ModelsStatus } from './models'
import type { ChatSource, NoteSuggestion, ResearchState } from './sources'
import type { ConnectionCall } from '../lib/connections'
import type { CondensedPart } from './flow'

export type LlmState = 'unloaded' | 'loading' | 'ready' | 'generating'
export type Workbench = 'frei' | 'text' | 'bild'
/** The one way to render. The id is internal: it is never shown. */
export type Preset = 'entwurf'
/** What old data on disk may still carry: images and jobs from before there was only one way to render. */
export type StoredPreset = Preset | 'final'
/**
 * What a job does with input pictures (LABOR.md 16.12.2026): text = prompt only;
 * bearbeiten = an instruction on a picture; retusche = the same inside a painted mask;
 * hochskalieren = ESRGAN without sampling; vorlage = own photo as starting picture.
 * verfeinern occurs only in old data (shown as a plain image).
 */
export type JobArt = 'text' | 'verfeinern' | 'bearbeiten' | 'retusche' | 'hochskalieren' | 'vorlage' | 'werkzeug'
export type JobState = 'wartet' | 'laedt_modell' | 'druckt' | 'fertig' | 'fehler' | 'abgebrochen'

export interface Job {
  id: string
  sheet: string
  prompt: string
  negative_prompt?: string
  preset: StoredPreset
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
  /** "Render later": runs only when nothing else waits, on power ("nacht": also at night). */
  spaeter?: LaterMode | null
  /** Why the job does not start right now (battery, disk, memory, render later, cool-down). */
  hold?: string | null
  hold_kind?: HoldKind | null
  art?: JobArt
  /** img2img strength (bearbeiten 1.0, hochskalieren 0). */
  strength?: number | null
  source_image_id?: string | null
  /** The input picture, shown dimmed in the running tile (the engine has no live preview). */
  source_thumb_url?: string | null
  source_sheet?: string | null
  upscale?: number | null
  mask_id?: string | null
  /** Variants ×4: the group and this job's place in it. */
  group?: string | null
  group_index?: number | null
  group_size?: number | null
  /** Where the job came from: Qwen's tool in a chat, or a storyboard shot. */
  chat_id?: string | null
  storyboard_id?: string | null
  shot_id?: string | null
  /** Project (its image style was added to the prompt) and night shift it belongs to. */
  projekt_id?: string | null
  projekt_stil?: string | null
  nachtschicht_id?: string | null
  /** "Try again": the failed or cancelled job this one replaces. */
  retry_of?: string | null
  vorlage?: { id: string; rolle: 'ausgang' | 'referenz'; staerke?: number | null } | null
  figuren?: string[] | null
  anweisung?: string | null
  /** The prompt as typed, with "@Name" (only when figures were resolved into `prompt`). */
  prompt_raw?: string | null
  /** Edit/retouch: the original's scene prompt (`prompt` is the wrapped instruction). */
  prompt_scene?: string | null
  /** Photo or figure reference pictures sent with the job. */
  references?: { art: 'foto' | 'figur'; vorlage_id?: string | null; name?: string | null }[] | null
  /** Place in the queue (smaller = earlier); dragging and "Next" change it. */
  order?: number | null
  /** Running: seconds per step over the last 5 steps. */
  seconds_per_step?: number | null
  /** Running: the steps got clearly slower than at the start (the fanless Air throttles). */
  chip_warm?: boolean | null
}

export type LaterMode = 'netzteil' | 'nacht'
export type HoldKind = 'akku' | 'platz' | 'speicher' | 'spaeter' | 'abkuehlen' | 'engine' | 'nutzer' | 'update' | 'ablauf'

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
  /** Time per image at 1216×896 (see EngineEstimate). */
  estimates?: Partial<Record<Preset, EngineEstimate>> | null
}

/** Why Qwen was last unloaded in this server run: idle timer, the owner, or an image job. */
export type LlmUnloadReason = 'leerlauf' | 'manuell' | 'bild' | 'absturz' | 'wechsel'

export interface LlmStatus {
  /** The chosen chat model. */
  model: string
  /** Another model that is in the memory for one answer. */
  guest?: string | null
  state: LlmState
  /** Minutes without use before Qwen unloads itself (STUDIO_LLM_IDLE_MINUTES); 0 = never. */
  idle_unload_minutes?: number
  /** ISO-8601 UTC time of the planned auto-unload; null when none is pending. */
  unload_at?: string | null
  last_unload_reason?: LlmUnloadReason | null
  /** Qwen3.6 can look at images in a chat (vision encoder present, mlx-vlm installed). */
  vision?: boolean
  /** False: this model answers and nothing more; it can order no pictures, suggest no notes and use no programs in the chat. */
  tools?: boolean
  /** While loaded: "text" (mlx-lm, with prompt cache) or "vision" (mlx-vlm, after an image). */
  mode?: 'text' | 'vision' | null
  /** Chat backend: "mlx" (Apple silicon) or "llamacpp" (llama-server, GGUF). */
  backend?: string | null
  /** Linux: why the last load used no graphics card although the engine build is made for one. */
  cpu_reason?: 'cuda_runtime_missing' | 'driver_missing' | 'no_device' | null
}

/** Power, memory, disk and the queue rules (pmset, vm_stat, disk usage; cached server-side). */
export interface BetriebStatus {
  power: { source: 'netzteil' | 'akku' | null; percent: number | null; charging: boolean | null; has_battery: boolean }
  /** Why no job starts at all right now (battery below 20 %, engine check running, disk nearly full), else null. */
  paused: string | null
  pause_kind: 'akku' | 'engine' | 'platz' | null
  memory: { available: number | null; total: number | null; pressure: 'normal' | 'erhoeht' | 'kritisch' | null; swap_used: number | null }
  disk: { free: number | null; total: number | null; min_free: number }
  /** caffeinate: available on this Mac, and what keeps the Mac awake right now ("bild", "chat"). */
  awake: { available: boolean; active: string[]; method?: 'caffeinate' | 'windows' | 'systemd-inhibit' | null }
  night: boolean
  worker: { state: 'idle' | 'sleeping' | 'working' | 'stopped'; restarts: number; last_restart: string | null }
  /** Damaged chats of the last two weeks; a copy lies in data/broken/chats/ (legacy: daten/defekt/chats/). */
  broken_chats: { file: string; copy: string | null; since: string }[]
  /** Other damaged files (missing on older servers). */
  broken_files?: { file: string; copy: string; since: string }[]
}

export interface HelperStatus {
  /** "Qwen3.5 4B": the small helper model for chat titles and the prompt helper (own process, ~3.4 GB). */
  model: string
  state: 'fehlt' | 'unloaded' | 'loading' | 'busy' | 'ready'
  /**
   * Who writes the image prompt right now: the helper ("klein darf parallel", also during a
   * render; parallel = next to a render or answer) or Qwen3.6 (already loaded, or no room).
   */
  prompt?: { model: 'helfer' | 'qwen'; parallel: boolean }
}

/** Dictation with local Whisper (own process, ~1.6 GB while loaded). */
export interface DiktatStatus {
  model: string
  state: 'fehlt' | 'unloaded' | 'loading' | 'busy' | 'ready'
  /** The Whisper folder exists in models/ (legacy: modelle/). */
  available: boolean
}

/** POST /api/diktat */
export interface DiktatResult {
  text: string
  /** Nothing was understood (silence or only a Whisper hallucination). */
  leer: boolean
  sekunden: number
  dauer?: number | null
}

/** An image in a chat (cleaned JPEG copy, at most 1024 px): GET /api/chatbilder/{id}. */
export interface ChatImage {
  id: string
  name: string
  width: number
  height: number
}

/** Idle-time work: German image descriptions (gallery search) and the index of your folders. */
export interface IdleWork {
  /** The model exists (helper with its image encoder, or the embedding model). */
  available: boolean
  /** Not paused in the settings. */
  enabled: boolean
  /** fehlt: no model · aus: paused · wartet: Studio is busy (reason) · arbeitet: working · fertig: done · leer: no folders · prueft: scanning */
  state: 'fehlt' | 'aus' | 'wartet' | 'arbeitet' | 'fertig' | 'leer' | 'prueft'
  reason: string | null
  /** Sheet (descriptions) or relative file path (index) being worked on. */
  current: string | null
  model: string | null
}

export interface DescribeStatus extends IdleWork {
  described: number
  total: number
}

export interface KnowledgeStatus extends IdleWork {
  folders: number
  files: number
  chunks: number
  errors: number
  /** Files still to index (null before the first scan). */
  pending: number | null
  /** Reading right away because of a click (a new folder, "Read now"), not only when idle. */
  asked?: boolean
}

/** A passage found in your folders for a chat question ([W1] …). */
export interface KnowledgePassage {
  n: number
  name: string
  /** Path inside the shared folder, starting with its name ("Documents/Contracts/lease.pdf"; Finder names, so "Dokumente/…" on a German Mac). */
  rel: string
  pfad: string
  /** Shared folder and path inside it, as in `SourceFile`; missing in answers from before 4.0.2. */
  folder?: string | null
  path?: string | null
  seite?: number | null
  zeile?: number | null
  text: string
  score: number
  /** From an earlier chat instead of a file: that chat, the message, and its date. */
  chat_id?: string
  message_id?: string | null
  date?: string | null
}

export interface KnowledgeFolder {
  id: string
  pfad: string
  /** As the Finder shows it ("Dokumente", not "Documents"). */
  name: string
  /** "~/Dokumente/Verträge" */
  anzeige?: string
  hinzugefuegt: string
  dateien: number
  abschnitte: number
  fehler: number
  /** Files already read, also those without readable text. */
  gelesen?: number
  /** Files still to read (null: Studio has not looked into the folder yet). */
  offen?: number | null
  /** The folder is not there right now (its drive is not connected, or it was moved). */
  fehlt: boolean
  /** With `fehlt`: why, as a sentence. */
  warum?: string | null
  /** Files over a limit, not searched. */
  uebersprungen?: number
  /** Files in formats that are not read. */
  andere?: number
  /** Of these: Word, Excel, PowerPoint, … in a format Studio cannot read; saved in a newer one it could. */
  other_office?: number
  /** The folder or a part of it cannot be read (permission withdrawn). */
  gesperrt?: boolean
  /** With `gesperrt`: hidden now, or replaced by a link. */
  ersetzt?: boolean
}

/** GET /api/wissen */
export interface KnowledgeOverview {
  ordner: KnowledgeFolder[]
  fehler: { name: string; rel: string; grund: string }[]
  /** Scanned PDFs that can be read once this model is downloaded. */
  scans?: { count: number; model: { id: string; size_bytes: number } } | null
  schnellwahl: { name: string; pfad: string }[]
  status: KnowledgeStatus
}

/** GET /api/wissen/durchsuchen */
export interface FolderListing {
  pfad: string
  name: string
  /** "~" or "~/Dokumente/…" */
  anzeige: string
  eltern: string | null
  ordner: { name: string; pfad: string }[]
  mehr: number
  /** This folder itself may be shared. */
  waehlbar: boolean
  /** Why it may not, as a sentence. */
  grund?: string | null
  /** Connected drives besides the one of the system. `netz`: on another computer, not to be shared. */
  laufwerke?: { name: string; pfad: string; netz: boolean }[]
}

/** What the page can ask the app for (enterprise.ACTIONS). */
export type ProtectionAction = 'standard' | 'offline' | 'enterprise' | 'lock' | 'backup' | 'restore'

export interface Status {
  enterprise?: boolean
  /** What could not be read from the disk, one sentence each, and the folder with the copies; null once the person has read it. */
  damaged?: { texts: string[]; folder: string } | null
  protection?: {
    mode: 'standard' | 'offline' | 'enterprise'
    switchable: boolean
    /** Windows and Linux: the page asks the server for another mode. On a Mac it asks the app. */
    by_page?: boolean
    pinned: boolean
    profile: string
    downloads: string[]
    sample: number | null
    violations: number
    /** Time of the last one (seconds), also from before the last restart. */
    last_violation?: number | null
    /** Minutes until the app locks itself; null if this package does not lock itself. */
    idle: number | null
    backup: boolean
    retention: number
    /** Tools the policy allows (enterprise.AUTOMATION and MEDIA). */
    tools: string[]
  }
  /** Idle-time work (descriptions, folder index). Optional only to survive an older server. */
  leerlauf?: { beschreiben: DescribeStatus; wissen: KnowledgeStatus }
  /** Small helper model (titles, prompt helper). Optional only to survive an older server. */
  helper?: HelperStatus
  /** Dictation (Whisper). Optional only to survive an older server. */
  diktat?: DiktatStatus
  /** Installed voices that read aloud (Models page). Optional only to survive an older server. */
  voices?: { id: string; name: string }[]
  /** Power, memory, disk, worker. Optional only to survive an older server. */
  betrieb?: BetriebStatus
  /** Local-only checks. Optional only to survive an older server. */
  security?: SecurityStatus
  llm: LlmStatus
  /** The local image engine (headless binary). Optional only to survive an older server. */
  engine?: EngineStatus
  /** paused: stopped by hand ("Pause"); battery, disk and engine check live in betrieb. */
  queue: { waiting: number; later?: number; running: Job | null; paused?: boolean }
  workbench: Workbench
  /** What holds it as `bild` makes a clip, not a picture. Absent on older servers. */
  workbench_clip?: boolean
  /**
   * Optional: learned durations in seconds for 1216×896 (timing.json): "entwurf" (image
   * from text), "entwurf-bild" (edit/retouch/photo) and "hochskalieren-x2"/"-x4".
   */
  estimates?: Partial<Record<Preset | EstimateKind, number>>
  /** Optional: total number of images in the gallery. */
  images_total?: number
  /** Images in the trash that its deadline deletes next (announced a day ahead), else null. */
  /** The automatic backup is more than two rhythms late. */
  backup_overdue?: boolean
  trash_due?: { count: number; videos?: number; at: string; days: number } | null
  /** Model manager: active chat model, downloads, first-run setup. Optional for older servers. */
  models?: ModelsStatus
  /** What this computer can do, and why not (2.0). Absent on older servers: then it is a Mac. */
  features?: Features
  /** Running studio-server version, e.g. "2.1.0" (2.1). */
  version?: string
  /** Local OpenAI-compatible API (2.1): on or off, running /v1 completions. */
  local_api?: { enabled: boolean; active: number }
  /** Programs connected over MCP: how many, and the names of those that run. */
  connections?: { enabled: boolean; servers: number; running: string[] }
  /** State of an update being applied (2.1). Cheap, never touches the network. */
  update?: {
    apply: UpdateApplyState
    locked?: boolean
    /** nobody looked for a new version for two months */
    remind?: boolean
    /** the last start found an update that was not complete and went back, or could not do that either; until the person has seen it */
    news?: { how: 'back' | 'unfinished'; version: string; previous: string } | null
  }
}

/**
 * Why a feature is not usable: platform = not in this version on this OS/processor;
 * engine_missing / model_missing = install it on the Models page; license = needs acceptance;
 * not_ready = installed but its check failed; hardware = this computer is too small;
 * not_approved = the Enterprise policy lists no model for it.
 */
export type FeatureReason = 'platform' | 'engine_missing' | 'model_missing' | 'license' | 'not_ready' | 'hardware' | 'not_approved'

export interface FeatureState {
  /** Possible on this OS and processor in this version at all. */
  supported: boolean
  /** Usable right now. */
  available: boolean
  reason: FeatureReason | null
  /** The server's own text for it (request language), or null. */
  detail: string | null
}

/** `features` of /api/status (server: Studio.features_view). */
export interface Features {
  platform: { os: 'macos' | 'linux' | 'windows' | 'other' | string; arch: string; key: string; apple_silicon: boolean }
  chat: FeatureState & { backend: string | null }
  images: FeatureState & {
    /** Image engine id: "drawthings" (Mac) or "sdcpp" (stable-diffusion.cpp). */
    engine: string | null
    /** Catalog id of the image model sd.cpp renders with; null for Draw Things. */
    model: string | null
    img2img: boolean
    edit: boolean
    inpaint: boolean
    references: boolean
    /** What another installed model does because the chosen one cannot, and its time at 1216 × 896 ("referenz": a picture with a photo to go by). */
    changes?: Partial<Record<'bearbeiten' | 'retusche' | 'referenz', { id: string; name: string; seconds: number }>>
  }
  upscale: FeatureState & { factors: { '2': boolean; '4': boolean } }
  knowledge: FeatureState & { backend: string | null }
  dictation: FeatureState
  helper: FeatureState
  describe: FeatureState
}

export interface ChatSummary {
  id: string
  title: string
  updated_at: string
  preview?: string
  /** Pinned chats sit in "Pinned" at the top of the sidebar. */
  pinned?: boolean
  /** Project the chat belongs to (its context goes to Qwen). */
  projekt_id?: string | null
  /** Only in the server's memory: gone when Studio ends, unless the person keeps it. */
  temporary?: boolean
  /** Put away: listed under "Archived" at the end of the chat list, still found by the search. */
  archived?: boolean
  /** An answer ended while nobody looked at this chat. */
  unseen?: boolean
}
/** A deleted chat; `key` names it in the trash. */
export interface DeletedChat extends ChatSummary {
  key: string
  deleted_at: string | null
  message_count: number
  /** false: the file is damaged, it can only be deleted for good. */
  readable: boolean
}
/** A saved instruction the chat model fetches by itself when a question calls for it. */
export interface Skill {
  id: string
  name: string
  /** One sentence: when it applies. The model decides by it. */
  when: string
  text: string
  enabled: boolean
  /** It came from a file: connected programs ask before each call while the model sees it. Stays when it is edited. */
  imported?: true
}

/** A file attached to an own message. Plain text of any kind (tables, code) is `txt`. */
export interface ChatDocument {
  id: string
  name: string
  /** Tables and presentations of LibreOffice have the kind of their sisters in Office. */
  kind: 'pdf' | 'docx' | 'xlsx' | 'pptx' | 'odt' | 'rtf' | 'doc' | 'txt' | 'md'
  /** The uploaded file is still there and can be shown as it is. Older documents have only their text. */
  original?: boolean
  /** A Word file too large to show: only its text was kept. */
  text_only?: boolean
  size: number
  /** PDF: pages Qwen gets (from page 1); null for text files. */
  page_count: number | null
  /** PDF: pages in the file. */
  pages_total: number | null
  chars: number
  chars_total: number
  /** Too long for one message: only the first pages (or the start of the text) go to Qwen. */
  truncated: boolean
  /** Too long for one question: every question gets the parts of the whole document that fit it. */
  by_question?: boolean
  /** Of such a document: the pages that went along completely with this question. */
  read?: number[]
  /** Of such a document: nothing after this page is searched (0: the text goes on, but Studio reads no more of it). */
  searched?: number
  /** Rough token estimate of the text Qwen gets. */
  tokens: number
  preview?: string
  created_at?: string
}

/** What a later question got of a long document of its chat. */
export type DocumentPart = Pick<ChatDocument, 'id' | 'name' | 'kind' | 'original' | 'pages_total' | 'read'>

/** A PDF without text the text recognition can read. `model`: what has to be downloaded for that first. */
export interface ScanOffer {
  pages: number
  model: { id: string; size_bytes: number } | null
}

export interface ChatDocumentFull extends ChatDocument {
  pages: { n: number; text: string }[]
}

type SheetLine = { w: number; style: 'solid' | 'dashed' | 'dotted' | 'double'; color: string }

/** Look of a cell; what is missing is Excel's default. */
export interface SheetStyle {
  bold?: boolean
  italic?: boolean
  underline?: boolean
  strike?: boolean
  color?: string
  fill?: string
  /** In points. */
  size?: number
  align?: 'left' | 'center' | 'right'
  valign?: 'top' | 'middle' | 'bottom'
  wrap?: boolean
  indent?: number
  border?: { t?: SheetLine; r?: SheetLine; b?: SheetLine; l?: SheetLine }
}

export interface SheetCell {
  /** Visible column, from 0. */
  c: number
  text: string
  /** Index into `styles`. */
  s: number | null
  /** Columns and rows a merged cell covers. */
  cs?: number
  rs?: number
}

export interface Sheet {
  name: string
  /** Widths in pixels. */
  columns: number[]
  /** `n` is the row number in Excel; empty rows are left out. */
  rows: { n: number; height: number | null; cells: SheetCell[] }[]
  truncated: boolean
  gridlines: boolean
  hidden_rows?: [number, number][]
  hidden_columns?: number[]
}

/** An Excel file for the document panel. */
export interface Sheets {
  sheets: Sheet[]
  styles: SheetStyle[]
  truncated: boolean
  /** What the file has and the panel does not show. */
  omitted: ('charts' | 'images' | 'conditional')[]
}

/** One place in a chat where the search terms occur. Marks are [start, end) in `snippet`. */
export interface SearchHit {
  message_id: string | null
  role: 'user' | 'assistant' | null
  snippet: string
  marks: [number, number][]
  /** The hit is in an attached document (page for PDFs). */
  document?: { id: string; name: string; page: number | null }
}

export interface SearchResult {
  id: string
  title: string
  updated_at: string
  pinned: boolean
  archived?: boolean
  title_marks: [number, number][]
  hits: SearchHit[]
  hit_count: number
}

export interface SearchResponse {
  query: string
  /** The search words as the server folded them (lower case, no accents). */
  terms: string[]
  results: SearchResult[]
  total: number
  truncated: boolean
}

export interface MessageStats {
  /** "stop" | "length" (cut at the length limit: "Answer cut short" with "Continue") | "stopped" */
  finish_reason?: string
  tokens?: number
  tokens_per_second?: number
  seconds?: number
  /** How long Qwen thought before answering (only with Denken on). */
  thinking_seconds?: number
  /** "Short": Studio ended the thinking at its limit. */
  thinking_cut?: boolean
  /** "Short" was chosen, but this model can only think without a limit. */
  thinking_unlimited?: boolean
  /** Tokens in Qwen's context after this answer (prompt cache + generated). */
  context_tokens?: number
  /** Seconds from sending to the first token of this answer. */
  first_token_seconds?: number
  prompt_tokens?: number
  profile?: SamplerProfile
  /** How often "Continue" continued this answer. */
  continued?: number
  /** Name of the model that wrote this answer (chats from before 3.0: missing). */
  model?: string
}

/** How long the model may think before it answers. */
export type ThinkingLevel = 'off' | 'short' | 'full'

/** Answer style: "Precise · Normal · Creative" (sampler settings on the server). */
export type SamplerProfile = 'praezise' | 'normal' | 'kreativ'

export interface Persona {
  id: string
  name: string
  prompt: string
  /** Denken on by default for chats with this persona. */
  thinking: boolean
  /** Answer style of this persona; null = whatever the composer has. */
  profile: SamplerProfile | null
  created_at?: string
  updated_at?: string
}

/** "Remember this": a note about the owner that goes with every chat (only after confirmation). */
export interface Note {
  id: string
  text: string
  /** Only for the chats of this project; missing or null: for every chat. */
  projekt_id?: string | null
  created_at?: string
  updated_at?: string
  /** The notes whose place it took last; `restoreNote` brings them back. */
  before?: { text: string; projekt_id?: string | null }[]
}

/** The base instruction (system prompt) in data/system-prompt.md (legacy: daten/grundanweisung.md). */
export interface SystemPrompt {
  text: string
  default_text: string
  is_default: boolean
  file: string
  max_length: number
  placeholders: string[]
}

export interface ChatMessage {
  answer_versions?: string[]
  /** Own message that was changed: how many versions of it there are, each with what followed it, and which is shown (from 0). */
  course?: { at: number; count: number }
  id?: string
  role: 'user' | 'assistant'
  content: string
  thinking?: string | null
  stats?: MessageStats | null
  created_at?: string
  error?: string | null
  stopped?: boolean
  /** The answer broke off (server ended or crashed mid-answer); the saved part stays. */
  interrupted?: boolean
  /** Own message, the last one: why no answer came to it. */
  answer_error?: string
  /** Own message: when it was last edited ("bearbeitet"). Answer: when the person changed it as a document. */
  edited_at?: string | null
  /** Own message: Denken and answer style it was sent with. */
  thinking_requested?: boolean
  thinking_level?: ThinkingLevel
  profile?: SamplerProfile | null
  /** Own message: attached documents (text only, shown as cards above the bubble). */
  documents?: ChatDocument[]
  /** Own message: more of long documents from earlier in the chat, for this question. */
  document_parts?: DocumentPart[]
  /** Own message: attached images Qwen looked at (thumbnails above the bubble). */
  images?: ChatImage[]
  /** Own message sent with "Knowledge": passages from your folders (empty = nothing found, see the hint). */
  wissen?: KnowledgePassage[]
  /** Why there are no passages (no folders, not indexed yet, no memory …). */
  wissen_hinweis?: string | null
  /** `wissen` also (or only) has passages from earlier chats. */
  wissen_chats?: boolean
  /** Own message: skill chosen by hand for it. */
  skill?: { id: string; name: string } | null
  /** Answer: skills the model fetched for it. */
  skills?: { id: string; name: string }[]
  /** Answer: what it asked connected programs, with the results. */
  calls?: ConnectionCall[]
  /** Folders that question searched (missing with `wissen`: all of them). */
  knowledge_folders?: string[]
  /** Own message: earlier chats that went along as sources (api/sources.ts). */
  chat_sources?: ChatSource[]
  /** Own message: what the research in the folders found before the answer. */
  research?: ResearchState | null
  /** Answer: a note the model suggests; nothing is saved without a click. */
  note_suggestions?: NoteSuggestion[]
  /** Answer: images Qwen ordered with the tool "bild_erzeugen" (job cards in the chat). */
  auftraege?: ChatAuftrag[]
  /** Qwen asked for more images than Studio orders per answer; this many were dropped. */
  auftraege_zu_viele?: number
  /** Answer: when the person bookmarked it. */
  bookmarked_at?: string | null
}

/** An image Qwen ordered in the chat. Live state comes from the job; this is what the chat stored. */
export interface ChatAuftrag {
  job_id: string | null
  sheet: string | null
  prompt: string
  format: string | null
  width?: number
  height?: number
  seed?: number
  /** 'vorschlag': only proposed (documents or Knowledge in the context), ordered by a click; 'verworfen': dropped. */
  state: JobState | 'vorschlag' | 'verworfen' | null
  image_id?: string | null
  error?: string | null
  /** Why it is only proposed: no image model was there. */
  grund?: 'modell'
}

export type StoryboardState = 'plant' | 'bereit' | 'fehler'

export interface StoryboardShot {
  id: string
  nummer: number
  titel: string
  beschreibung: string
  prompt: string
  job_id: string | null
  image_id: string | null
  sheet: string | null
  /** Job state, or 'weg' when the finished image is in the trash. */
  state: JobState | 'weg' | null
  error: string | null
  seed?: number
  image: StudioImage | null
  /** The description was changed after this picture was made. */
  veraltet?: boolean
}

export interface Storyboard {
  id: string
  titel: string
  geschichte: string
  anzahl: number
  format: string
  stil: string
  seed_modus: 'gleich' | 'zufall'
  seed: number
  state: StoryboardState
  error: string | null
  shots: StoryboardShot[]
  planning: boolean
  /** Gallery group of the contact sheet (`gruppe=`). */
  group: string
  width: number
  height: number
  created_at: string
  updated_at: string
}

export interface StoryboardSummary {
  id: string
  titel: string
  state: StoryboardState
  format: string
  shots: number
  fertig: number
  laufend: number
  cover: string | null
  planning: boolean
  updated_at: string
}

export interface ChatContextInfo {
  /** Tokens in Qwen's context after the last answer; null before the first answer. */
  tokens: number | null
  limit: number
  /** From here on Studio suggests "Summarize and continue in a new chat". */
  warn_at: number
  /** The count is an estimate (no measured context from the model yet). 2.1; absent on older servers. */
  estimated?: boolean
  /** Studio condenses the older part by itself before the chat is full (condense.py). */
  condenses?: boolean
}

/** The last answer of a chat: speed and time (chat meter, 2.1). */
export interface ChatMeterLast {
  tokens_per_second: number
  seconds: number
  first_token_seconds: number | null
  tokens: number
  thinking_seconds: number | null
  at: string | null
}

/** Per-chat meter (server: chat_meter.chat_meter). */
export interface ChatMeterInfo {
  last: ChatMeterLast | null
  /** Sum of the answer times of all answers in this chat. */
  total_seconds: number
  /** Answers with measurements. */
  answers: number
}

/** An "Edit" that broke off: the old messages are back, this is what the edit had. */
export interface InterruptedEdit {
  /** The own message that was edited. */
  message_id: string
  content: string
  /** Start of the new answer; may be empty. */
  answer: string
}

/** What counts in a chat with a persona: what the persona sets, and what was changed there since. */
export interface PersonaStyle {
  thinking_level: ThinkingLevel
  /** null: the persona says nothing about it. */
  profile: SamplerProfile | null
}

export interface Chat extends ChatSummary {
  messages: ChatMessage[]
  /** Parts the model reads as a short version (api/flow.ts). */
  condensed?: CondensedPart[]
  /** The server is still writing an answer in this chat (it keeps going if the client disconnects). */
  generating?: boolean
  /** Qwen is summarizing this chat for a continuation. */
  summarizing?: boolean
  persona_id?: string | null
  persona_style?: PersonaStyle | null
  context?: ChatContextInfo
  /** Speed and time of the answers (2.1); absent on older servers. */
  meter?: ChatMeterInfo
  /** Set on a chat that continues another one ("Summarize and continue in a new chat"). */
  summary?: string | null
  summary_of?: { id: string; title: string } | null
  /** Set on the old chat once it was continued elsewhere. */
  continued_in?: { id: string; title: string } | null
  interrupted_edit?: InterruptedEdit | null
  title_source?: 'ki' | null
  /** Manner of answering: 'short', 'explain', 'learn' or the id of an own one; without it "Standard". */
  manner?: string | null
  /** A full disk did not take the last answer yet. */
  unsaved?: boolean
  /** Taken over from another app (ChatImport.tsx). */
  imported?: { from: 'chatgpt' | 'claude' | 'studio' | 'file'; at: string } | null
}

export interface StudioImage {
  id: string
  /** File name in media/images (legacy: medien/bilder) as the server stores it. */
  file?: string
  filename?: string
  url?: string
  /** Small WebP preview under /media/vorschau/. */
  thumb_url?: string
  prompt: string
  negative_prompt?: string
  preset: StoredPreset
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
  art?: JobArt
  strength?: number | null
  /** img2img: steps the engine really sampled (a part of `steps`). */
  steps_sampled?: number | null
  source_image_id?: string | null
  /** Favourite and 0–5 stars (stored in the image's .json). */
  favorit?: boolean
  sterne?: number
  /** Edited or upscaled from this image. */
  source?: { id: string; sheet?: string | null; thumb_url?: string } | null
  group?: string | null
  group_index?: number | null
  group_size?: number | null
  /** Ordered by Qwen in this chat, or a shot of this storyboard. */
  chat_id?: string | null
  storyboard_id?: string | null
  /** Project and night shift this image belongs to. */
  projekt_id?: string | null
  nachtschicht_id?: string | null
  upscale?: number | null
  figuren?: string[] | null
  /** The model could not go by a photo: it was left out. */
  references_ignored?: boolean
  vorlage?: { id?: string; rolle: 'ausgang' | 'referenz'; staerke?: number | null } | null
  /** "Change …": the instruction as typed (the prompt adds the scene or "keep the rest"). */
  anweisung?: string | null
  /** The prompt as typed, with "@Name" (the server resolves the figures again). */
  prompt_raw?: string | null
  /** Edit/retouch: the original's scene prompt. */
  prompt_scene?: string | null
  /** German description and tags written in idle time (gallery search finds them). */
  beschreibung?: string | null
  tags?: string[] | null
  beschreibung_modell?: string | null
}

export type EstimateKind = 'entwurf-bild' | 'hochskalieren-x2' | 'hochskalieren-x4'

/** Image counts per gallery view (server-side, over the whole gallery). */
export interface GalleryCounts {
  alle: number
  favoriten: number
  /** Images with a star or more. */
  sterne?: number
  papierkorb: number
}

export interface ImagePage {
  images: StudioImage[]
  next_cursor: string | null
  /** Matches for the current filter or search. */
  total?: number
  /** All images in the gallery. */
  total_all?: number
  counts?: GalleryCounts
}

/** An image in media/trash (legacy: medien/papierkorb, restorable). `id` is the trash entry, `image_id` the old gallery id. */
export interface TrashItem extends StudioImage {
  image_id: string
  trashed_at?: string | null
  bytes?: number
}

/** An own photo (or a painted mask), cleaned server-side: PNG without EXIF or GPS. */
export interface Vorlage {
  id: string
  zweck: 'foto' | 'maske'
  name: string
  width: number
  height: number
  bytes: number
  url: string
  /** Mask only: share of the picture that is painted (0–1). */
  anteil?: number | null
}

/** A recurring character: "@Mia" in a prompt becomes "Mia (description)" plus the reference photo. */
export interface Figur {
  id: string
  name: string
  beschreibung: string
  vorlage_id: string | null
  bild_url: string | null
  /** Fixed seed: every image with this figure uses it unless you set your own seed. */
  seed: number
  fester_seed: boolean
}

/** One network finding: a connection to a non-loopback peer, or a socket open beyond loopback. */
export interface NetFinding {
  kind: 'verbindung' | 'offen'
  command: string
  protocol: string
  address: string
}

/** The result of the last render or chat answer: lsof samples taken while it ran. */
export interface NetCheck {
  at: string
  samples: number
  seconds: number
  clean: boolean
  findings: NetFinding[]
}

export interface SecurityStatus {
  bind: 'loopback'
  network: {
    state: 'sauber' | 'verkehr' | 'ungeprueft' | 'nicht_verfuegbar'
    /** A render or chat answer is being sampled right now. */
    active: boolean
    render: NetCheck | null
    chat: NetCheck | null
  }
  integrity: {
    engine: { state: 'ok' | 'abweichend' | 'fehlt' | 'ungeprueft'; sha256: string | null; expected: string | null }
    models: {
      state: 'ok' | 'prueft' | 'abweichend' | 'leer'
      files: number
      pending: number
      problems: { file: string; problem: string }[]
      /** 0–1 while checksums are being computed. */
      progress: number | null
      last_full_check: string | null
    }
  }
}

export interface NewJob {
  native?: {name:string; license:string; sha256:string; consent:true}
  tuning?: { steps?: number; guidance?: number; detail: number; denoise: number }
  prompt: string
  /** Has no effect at CFG 1 (LABOR.md a); the server ignores it. Kept for older callers. */
  negative_prompt?: string
  preset?: Preset
  width: number
  height: number
  seed?: number
  parent_id?: string
  spaeter?: LaterMode
  vorlage?: { id: string; rolle: 'ausgang' | 'referenz'; staerke?: number }
  /** Active project: the job and its image belong to it, its style goes to the prompt. */
  projekt_id?: string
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


export interface RenderMetric {
  count: number
  last: { at: string; sheet: string | null; seconds: number; steps: number; seconds_per_step: number | null } | null
  median_seconds: number | null
  median_seconds_per_step: number | null
}

/** GET /api/diagnose: versions, measurements and recent errors. Never prompts or chat text. */
export interface Diagnose {
  versions: { name: string; version: string }[]
  engine: {
    version: string
    binary: string | null
    link: string | null
    installed: { version: string; released: boolean }[]
    released: boolean
  }
  metrics: {
    chat: {
      count: number
      last: { at: string; first_token_seconds: number; tokens_per_second: number | null; loaded: boolean } | null
      /** Answers that found Qwen already loaded. */
      median_first_token_seconds: number | null
      /** Answers that had to load Qwen first. */
      median_first_token_seconds_with_load: number | null
      median_tokens_per_second: number | null
    }
    render: Partial<Record<Preset, RenderMetric>>
  }
  errors: { at: string; level: 'fehler' | 'warnung'; source: string; message: string }[]
  job_errors: { at: string | null; sheet: string | null; preset: StoredPreset | null; message: string }[]
  tasks: Record<string, { restarts: number; last_restart: string | null; last_error: string | null }>
  betrieb: BetriebStatus
  usage: Record<'bilder' | 'videos' | 'anhaenge' | 'vorschau' | 'papierkorb' | 'chats' | 'modelle' | 'engine' | 'logs' | 'knowledge' | 'render_cache' | 'kept' | 'rest', number>
  log_file: string | null
}

/** GET /api/speicher: measured memory in bytes (null = not measurable). */
export interface MemoryView {
  total: number | null
  available: number | null
  used: number | null
  pressure: string | null
  swap_used: number | null
  /** Studio's own process; Qwen3.6 runs inside it. */
  studio: { bytes: number | null; qwen: string }
  /** draw-things-cli while it renders. */
  engine: { bytes: number | null } | null
  /** The small helper model's process while loaded. */
  helper: { bytes: number | null } | null
  /** Whisper's process while loaded (a few minutes after dictating). Optional for older servers. */
  diktat?: { bytes: number | null } | null
  /** Idle-time models (image descriptions, embeddings) while loaded. */
  leerlauf?: { bytes: number | null; models: string[] } | null
  /** Other apps and the system. */
  others: number | null
}

/** GET/PATCH /api/einstellungen. null = the default. */
export interface Settings {
  leerlauf_minuten: number | null
  standardformat: string
  papierkorb_tage: number | null
  nacht_ab: number | null
  abkuehlen_minuten: number | null
  /** Idle-time work; false = paused. */
  bilder_beschreiben: boolean
  wissen_indizieren: boolean
  /** Qwen may order images in the chat (tool "bild_erzeugen"). */
  bilder_im_chat: boolean
  /** The chat model may suggest notes (tool "suggest_note"). */
  suggest_notes?: boolean
  /** Condense the older part of a chat before it is full. */
  auto_condense?: boolean
  /** Beside a chat (chat_hints.py): next questions, "where we stood", "What am I missing?" after longer answers. */
  chat_follow_ups?: boolean
  chat_recap?: boolean
  chat_check?: boolean
  /** "Your Studio in numbers" may be counted and shown (usage.py). */
  usage_overview?: boolean
  /** Manner of answering of a new chat; null = "Standard". */
  answer_manner?: string | null
  /** Studio-wide UI language (also read by the Mac app). Absent on servers that do not know it yet. */
  language?: 'en' | 'de'
  /** Nobody confirmed the language yet: Studio took the one of the computer. */
  language_auto?: boolean
  auswahl: {
    leerlauf_minuten: number[]
    papierkorb_tage: number[]
    nacht_ab: number[]
    abkuehlen_minuten: number[]
    standardformat: string[]
  }
  wirksam: { leerlauf_minuten: number; nacht_ab: number; abkuehlen_minuten: number }
  /** What applies without an own value. */
  standard: { nacht_ab: number; abkuehlen_minuten: number }
  leerlauf_standard: number
  waerme: {
    faktor: number
    laeufe: number
    quelle: 'gemessen' | 'Richtwert'
    dauer_s_pro_schritt: number | null
    start_s_pro_schritt: number | null
  }
}

export type SettingsPatch = Partial<
  Pick<Settings, 'leerlauf_minuten' | 'standardformat' | 'papierkorb_tage' | 'nacht_ab' | 'abkuehlen_minuten' | 'bilder_beschreiben' | 'wissen_indizieren' | 'bilder_im_chat' | 'suggest_notes' | 'auto_condense' | 'language' | 'language_auto' | 'chat_follow_ups' | 'chat_recap' | 'chat_check' | 'answer_manner' | 'usage_overview'>
>

/* ---------- Projects: chats, images and a style bundled; the context goes to Qwen ---------- */

export interface Projekt {
  id: string
  name: string
  /** What Qwen should know (German, up to 4000 characters). */
  kontext: string
  /** Image style in English, added to every image prompt of the project. */
  stil: string
  /** Shared folders a question in this project searches; missing or empty: as chosen in the chat. */
  folders?: string[]
  /** Knowledge is on in the chats of this project from the start. */
  knowledge?: boolean
  created_at: string
  updated_at: string
  chats: number
  bilder: number
}

export type ProjektInput = Pick<Projekt, 'name' | 'kontext' | 'stil' | 'folders' | 'knowledge'>

/* ---------- Night shift: many images overnight, Qwen rates, the best are picked ---------- */

/** 'finals' occurs only in runs from before the best images were picked instead of rendered again. */
export type NachtschichtPhase = 'geplant' | 'entwuerfe' | 'bewerten' | 'finals' | 'fertig' | 'abgebrochen'

export interface NachtschichtZahlen {
  entwuerfe: number
  fertig: number
  laufend: number
  fehler: number
  bewertet: number
  /** Images picked as the best (absent on an older server). */
  auswahl?: number
  /** Second renders of an old run and how many of them finished. */
  finals?: number
  finals_fertig?: number
}

export interface NachtschichtSummary {
  id: string
  titel: string
  phase: NachtschichtPhase
  start: 'nacht' | 'netzteil'
  zahlen: NachtschichtZahlen
  hinweis: string | null
  gesehen: boolean
  cover: string | null
  projekt_id: string | null
  created_at: string
  finished_at: string | null
}

export interface NachtschichtEntwurf {
  nummer: number
  prompt_index: number
  job_id: string
  sheet: string | null
  seed: number
  state: JobState | 'weg' | null
  image_id: string | null
  image: StudioImage | null
  error: string | null
  /** Qwen's rating 1–10 and its one-sentence reason (null: not rated yet or not readable). */
  punkte: number | null
  grund: string | null
  bewertung_fehler?: string | null
  /** Picked as one of the best. */
  auswahl?: boolean
}

/** Old runs only: a picked image that was rendered once more. */
export interface NachtschichtFinal {
  job_id: string | null
  sheet: string | null
  nummer: number
  source_image_id: string | null
  state: JobState | null
  image_id: string | null
  image: StudioImage | null
  error: string | null
  punkte: number | null
  grund: string | null
  prompt_index: number | null
}

export interface Nachtschicht {
  id: string
  titel: string
  phase: NachtschichtPhase
  start: 'nacht' | 'netzteil'
  format: string
  width: number
  height: number
  /** How many of the best to pick (0–3). */
  finals: number
  projekt_id: string | null
  prompts: { prompt: string; anzahl: number }[]
  hinweis: string | null
  bewertung: { modus: 'qwen' | 'keine' | 'fehler' }
  entwuerfe: NachtschichtEntwurf[]
  /** Old runs only; the file on disk calls it `final_auftraege`. */
  finals_auftraege?: NachtschichtFinal[]
  final_auftraege?: NachtschichtFinal[]
  zahlen: NachtschichtZahlen
  bewertet_laeuft: boolean
  min_punkte: number
  restdauer_sekunden: number
  gesehen: boolean
  created_at: string
  started_at: string | null
  rated_at: string | null
  finished_at: string | null
}

export interface NachtschichtInput {
  titel?: string
  prompts: { prompt: string; anzahl: number }[]
  format: string
  finals: number
  start: 'nacht' | 'netzteil'
  projekt_id?: string | null
}

export interface NachtschichtSchaetzung {
  sekunden: number
  entwurf_sekunden: number
  abkuehlen_sekunden: number
  bewerten: boolean
}

/* ---------- Update check (2.1): only on click, never automatic ---------- */

export type UpdateApplyState = 'idle' | 'running' | 'done' | 'failed'
export type UpdateReason = 'not_git' | 'no_git' | 'not_on_release' | 'dirty' | 'no_script' | 'unsupported'
export type UpdateErrorCode = 'offline' | 'timeout' | 'rate_limited' | 'http' | 'bad_response'
export type UpdateStep = 'fetch' | 'checkout' | 'python' | 'web'

export interface UpdateCheck {
  state: 'ok' | 'error'
  checked_at: string
  latest: string | null
  tag: string | null
  name: string | null
  published_at: string | null
  /** Release page of the latest version (always below releases_url). */
  url: string | null
  /** Release notes as plain text (Markdown source), at most 20,000 characters. */
  notes: string
  /** False whenever state is "error": a failed check never means "up to date". */
  newer: boolean
  error: { code: UpdateErrorCode; status: number | null; detail: string } | null
  /** The one file of the release that replaces this ready-made app. */
  file?: { name: string; url: string } | null
}

export interface UpdateApply {
  state: UpdateApplyState
  target: string | null
  previous: string | null
  step: UpdateStep | null
  started_at: string | null
  finished_at: string | null
  log_tail: string[]
  /** Localized by the server. */
  error: string | null
  exit_code: number | null
  restart_needed: boolean
  /** 2.1: files changed on disk; Studio starts no new work until the restart. */
  locked?: boolean
  /** After a failure: the version to install once more, and the one to go back to. */
  retry?: string | null
  back?: string | null
}

/** GET /api/update, POST /api/update/check, POST /api/update/apply. */
export interface UpdateView {
  current: string
  repo_url: string
  releases_url: string
  install: {
    kind: 'git' | 'archive'
    can_apply: boolean
    reason: UpdateReason | null
    head: string | null
    /** Started by the Mac app or the desktop app (they update from the release page themselves). */
    shell: 'mac-app' | 'desktop' | null
    restart: 'auto' | 'manual'
    /** How the ready-made app was installed; null: from source. */
    package?: 'mac' | 'exe' | 'msi' | 'appimage' | 'deb' | null
  }
  check: UpdateCheck | null
  apply: UpdateApply
}

/* ---------- Local OpenAI-compatible API (2.1): opt-in, token, loopback only ---------- */

export interface LocalApiView {
  enabled: boolean
  has_token: boolean
  /** "cfs_…abcd": enough to recognise the token, never the token itself. */
  token_hint: string | null
  base_url: string
  /** The address for programs that speak the Anthropic form, without "/v1". */
  anthropic_base_url: string
  /** The command that asks from a terminal on this computer, and the shell it is written for. */
  terminal: string
  shell: 'sh' | 'powershell'
  /** The active chat model the API answers with; null without one. */
  model: string | null
  context_length: number
  embeddings: boolean
  limits: {
    requests_per_minute: number
    max_body_bytes: number
    max_tokens: number
    max_messages: number
    max_waiting: number
  }
  stats: { requests: number; last_at: string | null; active: number }
}
