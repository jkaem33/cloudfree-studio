import type { Chat, ChatAuftrag, ChatDocument, ChatImage, DiktatResult, FolderListing, KnowledgeFolder, KnowledgeOverview, KnowledgePassage, ChatDocumentFull, ChatSummary, ChatMessage, DeletedChat, Skill, SearchResponse, Diagnose, Figur, GalleryCounts, ImagePage, Job, LaterMode, Nachtschicht, NachtschichtInput, NachtschichtSchaetzung, NachtschichtSummary, Projekt, ProjektInput, ProtectionAction, LlmStatus, MemoryView, NewJob, Note, Persona, PersonaStyle, SecurityStatus, Settings, SettingsPatch, Sheets, Status, Storyboard, StoryboardSummary, StudioImage, SystemPrompt, TrashItem, UpdateView, LocalApiView, Vorlage } from './types'
import { LANG_HEADER, getLang, t } from '../i18n'
import { startCommand } from '../lib/platform'

/** Server answered with an error status. `detail` is the server's text, in the UI language it was sent (X-Cloudfree-Lang). */
export class ApiError extends Error {
  status: number
  /** Stable error code from the body (`{"detail", "code", ...}`), e.g. "license_required". */
  code?: string
  /** The whole JSON error body, for extra fields (needed_bytes, license, ...). */
  data?: Record<string, unknown>
  constructor(status: number, detail: string, data?: Record<string, unknown>) {
    super(detail)
    this.status = status
    if (data) {
      this.data = data
      if (typeof data.code === 'string') this.code = data.code
    }
  }
}

/** The server could not be reached at all. */
export class OfflineError extends Error {
  constructor() {
    super(t('common.error.offline', { command: startCommand() }))
  }
}

function fallbackDetail(status: number): string {
  if (status === 403 || status === 421) return t('common.error.localOnly')
  if (status === 404) return t('common.error.notFound')
  if (status >= 500) return t('common.error.internal')
  if (status === 409) return t('common.error.busy')
  return t('common.error.generic', { status: String(status) })
}

async function readError(res: Response): Promise<{ detail: string; data?: Record<string, unknown> }> {
  try {
    const body = await res.json()
    const data = body && typeof body === 'object' && !Array.isArray(body) ? (body as Record<string, unknown>) : undefined
    if (body && typeof body.detail === 'string') return { detail: body.detail, data }
    if (body && Array.isArray(body.detail) && body.detail[0]?.msg) return { detail: String(body.detail[0].msg), data }
  } catch {
    /* body was not JSON */
  }
  return { detail: fallbackDetail(res.status) }
}

export async function request(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers)
  // every request says the UI language, so server messages come back in it
  if (!headers.has(LANG_HEADER)) headers.set(LANG_HEADER, getLang())
  if (init.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json')
  let res: Response
  try {
    res = await fetch(path, { credentials: 'same-origin', ...init, headers })
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') throw err
    throw new OfflineError()
  }
  // Vite's dev proxy answers 502/503/504 when the backend is down.
  if ((res.status === 502 || res.status === 503 || res.status === 504) && !res.headers.get('content-type')?.includes('json')) {
    throw new OfflineError()
  }
  if (!res.ok) {
    const err = await readError(res)
    throw new ApiError(res.status, err.detail, err.data)
  }
  return res
}

export async function json<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await request(path, init)
  if (res.status === 204) return undefined as T
  const text = await res.text()
  return (text ? JSON.parse(text) : undefined) as T
}

function body(data: unknown): RequestInit {
  return { method: 'POST', body: JSON.stringify(data) }
}

function unwrapList<T>(data: unknown, key: string): T[] {
  if (Array.isArray(data)) return data as T[]
  if (data && typeof data === 'object' && Array.isArray((data as Record<string, unknown>)[key])) {
    return (data as Record<string, T[]>)[key]
  }
  if (data && typeof data === 'object' && Array.isArray((data as Record<string, unknown>).items)) {
    return (data as Record<string, T[]>).items
  }
  return []
}

