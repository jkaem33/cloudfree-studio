import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { ArrowUp, BookOpenText, Check, ChevronDown, ChevronRight, Copy, FileText, Folder, FolderPlus, HardDrive, MessageSquare, RefreshCw, Search, Trash2, X } from 'lucide-react'
import { api, ApiError } from '../api/client'
import type { DescribeStatus, FolderListing, KnowledgeFolder, KnowledgeOverview, KnowledgePassage, KnowledgeStatus, Settings, SettingsPatch, StudioImage } from '../api/types'
import { errorText, useStudio } from '../state/studio'
import { chatDate, integer } from '../lib/format'
import { passagePlace } from '../lib/knowledgeLinks'
import { useFolded } from '../lib/chatView'
import { formatBytes, formatPercent } from '../lib/models'
import { featureReason, fixableOnModelsPage, isMacUI } from '../lib/platform'
import { openModelsPage } from '../state/models'
import { openSettingsAt, SETTINGS_PLACE_EVENT } from '../state/more'
import { t as translate, useT } from '../i18n'
import { loadModel } from './ChatDocuments'
import { RowState, Section, Switch } from './Settings'
import { ConfirmDialog, ErrorNote, IconButton, Spinner, copyText, cx, useCopyAllowed, useToast, useToastHost } from './ui'

/* ---------- "Knowledge" in the chat composer ---------- */

const KNOWLEDGE_KEY = 'studio.wissen'

/** The composer's "Knowledge" chip: remembered in this browser, like Think. */
export function useKnowledgeToggle(): [boolean, (on: boolean) => void] {
  const [on, setOn] = useState(() => {
    try {
      return localStorage.getItem(KNOWLEDGE_KEY) === '1'
    } catch {
      return false
    }
  })
  const set = useCallback((v: boolean) => {
    setOn(v)
    try {
      localStorage.setItem(KNOWLEDGE_KEY, v ? '1' : '0')
    } catch {
      /* private mode: the chip still works for this tab */
    }
  }, [])
  return [on, set]
}

/** Shown once at least one folder is shared (the chip makes no sense before). */
export function KnowledgeChip({ on, onToggle, status }: { on: boolean; onToggle: (on: boolean) => void; status: KnowledgeStatus }) {
  const t = useT()
  const empty = status.chunks === 0
  const title = empty
    ? t(status.asked ? 'chat.knowledge.chipTitleReading' : 'chat.knowledge.chipTitleEmpty')
    : t('chat.knowledge.chipTitle', { files: t('chat.knowledge.files', { count: status.files }) })
  return (
    <button type="button" className={cx('chip', on && 'is-on')} aria-pressed={on} onClick={() => onToggle(!on)} title={title}>
      <BookOpenText width={15} height={15} strokeWidth={1.75} aria-hidden />
      <span className="chip-label">{t('chat.knowledge.chip')}</span>
    </button>
  )
}

/* ---------- passages under an own message ---------- */

export function sourceName(p: KnowledgePassage): string {
  if (p.chat_id) return `${p.name}, ${chatDate(p.date)}`
  const place = passagePlace(p)
  return `${p.name}${place ? `, ${place}` : ''}`
}

/** "3 sources from your folders" under the question; open lists them, a row opens the passage. */
export function MessageSources({
  passages,
  hint,
  onOpen,
}: {
  passages: KnowledgePassage[]
  hint?: string | null
  onOpen: (p: KnowledgePassage) => void
}) {
  const t = useT()
  const [open, setOpen] = useFolded()
  const listId = useId()
  if (!passages.length) {
    return (
      <p className="msg-sources__hint">
        <BookOpenText width={13} height={13} strokeWidth={1.75} aria-hidden />
        {hint || t('chat.knowledge.sourcesNone')}
      </p>
    )
  }
  const n = passages.length
  const chats = passages.filter((p) => p.chat_id).length
  return (
    <div className="msg-sources">
      <button type="button" className="msg-sources__toggle" aria-expanded={open} aria-controls={listId} onClick={() => setOpen((o) => !o)}>
        <BookOpenText width={14} height={14} strokeWidth={1.75} aria-hidden />
        {t(chats === 0 ? 'chat.knowledge.sourcesToggle' : chats === n ? 'chatTools.past.sources' : 'chatTools.past.sourcesBoth', { count: n })}
        <ChevronDown className={cx('msg-sources__chev', open && 'is-open')} width={14} height={14} strokeWidth={1.75} aria-hidden />
      </button>
      {open && (
        <ol className="msg-sources__list" id={listId}>
          {passages.map((p) => (
            <li key={p.n}>
              <button type="button" className="msg-source" onClick={() => onOpen(p)}>
                <span className="msg-source__n">{p.n}</span>
                <span className="msg-source__text">
                  <span className="msg-source__name">{sourceName(p)}</span>
                  <span className="msg-source__snippet">{p.text}</span>
                </span>
              </button>
            </li>
          ))}
        </ol>
      )}
      {hint && <p className="msg-sources__note">{hint}</p>}
    </div>
  )
}