export const api = {
  status: () => json<Status>('/api/status'),
  /** Windows and Linux: ask the app for another mode, the lock or a backup. It then closes this window. */
  changeMode: (action: ProtectionAction) => json<{ action: ProtectionAction }>('/api/app/mode', body({ action })),
  /** Frees Qwen's memory now. Answers status.llm; 409 while Qwen is busy (detail in the UI language). */
  unloadLlm: () => json<LlmStatus>('/api/llm/unload', { method: 'POST' }),
  /** The person writes a question: load the model already. `state` "skipped" is an answer, not an error. */
  preloadLlm: (chatId: string | null, images: boolean, knowledge: boolean) =>
    json<{ state: 'started' | 'ready' | 'skipped'; reason: string | null }>(
      '/api/llm/preload', body({ ...(chatId ? { chat_id: chatId } : {}), images, ...(knowledge ? { wissen: true } : {}) })),
  /** Local-only checks: loopback bind, network self-test, engine and model checksums. */
  security: () => json<SecurityStatus>('/api/sicherheit'),
  /** Recompute every model checksum in the background (202; 409 while one runs). */
  verifyModels: () => json<SecurityStatus>('/api/sicherheit/modelle/pruefen', { method: 'POST' }),
  /** Accept the current model files as the new reference (after an intended replacement). */
  acceptModels: () => json<SecurityStatus>('/api/sicherheit/modelle/uebernehmen', { method: 'POST' }),

  /** Versions, measurements, recent errors, disk usage (no prompts, no chat text). */
  diagnose: () => json<Diagnose>('/api/diagnose'),

  chats: async () => unwrapList<ChatSummary>(await json('/api/chats'), 'chats'),
  branchChat: (id: string, message: string) =>
    json<{ id: string }>(`/api/chats/${encodeURIComponent(id)}/branch/${encodeURIComponent(message)}`, { method: 'POST' }),
  /** "Use this answer": swaps previous answer `index` with the current one; answers the chat. */
  chooseAnswer: (id: string, message: string, index: number) =>
    json<Chat>(`/api/chats/${encodeURIComponent(id)}/messages/${encodeURIComponent(message)}/versions/${index}/use`, { method: 'POST' }),
  /** Version `index` of a question with everything that followed it; answers the chat. */
  switchCourse: (id: string, message: string, index: number) =>
    json<Chat>(`/api/chats/${encodeURIComponent(id)}/messages/${encodeURIComponent(message)}/course/${index}`, { method: 'POST' }),
  /** "Discard" for an edit that broke off. */
  discardEdit: (id: string) =>
    json<Chat>(`/api/chats/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify({ interrupted_edit: null }) }),
  /** `quotedFrom`: chats the first message quotes. */
  createChat: (personaId?: string | null, projektId?: string | null, temporary = false, manner?: string | null, quotedFrom: string[] = [], personaStyle?: Partial<PersonaStyle>) =>
    json<Chat>('/api/chats', body({
      ...(personaId ? { persona_id: personaId } : {}), ...(projektId ? { projekt_id: projektId } : {}), ...(temporary ? { temporary } : {}), ...(manner ? { manner } : {}),
      ...(quotedFrom.length ? { quoted_from: quotedFrom } : {}), ...(personaStyle ? { persona_style: personaStyle } : {}),
    })),
  /** "Keep this chat": a temporary chat is saved from now on. */
  keepChat: (id: string) => json<Chat>(`/api/chats/${encodeURIComponent(id)}/behalten`, { method: 'POST' }),
  /** "Edit as document": the person's version of an answer; answers the chat. */
  editAnswer: (id: string, message: string, content: string) =>
    json<Chat>(`/api/chats/${encodeURIComponent(id)}/messages/${encodeURIComponent(message)}`, { method: 'PATCH', body: JSON.stringify({ content }) }),
  deletedChats: async () => (await json<{ chats: DeletedChat[] }>('/api/chats/papierkorb')).chats,
  /** A deleted chat to read; it stays deleted. */
  deletedChat: (key: string) => json<{ key: string; title: string; deleted_at: string | null; messages: ChatMessage[] }>(`/api/chats/papierkorb/${encodeURIComponent(key)}`),
  restoreChat: (key: string) => json<Chat>(`/api/chats/papierkorb/${encodeURIComponent(key)}/wiederherstellen`, { method: 'POST' }),
  /** For good. */
  purgeChat: (key: string) => json<unknown>(`/api/chats/papierkorb/${encodeURIComponent(key)}`, { method: 'DELETE' }),
  purgeAllChats: () => json<{ deleted: number }>('/api/chats/papierkorb', { method: 'DELETE' }),
  skills: async () => (await json<{ skills: Skill[] }>('/api/skills')).skills,
  createSkill: (s: Omit<Skill, 'id'>) => json<Skill>('/api/skills', body(s)),
  updateSkill: (id: string, s: Partial<Omit<Skill, 'id'>>) =>
    json<Skill>(`/api/skills/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(s) }),
  deleteSkill: (id: string) => json<unknown>(`/api/skills/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  /** Persona for this chat; null = Standard. */
  setChatPersona: (id: string, personaId: string | null) =>
    json<Chat>(`/api/chats/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify({ persona_id: personaId }) }),
  /** Thinking or answer style changed in a chat with a persona: it counts there only. */
  setPersonaStyle: (id: string, style: Partial<PersonaStyle>) =>
    json<Chat>(`/api/chats/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify({ persona_style: style }) }),

  systemPrompt: () => json<SystemPrompt>('/api/grundanweisung'),
  /** Empty text = back to the default. */
  saveSystemPrompt: (text: string) => json<SystemPrompt>('/api/grundanweisung', { method: 'PUT', body: JSON.stringify({ text }) }),
  personas: async () => (await json<{ personas: Persona[] }>('/api/personas')).personas,
  createPersona: (p: Omit<Persona, 'id'>) => json<Persona>('/api/personas', body(p)),
  updatePersona: (id: string, p: Partial<Omit<Persona, 'id'>>) =>
    json<Persona>(`/api/personas/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(p) }),
  deletePersona: (id: string) => json<unknown>(`/api/personas/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  notes: async () => (await json<{ notizen: Note[] }>('/api/notizen')).notizen,
  deleteNote: (id: string) => json<unknown>(`/api/notizen/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  chat: (id: string) => json<Chat>(`/api/chats/${encodeURIComponent(id)}`),
  renameChat: (id: string, title: string) =>
    json<Chat>(`/api/chats/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify({ title }) }),
  deleteChat: (id: string) => json<unknown>(`/api/chats/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  /** Only a chat in which nothing was said yet; the answer is what was chosen for it. */
  dropUnsent: (id: string) => json<{ persona_id: string | null; persona_style: PersonaStyle | null; changed: Partial<PersonaStyle> | null; manner: string | null; connections: string[] }>(
    `/api/chats/${encodeURIComponent(id)}?unsent=true`, { method: 'DELETE' }),
  /** Pin to "Pinned" or unpin; does not change the chat's date. */
  pinChat: (id: string, pinned: boolean) =>
    json<Chat>(`/api/chats/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify({ pinned }) }),
  /** Full text over titles, messages and attached documents of all chats. */
  searchChats: (q: string, signal?: AbortSignal) =>
    json<SearchResponse>(`/api/chats/suche?${new URLSearchParams({ q })}`, { signal }),
  /** Upload a document; the server reads its text and keeps the file, so that it can be shown as it is. */
  uploadDocument: (file: File, signal?: AbortSignal) =>
    json<ChatDocument>(`/api/dokumente?${new URLSearchParams({ name: file.name })}`, {
      method: 'POST',
      body: file,
      signal,
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
    }),
  /** A scanned PDF: the server recognizes its text and keeps it like an uploaded document. `id`: the progress events carry it. */
  readScan: (file: File, id: string, signal?: AbortSignal) =>
    json<ChatDocument>(`/api/workspace/vision/document?${new URLSearchParams({ name: file.name, id })}`, {
      method: 'POST',
      body: file,
      signal,
      headers: { 'Content-Type': 'application/pdf' },
    }),
  /** Only the text of a PDF, Word, Excel or text file, for a comparison. The server stores nothing. */
  documentText: (file: File, signal?: AbortSignal) =>
    json<{ text: string; truncated: boolean }>(`/api/dokumente/text?${new URLSearchParams({ name: file.name })}`, {
      method: 'POST',
      body: file,
      signal,
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
    }),
  /** An image for Qwen to look at: the server keeps a cleaned JPEG copy (1024 px). */
  uploadChatImage: (file: Blob, name: string, signal?: AbortSignal) =>
    json<ChatImage>(`/api/chatbilder?${new URLSearchParams({ name })}`, {
      method: 'POST',
      body: file,
      signal,
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
    }),
  /** "Im Chat besprechen": a gallery image as a chat image. */
  chatImageFromGallery: (imageId: string) => json<ChatImage>('/api/chatbilder/aus-galerie', body({ image_id: imageId })),
  /** "Discuss in chat" / "Get a review": the image as a chat image, with `kritik` also the question. */
  discussImage: (imageId: string, kritik = false) =>
    json<{ bild: ChatImage; frage: string | null; sheet?: string | null }>(
      `/api/images/${encodeURIComponent(imageId)}/besprechen`,
      body({ kritik }),
    ),
  /** Drop the idle-time description; Studio writes a new one when the Mac is idle. */
  forgetDescription: (imageId: string) =>
    json<StudioImage>(`/api/images/${encodeURIComponent(imageId)}/beschreibung`, { method: 'DELETE' }),

  /** Knowledge: shared folders, index state, files that could not be read. */
  knowledge: () => json<KnowledgeOverview>('/api/wissen'),
  /** Subfolders for the folder picker (names only). No path = your home folder. */
  browseFolders: (pfad?: string | null, signal?: AbortSignal) =>
    json<FolderListing>(`/api/wissen/durchsuchen${pfad ? `?${new URLSearchParams({ pfad })}` : ''}`, { signal }),
  addKnowledgeFolder: (pfad: string) => json<KnowledgeFolder>('/api/wissen/ordner', body({ pfad })),
  /** The folder was moved or renamed: it keeps its id and what was read of it. */
  moveKnowledgeFolder: (id: string, pfad: string) =>
    json<KnowledgeFolder>(`/api/wissen/ordner/${encodeURIComponent(id)}/ort`, body({ pfad })),
  removeKnowledgeFolder: (id: string) => json<unknown>(`/api/wissen/ordner/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  reindexKnowledge: () => json<unknown>('/api/wissen/neu-indizieren', { method: 'POST' }),
  /** Probe: what Qwen would get for this question. */
  probeKnowledge: (frage: string, folder?: string | string[]) => json<{ treffer: KnowledgePassage[] }>('/api/wissen/suche', body(Array.isArray(folder) ? { frage, folders: folder } : { frage, folder })),
  discardChatImage: (id: string) => json<unknown>(`/api/chatbilder/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  /** Dictation: a WAV (16 kHz, mono, 16 bit) becomes text. Nothing is stored. */
  dictate: (wav: Blob, sprache: 'de' | 'en' | 'auto' = 'de', signal?: AbortSignal) =>
    json<DiktatResult>(`/api/diktat?${new URLSearchParams({ sprache })}`, {
      method: 'POST',
      body: wav,
      signal,
      headers: { 'Content-Type': 'audio/wav' },
    }),
  /** Attached but not sent: drop it again. */
  discardDocument: (id: string) => json<unknown>(`/api/dokumente/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  /** The text of a document, page by page. `base` is a `documentUrl`. */
  documentPages: (base: string) => json<ChatDocumentFull>(base),
  /** A file as it is, for the document panel. */
  fileBytes: async (url: string) => (await request(url)).arrayBuffer(),
  sheets: (url: string) => json<Sheets>(url),
  stopChat: (id: string) => json<unknown>(`/api/chats/${encodeURIComponent(id)}/stop`, { method: 'POST' }),

  jobs: async () => unwrapList<Job>(await json('/api/jobs'), 'jobs'),
  createJob: (job: NewJob) => json<Job>('/api/jobs', body(job)),
  /** Returns the job as the server left it: normally 'abgebrochen'; 409 if it had already finished. */
  cancelJob: (id: string) => json<Job>(`/api/jobs/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  /** Cancel those of these jobs that still wait; `ids`: the cancelled ones. */
  cancelJobs: (ids: string[]) => json<{ ids: string[] }>('/api/jobs/abbrechen', body({ ids })),
  /** "Undo" of a cancel: back to the old places in the queue. */
  restoreJobs: async (ids: string[]) => (await json<{ jobs: Job[] }>('/api/jobs/zuruecklegen', body({ ids }))).jobs,
  /** "Erneut": the server clones the failed job with its kind, input pictures and figures. */
  retryJob: (id: string) => json<Job>(`/api/jobs/${encodeURIComponent(id)}/erneut`, { method: 'POST' }),
  /** Variants ×n: n jobs with seeds s…s+n-1 as one group. */
  createVariants: (job: NewJob, anzahl = 4) => json<{ group: string; jobs: Job[] }>('/api/jobs/varianten', body({ ...job, anzahl })),
  /** "Render later" on or off for a waiting job (409 once it started). */
  setJobLater: (id: string, spaeter: LaterMode | null) =>
    json<Job>(`/api/jobs/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify({ spaeter }) }),
  /** Reorder waiting jobs: the given ids swap their places in this order (others stay). */
  reorderJobs: (ids: string[]) => json<{ jobs: Job[]; uebersprungen?: string[] }>('/api/jobs/reihenfolge', body({ ids })),
  /** "Next": to the front of the queue (the running job finishes first). */
  jobNext: (id: string) => json<Job>(`/api/jobs/${encodeURIComponent(id)}/als-naechstes`, { method: 'POST' }),
  /** Pause or resume the queue by hand; a running job finishes. */
  pauseQueue: (pausiert: boolean) =>
    json<Status['queue']>('/api/warteschlange', { method: 'PATCH', body: JSON.stringify({ pausiert }) }),
  /** Measured memory (Studio with Qwen, the image engine, the helper, other apps). */
  memory: (signal?: AbortSignal) => json<MemoryView>('/api/speicher', { signal }),
  settings: () => json<Settings>('/api/einstellungen'),
  patchSettings: (patch: SettingsPatch) =>
    json<Settings>('/api/einstellungen', { method: 'PATCH', body: JSON.stringify(patch) }),

  images: async (cursor: string | null, limit = 40, query: ImageQuery = {}, signal?: AbortSignal): Promise<ImagePage> => {
    const q = new URLSearchParams({ limit: String(limit) })
    if (cursor) q.set('cursor', cursor)
    if (query.favorit) q.set('favorit', 'true')
    if (query.sterne) q.set('sterne', String(query.sterne))
    if (query.q?.trim()) q.set('q', query.q.trim())
    if (query.projekt) q.set('projekt', query.projekt)
    const data = await json<unknown>(`/api/images?${q}`, { signal })
    const images = unwrapList<StudioImage>(data, 'images')
    const obj = (data && !Array.isArray(data) ? data : {}) as Record<string, unknown>
    const next = (obj.next_cursor ?? obj.cursor ?? null) as string | null
    const total = typeof obj.total === 'number' ? obj.total : undefined
    const total_all = typeof obj.total_all === 'number' ? obj.total_all : undefined
    const counts = (obj.counts && typeof obj.counts === 'object' ? obj.counts : undefined) as GalleryCounts | undefined
    return { images, next_cursor: next, total, total_all, counts }
  },
  image: (id: string) => json<StudioImage>(`/api/images/${encodeURIComponent(id)}`),
  /** Jump to a sheet number ("B-0012", "b12", "12"); 404 says whether it is in the trash or unknown. */
  imageBySheet: (blatt: string, signal?: AbortSignal) =>
    json<StudioImage>(`/api/images/blatt/${encodeURIComponent(blatt.trim())}`, { signal }),
  /** Multi-select: one action for up to 200 images. `wiederherstellen` takes the old image ids (undo). */
  bulkImages: (ids: string[], aktion: BulkAction) =>
    json<{ aktion: BulkAction; ok: string[]; fehlt: string[]; images: StudioImage[] }>('/api/images/sammel', body({ ids, aktion })),
  deleteImage: (id: string) => json<unknown>(`/api/images/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  /** Favourite and stars (written into the image's .json). */
  patchImage: (id: string, patch: { favorit?: boolean; sterne?: number }) =>
    json<StudioImage>(`/api/images/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  /** ESRGAN 2× or 4× as its own job (~15 s, no sampling). 409 when the upscaler file is missing. */
  upscaleImage: (id: string, faktor: 2 | 4) => json<Job>(`/api/images/${encodeURIComponent(id)}/hochskalieren`, body({ faktor })),
  /** "Change …": an instruction on the picture; with a mask only there (retouch). */
  /** Four more like it, with its description, shape, project and own photo. `photo_kept`: false if the photo is gone. */
  similarImages: (id: string) =>
    json<{ group: string; jobs: Job[]; photo_kept: boolean }>(`/api/images/${encodeURIComponent(id)}/aehnliche`, { method: 'POST' }),
  editImage: (id: string, anweisung: string, maskId?: string | null) =>
    json<Job>(`/api/images/${encodeURIComponent(id)}/aendern`, body(maskId ? { anweisung, mask_id: maskId } : { anweisung })),
  trash: async () => (await json<{ items: TrashItem[] }>('/api/papierkorb')).items,
  /** Back from the trash; accepts the trash entry id or the old image id. */
  restoreImage: (id: string) => json<StudioImage>(`/api/papierkorb/${encodeURIComponent(id)}/wiederherstellen`, { method: 'POST' }),
  /** These images leave Studio, into the trash of the computer. `folder`: where they lie instead when this drive has none. */
  emptyTrash: (ids: string[]) => json<{ count: number; folder: string | null }>('/api/papierkorb/leeren', body({ ids })),
  /** Keep the images the trash deadline has announced: it starts over for them. */
  keepTrash: () => json<{ count: number }>('/api/papierkorb/behalten', { method: 'POST' }),
  /** Own photo (PNG, JPEG, WebP, HEIC) or a painted mask (PNG) as raw body; stored without EXIF/GPS. */
  uploadVorlage: (file: Blob, name: string, zweck: 'foto' | 'maske' = 'foto', signal?: AbortSignal) =>
    json<Vorlage>(`/api/vorlagen?${new URLSearchParams({ name, zweck })}`, {
      method: 'POST',
      body: file,
      signal,
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
    }),
  deleteVorlage: (id: string) => json<unknown>(`/api/vorlagen/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  figuren: async () => (await json<{ figuren: Figur[] }>('/api/figuren')).figuren,
  createFigur: (f: { name: string; beschreibung: string; vorlage_id: string | null; seed?: number; fester_seed?: boolean }) =>
    json<Figur>('/api/figuren', body(f)),
  updateFigur: (id: string, f: Partial<{ name: string; beschreibung: string; vorlage_id: string | null; seed: number; fester_seed: boolean }>) =>
    json<Figur>(`/api/figuren/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(f) }),
  deleteFigur: (id: string) => json<unknown>(`/api/figuren/${encodeURIComponent(id)}`, { method: 'DELETE' }),

  /* ---------- projects: chats, images and a style bundled; the context goes to Qwen ---------- */
  projekte: async () => (await json<{ projekte: Projekt[] }>('/api/projekte')).projekte,
  createProjekt: (p: ProjektInput) => json<Projekt>('/api/projekte', body(p)),
  patchProjekt: (id: string, p: Partial<ProjektInput>) =>
    json<Projekt>(`/api/projekte/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(p) }),
  /** Into a project (null: out of any project). */
  assignProjekt: (projektId: string | null, opts: { chat_ids?: string[]; image_ids?: string[] }) =>
    json<{ projekt_id: string | null; chats: string[]; images: string[] }>('/api/projekte/zuordnen', body({ projekt_id: projektId, ...opts })),

  /* ---------- night shift: many images overnight, Qwen rates them, the best are picked ---------- */
  nachtschichten: (signal?: AbortSignal) =>
    json<{ nachtschichten: NachtschichtSummary[]; aktiv: string | null }>('/api/nachtschicht', { signal }),
  nachtschicht: (id: string, signal?: AbortSignal) => json<Nachtschicht>(`/api/nachtschicht/${encodeURIComponent(id)}`, { signal }),
  nachtschichtSchaetzung: (entwuerfe: number, finals: number, format: string, signal?: AbortSignal) =>
    json<NachtschichtSchaetzung>(
      `/api/nachtschicht/schaetzung?${new URLSearchParams({ entwuerfe: String(entwuerfe), finals: String(finals), format })}`,
      { signal },
    ),
  createNachtschicht: (n: NachtschichtInput) => json<Nachtschicht>('/api/nachtschicht', body(n)),
  seenNachtschicht: (id: string) =>
    json<Nachtschicht>(`/api/nachtschicht/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify({ gesehen: true }) }),
  cancelNachtschicht: (id: string) => json<Nachtschicht>(`/api/nachtschicht/${encodeURIComponent(id)}/abbrechen`, { method: 'POST' }),
  nachtschichtJetzt: (id: string) => json<Nachtschicht>(`/api/nachtschicht/${encodeURIComponent(id)}/jetzt`, { method: 'POST' }),
  deleteNachtschicht: (id: string) => json<unknown>(`/api/nachtschicht/${encodeURIComponent(id)}`, { method: 'DELETE' }),

  /** An image Qwen only proposed (documents or Knowledge in the context): order it, or drop it. A failed or cancelled one: make it again. */
  decideChatAuftrag: (chatId: string, d: { message_id: string; index: number; aktion: 'bestellen' | 'verwerfen' | 'erneut' }) =>
    json<{ auftrag: ChatAuftrag }>(`/api/chats/${encodeURIComponent(chatId)}/auftraege`, body(d)),
  /* ---------- storyboards: Qwen plans a shot list, all shots go into a contact sheet ---------- */
  storyboards: async () => (await json<{ storyboards: StoryboardSummary[] }>('/api/storyboards')).storyboards,
  storyboard: (id: string, signal?: AbortSignal) => json<Storyboard>(`/api/storyboards/${encodeURIComponent(id)}`, { signal }),
  /** Creates the storyboard and lets Qwen plan it at once (state 'plant'). */
  createStoryboard: (sb: { geschichte: string; anzahl: number; format: string; stil?: string; seed_modus?: 'gleich' | 'zufall' }) =>
    json<Storyboard>('/api/storyboards', body(sb)),
  replanStoryboard: (id: string, changes: { geschichte?: string; anzahl?: number; format?: string; stil?: string } = {}) =>
    json<Storyboard>(`/api/storyboards/${encodeURIComponent(id)}/planen`, body(changes)),
  stopStoryboard: (id: string) => json<Storyboard>(`/api/storyboards/${encodeURIComponent(id)}/stop`, { method: 'POST' }),
  patchStoryboard: (
    id: string,
    patch: Partial<{ titel: string; format: string; stil: string; seed_modus: 'gleich' | 'zufall'; shots: { id?: string; titel: string; beschreibung: string; prompt: string }[] }>,
  ) => json<Storyboard>(`/api/storyboards/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  /** All shots without a picture (or the given ones) as drafts; `neuer_seed` rolls a new seed. */
  renderStoryboard: (id: string, opts: { shot_ids?: string[]; neuer_seed?: boolean } = {}) =>
    json<{ storyboard: Storyboard; gestartet: number }>(`/api/storyboards/${encodeURIComponent(id)}/rendern`, body(opts)),
  deleteStoryboard: (id: string) => json<unknown>(`/api/storyboards/${encodeURIComponent(id)}`, { method: 'DELETE' }),

  /* ---------- updates: the network only on click (POST /api/update/check) ---------- */
  /** What is installed and the last check's result. Never touches the network. */
  update: () => json<UpdateView>('/api/update'),
  /** One request to GitHub's releases API, only because the person clicked. 409/429 when too soon. */
  checkUpdate: () => json<UpdateView>('/api/update/check', { method: 'POST' }),
  /** Runs setup --update for the checked tag (git installs on a release tag with a clean tree). */
  updateLater: () => json<void>('/api/update/later', { method: 'POST' }),
  applyUpdate: (tag: string) => json<UpdateView>('/api/update/apply', body({ tag, confirm: true })),
  /** Ends the server so the app (or the person) starts the new version. */
  restartForUpdate: () => json<{ restarting: boolean; mode: 'auto' | 'manual' }>('/api/update/restart', body({ confirm: true })),

  /* ---------- local OpenAI-compatible API (off by default) ---------- */
  localApi: () => json<LocalApiView>('/api/local-api'),
  setLocalApi: (enabled: boolean) => json<LocalApiView>('/api/local-api', { method: 'PATCH', body: JSON.stringify({ enabled }) }),
  /** The whole token, only when the person asks to see or copy it. */
  localApiToken: async () => (await json<{ token: string }>('/api/local-api/token')).token,
  /** A new token; the old one stops working at once. */
  regenerateLocalApiToken: async () => (await json<{ token: string }>('/api/local-api/token', { method: 'POST' })).token,
}

/** A document of a chat, or (no chat) one that is attached and not sent yet. `/original` below it is the file. */
export function documentUrl(chatId: string | null, id: string): string {
  return `/api/${chatId ? `chats/${encodeURIComponent(chatId)}/` : ''}dokumente/${encodeURIComponent(id)}`
}

/** A chat, or one answer of it, as a Word, Excel or PowerPoint file. */
export function officeUrl(chatId: string, messageId: string | null, format: 'docx' | 'xlsx' | 'pptx', lang: 'en' | 'de', part = ''): string {
  return `/api/chats/${encodeURIComponent(chatId)}${messageId ? `/messages/${encodeURIComponent(messageId)}` : ''}/office/${format}${part}?lang=${lang}`
}

/** One chat as a single offline HTML file (inline styles and images, no scripts). */
export function chatHtmlUrl(id: string, lang: 'en' | 'de'): string {
  return `/api/chats/${encodeURIComponent(id)}/export.html?lang=${lang}`
}

export type BulkAction = 'papierkorb' | 'favorit' | 'kein_favorit' | 'wiederherstellen'

export interface ImageQuery {
  favorit?: boolean
  /** Only images with at least this many stars. */
  sterne?: number
  q?: string
  /** Only this project's images (counts too). */
  projekt?: string
}

/** Download with a speaking file name; `metadaten: false` strips prompt, seed and model from the PNG. */
export function downloadUrl(img: Pick<StudioImage, 'id'>, metadaten = true): string {
  const base = `/api/images/${encodeURIComponent(img.id)}/download`
  return metadaten ? base : `${base}?metadaten=false`
}

/** Several images as one ZIP, each as `downloadUrl` gives it. */
export function imagesZipUrl(ids: string[], metadaten: boolean, lang: 'en' | 'de'): string {
  return `/api/images/zip?lang=${lang}${metadaten ? '' : '&metadaten=false'}&ids=${ids.map(encodeURIComponent).join(',')}`
}

/** Download link for the export archive (streamed ZIP, never secrets). */
export function exportUrl(opts: { chats: boolean; dateien: boolean; bilder: boolean; videos: boolean }, lang: 'en' | 'de'): string {
  const q = new URLSearchParams({ lang })
  for (const [part, on] of Object.entries(opts)) if (!on) q.set(part, 'false')
  return `/api/export?${q}`
}

export function imageUrl(img: Pick<StudioImage, 'url' | 'file' | 'filename' | 'id'>): string {
  if (img.url) return img.url
  if (img.file) return `/media/${encodeURIComponent(img.file)}`
  if (img.filename) return `/media/${encodeURIComponent(img.filename)}`
  return `/media/${encodeURIComponent(img.id)}.png`
}

/** Small WebP preview (max. 512 px) for grids and lists. The viewer and downloads use imageUrl. */
export function imageThumbUrl(img: Pick<StudioImage, 'url' | 'file' | 'filename' | 'id' | 'thumb_url'>): string {
  if (img.thumb_url) return img.thumb_url
  const file = img.file ?? img.filename
  if (file) return `/media/vorschau/${encodeURIComponent(file)}`
  return imageUrl(img)
}

export function imageSeconds(img: StudioImage): number | null {
  return img.seconds ?? img.duration_seconds ?? null
}