/** The passage as the chat model got it, with the file it comes from. */
export function PassageDialog({ passage, onClose, onOpenChat, onOpenFile }: {
  passage: KnowledgePassage | null
  onClose: () => void
  /** Shows the file at the passage; rejects with the reason why not. Missing where there is no room for it. */
  onOpenFile?: (passage: KnowledgePassage) => Promise<void>
  /** The passage comes from an earlier chat: open it there. */
  onOpenChat?: (chatId: string, messageId: string | null) => void
}) {
  const t = useT()
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  const [copied, setCopied] = useState(false)
  const [opening, setOpening] = useState(false)
  /** `folder`: the file is not to blame, its shared folder is not there. */
  const [error, setError] = useState<{ text: string; folder: boolean } | null>(null)
  const mayCopy = useCopyAllowed()
  useToastHost(ref, !!passage)
  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (passage && !d.open) d.showModal()
    if (!passage && d.open) d.close()
    setCopied(false)
    setOpening(false)
    setError(null)
  }, [passage])
  return (
    <dialog
      ref={ref}
      className="confirm ps-dialog"
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault()
        e.stopPropagation()
        onClose()
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') e.stopPropagation()
      }}
      onClick={(e) => {
        if (e.target === ref.current) onClose()
      }}
    >
      {passage && (
        <div className="ps-dialog__box">
          <header className="ci-dialog__head">
            <h2 id={titleId} className="ci-dialog__title">
              <span className="ps-dialog__n">{passage.n}</span> {sourceName(passage)}
            </h2>
            <IconButton label={t('common.action.close')} onClick={onClose} autoFocus>
              <X width={18} height={18} aria-hidden />
            </IconButton>
          </header>
          {passage.chat_id ? onOpenChat && (
            <p className="ps-dialog__path">
              <button type="button" className="link-btn" onClick={() => onOpenChat(passage.chat_id!, passage.message_id ?? null)}>
                <MessageSquare width={13} height={13} aria-hidden />
                {t('chatTools.past.open')}
              </button>
            </p>
          ) : <p className="ps-dialog__path">
            <span title={passage.pfad}>{passage.rel}</span>
            {mayCopy && (
              <button
                type="button"
                className="link-btn"
                onClick={async () => {
                  if (await copyText(passage.pfad)) setCopied(true)
                }}
              >
                {copied ? <Check width={13} height={13} aria-hidden /> : <Copy width={13} height={13} aria-hidden />}
                {copied ? t('chat.knowledge.pathCopied') : t('chat.knowledge.copyPath')}
              </button>
            )}
          </p>}
          {!passage.chat_id && onOpenFile && (
            <button type="button" className="btn btn--secondary btn--sm ps-dialog__open" disabled={opening}
              onClick={async () => {
                setOpening(true)
                setError(null)
                try {
                  await onOpenFile(passage)
                } catch (err) {
                  setError({ text: errorText(err), folder: err instanceof ApiError && err.code === 'folder_away' })
                }
                setOpening(false)
              }}>
              {opening ? <Spinner size={14} /> : <FileText width={15} height={15} strokeWidth={1.75} aria-hidden />}
              {t('chat.knowledge.openFile')}
            </button>
          )}
          {error && (
            <ErrorNote>
              {error.text}{' '}
              {error.folder && <button type="button" className="link-btn" onClick={() => { onClose(); openSettingsAt(t('chat.knowledge.title')) }}>{t('sources.at.openSettings')}</button>}
            </ErrorNote>
          )}
          <div className="ps-dialog__text">{passage.text}</div>
          <p className="ci-dialog__note">{passage.chat_id ? t('chatTools.past.passageNote') : t('chat.knowledge.passageNote')}</p>
        </div>
      )}
    </dialog>
  )
}

/* ---------- settings: idle work and shared folders ---------- */

function describeLine(s: DescribeStatus | undefined): string {
  if (!s) return ''
  const count = s.total
    ? translate('chat.knowledge.describedCount', { done: integer(s.described), total: integer(s.total) })
    : translate('chat.knowledge.noImages')
  switch (s.state) {
    case 'fehlt':
      return translate('chat.knowledge.describeMissing')
    case 'aus':
      return translate('chat.knowledge.paused', { count })
    case 'arbeitet':
      return translate('chat.knowledge.describing', { name: s.current ?? translate('chat.knowledge.anImage'), count })
    case 'wartet':
      return translate('chat.knowledge.waiting', { count, reason: s.reason ?? translate('chat.knowledge.idleReason') })
    default:
      return s.total === 1
        ? translate('chat.knowledge.describedOne')
        : s.total
          ? translate('chat.knowledge.describedAll', { count: s.total })
          : count
  }
}

/** The index status line: a few parts joined with " · " (each part a whole phrase). */
function knowledgeLine(s: KnowledgeStatus | undefined): string {
  if (!s) return ''
  const files = `${translate('chat.knowledge.files', { count: s.files })} · ${translate('chat.knowledge.sections', { count: s.chunks })}`
  const pending = s.pending ? translate('chat.knowledge.pending', { files: translate('chat.knowledge.files', { count: s.pending }) }) : null
  const join = (...parts: (string | null)[]) => parts.filter(Boolean).join(' · ')
  switch (s.state) {
    case 'fehlt':
      return translate('chat.knowledge.indexMissing')
    case 'leer':
      return translate('chat.knowledge.indexEmpty')
    case 'aus':
      return join(translate('chat.knowledge.pausedShort'), files, pending)
    case 'prueft':
      return join(translate('chat.knowledge.checking'), files)
    case 'arbeitet':
      return join(translate('chat.knowledge.reading', { name: s.current ?? translate('chat.knowledge.aFile') }), files, pending)
    case 'wartet':
      return join(files, pending, translate('chat.knowledge.waitingShort', { reason: s.reason ?? translate('chat.knowledge.idleReason') }))
    default:
      return join(translate('chat.knowledge.current'), files)
  }
}

/** How far a folder is read, then what came of it. */
function folderProgress(f: KnowledgeFolder): string {
  const read = f.gelesen ?? 0
  if (!read && f.offen == null) return translate('chat.knowledge.folderUnread')
  if (f.offen) return translate('chat.knowledge.folderProgress', { done: integer(read), total: integer(read + f.offen) })
  return `${translate('chat.knowledge.files', { count: f.dateien })} · ${translate('chat.knowledge.sections', { count: f.abschnitte })}`
}

/** A part waits for a model: the way to it. */
function FixLink({ purpose }: { purpose: 'knowledge' | 'chat' }) {
  const t = useT()
  return (
    <p className="set-row__status">
      <button type="button" className="btn btn--secondary btn--sm" onClick={() => openModelsPage(purpose)}>{t('chat.knowledge.getModel')}</button>
    </p>
  )
}

/** "Knowledge": shared folders first, then what Studio does with them in idle time, a probe search, image descriptions. */
export function KnowledgeSection({
  settings,
  save,
  row,
}: {
  settings: Settings
  save: (key: string, patch: SettingsPatch) => Promise<boolean>
  row: (key: string) => { busy: boolean; saved: boolean; error: string | null }
}) {
  const { status, connection } = useStudio()
  const toast = useToast()
  const t = useT()
  const idle = status?.leerlauf
  const [data, setData] = useState<KnowledgeOverview | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [picker, setPicker] = useState(false)
  const [removing, setRemoving] = useState<KnowledgeFolder | null>(null)
  const [removeBusy, setRemoveBusy] = useState(false)
  const [removeError, setRemoveError] = useState<string | null>(null)
  const [errorsOpen, setErrorsOpen] = useState(false)
  const addRef = useRef<HTMLButtonElement>(null)
  /** A folder that is not in its place, while the person chooses the new one. */
  const [moving, setMoving] = useState<KnowledgeFolder | null>(null)
  const placeRef = useRef<HTMLButtonElement | null>(null)
  const describeId = useId()
  const indexId = useId()
  const errorsId = useId()

  const load = useCallback(async () => {
    try {
      setData(await api.knowledge())
      setLoadError(null)
    } catch (err) {
      setLoadError(errorText(err))
    }
  }, [])

  // the overview follows the index (status pushes the counts; the folder list is fetched again,
  // at most every 2 s while indexing runs file after file)
  const stamp = idle ? `${idle.wissen.files}/${idle.wissen.chunks}/${idle.wissen.errors}/${idle.wissen.folders}/${idle.wissen.pending}` : ''
  const loadedOnce = useRef(false)
  const soon = useRef<number | null>(null)
  useEffect(() => {
    if (connection === 'offline') return
    if (!loadedOnce.current) {
      loadedOnce.current = true
      void load()
      return
    }
    soon.current ??= window.setTimeout(() => {
      soon.current = null
      void load()
    }, 2000)
  }, [load, stamp, connection])
  useEffect(() => () => {
    if (soon.current !== null) window.clearTimeout(soon.current)
    soon.current = null
  }, [])

  // a drive is plugged in or pulled out without a word: look again when the person comes back or is sent here, and while one is missing
  const missing = !!data?.ordner.some((f) => f.fehlt)
  useEffect(() => {
    if (connection === 'offline') return
    const again = () => document.visibilityState === 'visible' && void load()
    window.addEventListener('focus', again)
    window.addEventListener(SETTINGS_PLACE_EVENT, again)
    const timer = missing ? window.setInterval(again, 5000) : undefined
    return () => {
      window.removeEventListener('focus', again)
      window.removeEventListener(SETTINGS_PLACE_EVENT, again)
      window.clearInterval(timer)
    }
  }, [load, missing, connection])

  const folders = data?.ordner ?? []
  const errors = data?.fehler ?? []
  const wissen = idle?.wissen ?? data?.status
  // Windows/Linux: say why a part is off (not on this system, or a download missing) instead of the Mac's lines
  const mac = isMacUI(status)
  const features = status?.features
  const describeMissing = idle?.beschreiben.available === false
  const describeFix = mac ? idle?.beschreiben.state === 'fehlt' && features?.describe?.reason !== 'not_approved' : fixableOnModelsPage(features?.describe)
  const describeOff = describeFix ? t('chat.knowledge.describeMissing')
    : !mac || features?.describe?.reason === 'not_approved' ? featureReason(features, 'describe') : null
  const knowledgeMissing = wissen?.available === false
  const knowledgeDown = wissen?.state === 'fehlt' || features?.knowledge.available === false
  const knowledgeFix = knowledgeDown && (fixableOnModelsPage(features?.knowledge) || (mac && !features?.knowledge?.reason))
  const knowledgeOff = !knowledgeDown ? null
    : knowledgeFix ? t('chat.knowledge.indexMissing')
    : !mac || features?.knowledge?.reason === 'not_approved' ? featureReason(features, 'knowledge') : null
  const closed = status?.protection?.mode === 'enterprise'
  // something is not read yet, and Studio is not at it because of a click already
  const unread = !closed && !knowledgeDown && !wissen?.asked && folders.some((f) => !f.fehlt && (f.offen == null || f.offen > 0))

  return (
    <Section title={t('chat.knowledge.title')}>
      <div className="set-row set-row--stack">
        <div className="kn-head">
          <span className="kn-head__text">
            <span className="set-row__label">{t('chat.knowledge.folders')}</span>
            <span className="set-row__hint">{t('chat.knowledge.foldersHint')}</span>
          </span>
          <span className="kn-head__actions">
            {folders.length > 0 && (
              <button
                type="button"
                className="btn btn--ghost btn--sm"
                disabled={closed}
                aria-describedby={closed ? `${indexId}-closed` : undefined}
                onClick={async () => {
                  try {
                    await api.reindexKnowledge()
                    toast(t(unread ? 'chat.knowledge.readNowToast' : 'chat.knowledge.rescanToast'))
                  } catch (err) {
                    toast(errorText(err), 'error')
                  }
                }}
              >
                <RefreshCw width={14} height={14} strokeWidth={1.75} aria-hidden />
                {t(unread ? 'chat.knowledge.readNow' : 'chat.knowledge.rescan')}
              </button>
            )}
            <button ref={addRef} type="button" className="btn btn--secondary btn--sm" onClick={() => setPicker(true)}
              disabled={closed || connection === 'offline'} aria-describedby={closed ? `${indexId}-closed` : undefined}>
              <FolderPlus width={15} height={15} strokeWidth={1.75} aria-hidden />
              {t('chat.knowledge.addFolder')}
            </button>
          </span>
        </div>
        {loadError && !data && <ErrorNote onRetry={() => void load()}>{t('chat.knowledge.loadFailed', { error: loadError })}</ErrorNote>}
        {closed && <p className="kn-empty" id={`${indexId}-closed`}>{t('chatMore.folders.enterprise')}</p>}
        {data && folders.length === 0 && !closed && (
          <p className="kn-empty">{t('chat.knowledge.noFolders')}</p>
        )}
        {folders.length > 0 && (
          <ul className="kn-folders">
            {folders.map((f) => (
              <li key={f.id} className="kn-folder">
                <span className="kn-folder__icon" aria-hidden>
                  <Folder width={16} height={16} strokeWidth={1.75} />
                </span>
                <span className="kn-folder__text">
                  <span className="kn-folder__name">{f.name}</span>
                  <span className="kn-folder__path" title={f.pfad}>
                    {f.anzeige ?? homeShort(f.pfad)}
                  </span>
                  {f.fehlt ? (
                    <>
                      <span className="kn-folder__meta is-warn">{f.warum}</span>
                      <button type="button" className="btn btn--secondary btn--sm kn-folder__place" disabled={connection === 'offline'}
                        aria-label={t('chat.knowledge.newPlaceLabel', { name: f.name })}
                        onClick={(e) => {
                          placeRef.current = e.currentTarget
                          setMoving(f)
                        }}>
                        {t('chat.knowledge.newPlace')}
                      </button>
                    </>
                  ) : (
                    <span className="kn-folder__meta">
                      {folderProgress(f)}
                      {f.fehler > 0 && <span className="is-warn"> · {t('chat.knowledge.unreadableCount', { count: f.fehler })}</span>}
                      {!!f.uebersprungen && <span className="is-warn"> · {t('chatMore.folders.skipped', { count: f.uebersprungen })}</span>}
                      {!!f.andere && <> · {t('chatMore.folders.otherFormats', { count: f.andere })}</>}
                      {!!f.other_office && <>. {t(f.other_office === f.andere ? 'chatMore.folders.saveAll' : 'chatMore.folders.saveAs', { count: f.other_office })}</>}
                    </span>
                  )}
                  {f.gesperrt && !f.fehlt && <span className="kn-folder__meta is-warn">{t(f.ersetzt ? 'chatMore.folders.replaced' : 'chatMore.folders.noAccess')}</span>}
                </span>
                <IconButton
                  label={t('chat.knowledge.removeLabel', { name: f.name })}
                  size="sm"
                  onClick={() => {
                    setRemoveError(null)
                    setRemoving(f)
                  }}
                >
                  <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden />
                </IconButton>
              </li>
            ))}
          </ul>
        )}
        {data?.scans && <ScansNote scans={data.scans} onLoaded={() => void load()} />}
        {errors.length > 0 && (
          <div className="kn-errors">
            <button type="button" className="link-btn link-btn--muted" aria-expanded={errorsOpen} aria-controls={errorsId} onClick={() => setErrorsOpen((o) => !o)}>
              <ChevronRight className={cx('kn-errors__chev', errorsOpen && 'is-open')} width={14} height={14} strokeWidth={1.75} aria-hidden />
              {t('chat.knowledge.errorsToggle', { count: errors.length })}
            </button>
            {errorsOpen && (
              <ul className="kn-errors__list" id={errorsId}>
                {errors.map((e) => (
                  <li key={e.rel}>
                    <span className="kn-errors__name">{e.rel}</span> · {e.grund}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>

      <div className="set-row">
        <div className="set-row__text">
          <span className="set-row__label" id={`${indexId}-l`}>
            {t('chat.knowledge.indexLabel')}
          </span>
          <p className="set-row__hint" id={`${indexId}-h`}>
            {t('chat.knowledge.indexHint')}
          </p>
          <p className={cx('set-row__status', wissen?.state === 'arbeitet' && 'is-busy')}>{knowledgeOff ?? knowledgeLine(wissen)}</p>
          {knowledgeFix && <FixLink purpose="knowledge" />}
        </div>
        <div className="set-row__control">
          <RowState {...row('wissen')} />
          <Switch
            checked={settings.wissen_indizieren && !knowledgeMissing}
            onChange={(v) => void save('wissen', { wissen_indizieren: v })}
            labelledBy={`${indexId}-l`}
            describedBy={`${indexId}-h`}
            disabled={row('wissen').busy || wissen?.available === false}
          />
        </div>
        {row('wissen').error && <RowState error={row('wissen').error} />}
      </div>

      {(wissen?.chunks ?? 0) > 0 && <ProbeRow folders={folders} key={folders.map(f => f.id).join()} />}

      <div className="set-row">
        <div className="set-row__text">
          <span className="set-row__label" id={`${describeId}-l`}>
            {t('chat.knowledge.describeLabel')}
          </span>
          <p className="set-row__hint" id={`${describeId}-h`}>
            {t('chat.knowledge.describeHint')}
          </p>
          <p className={cx('set-row__status', idle?.beschreiben.state === 'arbeitet' && 'is-busy')}>{describeOff ?? describeLine(idle?.beschreiben)}</p>
          {describeFix && <FixLink purpose="chat" />}
        </div>
        <div className="set-row__control">
          <RowState {...row('beschreiben')} />
          <Switch
            checked={settings.bilder_beschreiben && !describeMissing}
            onChange={(v) => void save('beschreiben', { bilder_beschreiben: v })}
            labelledBy={`${describeId}-l`}
            describedBy={`${describeId}-h`}
            disabled={row('beschreiben').busy || idle?.beschreiben.available === false}
          />
        </div>
        {row('beschreiben').error && <RowState error={row('beschreiben').error} />}
      </div>


      <FolderPicker
        open={picker}
        onClose={() => {
          setPicker(false)
          requestAnimationFrame(() => addRef.current?.focus())
        }}
        onAdded={(f) => {
          setPicker(false)
          void load()
          toast(t(knowledgeDown ? 'chat.knowledge.addedNoModel' : 'chat.knowledge.added', { name: f.name }))
          requestAnimationFrame(() => addRef.current?.focus())
        }}
        shortcuts={data?.schnellwahl ?? []}
      />
      <FolderPicker
        open={!!moving}
        onClose={() => {
          setMoving(null)
          requestAnimationFrame(() => (placeRef.current?.isConnected ? placeRef.current : addRef.current)?.focus())
        }}
        shortcuts={data?.schnellwahl ?? []}
        choose={{
          title: t('chat.knowledge.newPlaceTitle', { name: moving?.name ?? '' }),
          hint: t('chat.knowledge.newPlaceHint'),
          action: (name) => (name ? t('chat.knowledge.newPlaceNamed', { name }) : t('chat.knowledge.newPlaceThis')),
          onChosen: async ({ pfad }) => {
            if (!moving) return
            const now = await api.moveKnowledgeFolder(moving.id, pfad)
            setMoving(null)
            void load()
            toast(t('chat.knowledge.newPlaceDone', { name: now.name }))
            requestAnimationFrame(() => addRef.current?.focus())
          },
        }}
      />
      <ConfirmDialog
        open={!!removing}
        title={removing ? t('chat.knowledge.removeTitle', { name: removing.name }) : ''}
        confirmLabel={t('chat.knowledge.removeConfirm')}
        danger
        busy={removeBusy}
        error={removeError}
        onCancel={() => {
          setRemoving(null)
          requestAnimationFrame(() => addRef.current?.focus())
        }}
        onConfirm={async () => {
          if (!removing) return
          setRemoveBusy(true)
          try {
            await api.removeKnowledgeFolder(removing.id)
            toast(t('chat.knowledge.removed', { name: removing.name }))
            setRemoving(null)
            void load()
            requestAnimationFrame(() => addRef.current?.focus())
          } catch (err) {
            setRemoveError(errorText(err))
          } finally {
            setRemoveBusy(false)
          }
        }}
      >
        <p>{t('chat.knowledge.removeBody')}</p>
      </ConfirmDialog>
    </Section>
  )
}

/** Scanned PDFs wait for the text recognition: downloads it, then the folders are read again. */
function ScansNote({ scans, onLoaded }: { scans: NonNullable<KnowledgeOverview['scans']>; onLoaded: () => void }) {
  const t = useT()
  const toast = useToast()
  const ctrl = useRef<AbortController | null>(null)
  const [step, setStep] = useState<{ queued?: boolean; loaded?: number } | null>(null)
  const start = async () => {
    if (ctrl.current) return ctrl.current.abort()
    const mine = ctrl.current = new AbortController()
    setStep({ loaded: 0 })
    try {
      await loadModel(scans.model.id, mine.signal, (now) => setStep(now ?? {}))
      await api.reindexKnowledge()
      toast(t('chat.knowledge.scansReading'))
      onLoaded()
    } catch (err) {
      if (!mine.signal.aborted) toast(errorText(err), 'error')
    } finally {
      ctrl.current = null
      setStep(null)
    }
  }
  return (
    <div className="kn-scans">
      <p className="kn-empty">
        {!step ? t('chat.knowledge.scansWaiting', { count: scans.count })
          : step.queued ? t('chat.docs.recognitionQueued') : t('chat.docs.loadingRecognition', { percent: formatPercent(step.loaded ?? 0) })}
      </p>
      <button type="button" className="btn btn--secondary btn--sm" onClick={() => void start()}>
        {step ? t('chat.docs.stopScan') : t('chat.knowledge.scansLoad', { size: formatBytes(scans.model.size_bytes) })}
      </button>
    </div>
  )
}

function homeShort(path: string): string {
  const m = /^\/Users\/[^/]+(\/.*)?$/.exec(path)
  return m ? `~${m[1] ?? ''}` : path
}

/** Try a question: shows what Qwen would get (and proves the index works). */
function ProbeRow({ folders }: { folders: KnowledgeFolder[] }) {
  const [folder, setFolder] = useState('')
  const t = useT()
  const [q, setQ] = useState('')
  const [busy, setBusy] = useState(false)
  const [hits, setHits] = useState<KnowledgePassage[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [shown, setShown] = useState<KnowledgePassage | null>(null)
  const id = useId()
  const run = async () => {
    const frage = q.trim()
    if (!frage || busy) return
    setBusy(true)
    setError(null)
    try {
      setHits((await api.probeKnowledge(frage, folder || undefined)).treffer)
    } catch (err) {
      setError(errorText(err))
      setHits(null)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="set-row set-row--stack">
      <div className="set-row__text">
        <label className="set-row__label" htmlFor={id}>
          {t('chat.knowledge.probeLabel')}
        </label>
        <p className="set-row__hint" id={`${id}-h`}>
          {t('chat.knowledge.probeHint')}
        </p>
      </div>
      {folders.length > 1 && <select className="input" value={folder} disabled={busy}
        aria-label={t('chat.knowledge.probeLabel')} onChange={event => { setFolder(event.target.value); setHits(null) }}>
        <option value="">{t('chat.knowledge.probeAll')}</option>
        {folders.map(f => <option key={f.id} value={f.id}>{f.anzeige || f.name}</option>)}
      </select>}
      <form
        className="kn-probe"
        onSubmit={(e) => {
          e.preventDefault()
          void run()
        }}
      >
        <input
          id={id}
          className="input kn-probe__input"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder={t('chat.knowledge.probePlaceholder')}
          aria-describedby={`${id}-h`}
          maxLength={2000}
        />
        <button type="submit" className="btn btn--secondary" disabled={!q.trim() || busy}>
          {busy ? <Spinner size={14} /> : <Search width={15} height={15} strokeWidth={1.75} aria-hidden />}
          {t('common.action.search')}
        </button>
      </form>
      {error && <ErrorNote>{error}</ErrorNote>}
      <p className="sr-only" role="status">
        {hits == null ? '' : hits.length ? t('chat.knowledge.probeFound', { count: hits.length }) : t('chat.knowledge.probeNone')}
      </p>
      {hits && hits.length === 0 && <p className="kn-empty">{t('chat.knowledge.probeNone')}</p>}
      {hits && hits.length > 0 && (
        <ol className="msg-sources__list kn-probe__hits">
          {hits.map((p) => (
            <li key={p.n}>
              <button type="button" className="msg-source" onClick={() => setShown(p)}>
                <span className="msg-source__n">{p.n}</span>
                <span className="msg-source__text">
                  <span className="msg-source__name">
                    {p.rel}
                    {passagePlace(p) ? `, ${passagePlace(p)}` : ''}
                  </span>
                  <span className="msg-source__snippet">{p.text}</span>
                </span>
              </button>
            </li>
          ))}
        </ol>
      )}
      <PassageDialog passage={shown} onClose={() => setShown(null)} />
    </div>
  )
}

/** Pick a folder in your home folder or on another drive: the server lists subfolders (names only). */
export function FolderPicker({
  open,
  onClose,
  onAdded,
  shortcuts,
  choose,
}: {
  open: boolean
  onClose: () => void
  onAdded?: (f: KnowledgeFolder) => void
  shortcuts: { name: string; pfad: string }[]
  /** For another use than the knowledge: the folder is only chosen here, not shared. */
  choose?: { title: string; hint: string; action: (name: string) => string; onChosen: (folder: FolderListing) => void | Promise<void> }
}) {
  const t = useT()
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  const listRef = useRef<HTMLUListElement>(null)
  const [listing, setListing] = useState<FolderListing | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const ctrl = useRef<AbortController | null>(null)
  useToastHost(ref, open)

  const go = useCallback(async (pfad: string | null, focusList = false) => {
    ctrl.current?.abort()
    const c = new AbortController()
    ctrl.current = c
    setLoading(true)
    setError(null)
    try {
      const next = await api.browseFolders(pfad, c.signal)
      setListing(next)
      if (focusList) requestAnimationFrame(() => (listRef.current?.querySelector('button') as HTMLButtonElement | null)?.focus())
    } catch (err) {
      if (c.signal.aborted) return
      setError(errorText(err))
    } finally {
      if (!c.signal.aborted) setLoading(false)
    }
  }, [])

  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) {
      d.showModal()
      void go(null)
    }
    if (!open && d.open) d.close()
  }, [open, go])

  const drives = listing?.laufwerke?.filter((d) => !d.netz) ?? []
  const far = listing?.laufwerke?.filter((d) => d.netz).map((d) => d.name) ?? []
  const atHome = listing?.anzeige === '~'
  const blocked = listing?.waehlbar === false && listing.grund

  const add = async () => {
    if (!listing || adding) return
    setAdding(true)
    setError(null)
    try {
      if (choose) await choose.onChosen(listing)
      else onAdded?.(await api.addKnowledgeFolder(listing.pfad))
    } catch (err) {
      setError(errorText(err))
    } finally {
      setAdding(false)
    }
  }

  return (
    <dialog
      ref={ref}
      className="confirm fp-dialog"
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault()
        e.stopPropagation()
        onClose()
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') e.stopPropagation()
      }}
      onClick={(e) => {
        if (e.target === ref.current) onClose()
      }}
    >
      <div className="fp-dialog__box">
        <header className="ci-dialog__head">
          <h2 id={titleId} className="ci-dialog__title">
            {choose?.title ?? t('chat.knowledge.pickerTitle')}
          </h2>
          <IconButton label={t('common.action.close')} onClick={onClose}>
            <X width={18} height={18} aria-hidden />
          </IconButton>
        </header>
        {choose && <p className="fp-hint">{choose.hint}</p>}
        {shortcuts.length + drives.length > 0 && (
          <div className="fp-shortcuts" role="group" aria-label={t('chat.knowledge.shortcuts')}>
            {drives.length > 0 && (
              <button type="button" className={cx('chip', atHome && 'is-on')} aria-pressed={atHome} onClick={() => void go(null, true)}>
                {t('chat.knowledge.home')}
              </button>
            )}
            {shortcuts.map((s) => (
              <button
                key={s.pfad}
                type="button"
                className={cx('chip', listing?.pfad === s.pfad && 'is-on')}
                aria-pressed={listing?.pfad === s.pfad}
                onClick={() => void go(s.pfad, true)}>
                {s.name}
              </button>
            ))}
            {drives.map((d) => (
              <button
                key={d.pfad}
                type="button"
                className={cx('chip', listing?.pfad === d.pfad && 'is-on')}
                aria-pressed={listing?.pfad === d.pfad}
                aria-label={t('chat.knowledge.drive', { name: d.name })}
                onClick={() => void go(d.pfad, true)}>
                <HardDrive width={14} height={14} strokeWidth={1.75} aria-hidden /> {d.name}
              </button>
            ))}
          </div>
        )}
        <div className="fp-where">
          <IconButton
            label={t('chat.knowledge.parent')}
            size="sm"
            disabled={!listing?.eltern || loading}
            onClick={() => listing?.eltern && void go(listing.eltern, true)}
          >
            <ArrowUp width={16} height={16} strokeWidth={1.75} aria-hidden />
          </IconButton>
          <span className="fp-where__path" aria-live="polite">
            {listing?.anzeige ?? '~'}
          </span>
          {loading && <Spinner size={14} label={t('chat.knowledge.pickerLoading')} />}
        </div>
        <ul className="fp-list" ref={listRef} aria-label={t('chat.knowledge.listLabel', { name: listing?.name ?? t('chat.knowledge.homeFolder') })} aria-busy={loading}>
          {listing?.ordner.map((o) => (
            <li key={o.pfad}>
              <button type="button" className="fp-item" onClick={() => void go(o.pfad, true)}>
                <Folder width={16} height={16} strokeWidth={1.75} aria-hidden />
                <span className="fp-item__name">{o.name}</span>
                <ChevronRight width={15} height={15} strokeWidth={1.75} aria-hidden className="fp-item__chev" />
              </button>
            </li>
          ))}
          {listing && listing.ordner.length === 0 && <li className="fp-empty">{t('chat.knowledge.noSubfolders')}</li>}
          {listing && listing.mehr > 0 && <li className="fp-empty">{t('chat.knowledge.more', { count: listing.mehr })}</li>}
        </ul>
        {error && <ErrorNote>{error}</ErrorNote>}
        {(blocked || !choose) && <p className="ci-dialog__note">{blocked || t('chat.knowledge.readsHint')}</p>}
        {far.length > 0 && <p className="ci-dialog__note">{t('chat.knowledge.networkDrives', { count: far.length, names: far.join(', ') })}</p>}
        <div className="confirm__actions">
          <button type="button" className="btn btn--secondary" onClick={onClose}>
            {t('common.action.cancel')}
          </button>
          <button type="button" className="btn btn--primary" onClick={() => void add()} disabled={!listing?.waehlbar || adding || loading}>
            {adding && <Spinner size={14} />}
            {choose ? choose.action(listing?.waehlbar ? listing.name : '') : listing && listing.waehlbar ? t('chat.knowledge.shareNamed', { name: listing.name }) : t('chat.knowledge.shareThis')}
          </button>
        </div>
      </div>
    </dialog>
  )
}

/* ---------- viewer: the image's description ---------- */

export function ImageDescription({ img }: { img: StudioImage }) {
  const { status } = useStudio()
  const toast = useToast()
  const t = useT()
  const [busy, setBusy] = useState(false)
  /** Inline "Discard description?": there is no way back once it is gone. */
  const [asking, setAsking] = useState(false)
  const blockRef = useRef<HTMLDivElement>(null)
  const describe = status?.leerlauf?.beschreiben
  // after a discard the block changes: keep keyboard focus here, on the label
  const focusLabel = () =>
    requestAnimationFrame(() => blockRef.current?.querySelector<HTMLElement>('.viewer__label')?.focus({ preventScroll: true }))
  if (!img.beschreibung) {
    if (!describe?.available) return null
    return (
      <div className="viewer__block viewer__desc" ref={blockRef}>
        <span className="viewer__label" tabIndex={-1}>
          {t('chat.knowledge.description')}
        </span>
        <p className="viewer__desc-none">
          {describe.enabled ? t('chat.knowledge.descNoneWillWrite') : t('chat.knowledge.descNonePaused')}
        </p>
      </div>
    )
  }
  const forget = async () => {
    setBusy(true)
    try {
      await api.forgetDescription(img.id)
      setAsking(false)
      toast(t('chat.knowledge.descDiscarded'))
      focusLabel()
    } catch (err) {
      toast(errorText(err), 'error')
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="viewer__block viewer__desc" ref={blockRef}>
      <div className="viewer__label-row">
        <span className="viewer__label" tabIndex={-1}>
          {t('chat.knowledge.description')}
        </span>
        {/* only when Studio will actually write a new one (Describe images is on) */}
        {describe?.enabled &&
          (asking ? (
            <div
              className="cs-row__confirm"
              role="group"
              aria-label={t('chat.knowledge.descDiscardGroup')}
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  e.preventDefault()
                  e.stopPropagation()
                  setAsking(false)
                  focusLabel()
                }
              }}
            >
              <span className="cs-row__ask">{t('chat.knowledge.descDiscardAsk')}</span>
              <button
                type="button"
                className="btn btn--ghost btn--xs"
                autoFocus
                onClick={() => {
                  setAsking(false)
                  focusLabel()
                }}
              >
                {t('common.action.no')}
              </button>
              <button type="button" className="btn btn--danger btn--xs" disabled={busy} onClick={() => void forget()}>
                {busy && <Spinner size={12} />}
                {t('chat.knowledge.descYesDiscard')}
              </button>
            </div>
          ) : (
            <button
              type="button"
              className="link-btn link-btn--muted"
              title={t('chat.knowledge.descRewriteTitle')}
              onClick={() => setAsking(true)}
            >
              <RefreshCw width={12} height={12} aria-hidden />
              {t('chat.knowledge.descRewrite')}
            </button>
          ))}
      </div>
      <p className="viewer__desc-text">{img.beschreibung}</p>
      {!!img.tags?.length && (
        <ul className="viewer__tags" aria-label={t('chat.knowledge.tags')}>
          {img.tags.map((tag) => (
            <li key={tag} className="viewer__tag">
              {tag}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

