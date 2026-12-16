import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { CircleAlert, Command, Ellipsis, FolderInput, ImagePlus, Images, MessageSquare, Pencil, Pin, PinOff, RotateCw, Settings, Sparkles, SquarePen, Star, Trash2, X, Zap } from 'lucide-react'
import type { ChatsApi } from '../state/chats'
import { errorText, useStudio } from '../state/studio'
import { CHAT_GROUPS, chatDate, chatGroup, dateValue, engineName, engineProblem, integer, isActive, type GalleryFilter } from '../lib/format'
import { SideJobs } from './Jobs'
import { EngineSettings } from './EngineSettings'
import { SecurityStatus } from './SecurityStatus'
import { SearchField, SearchResults, useChatSearch } from './ChatSearch'
import { BetriebRow } from './Betrieb'
import { StoryboardNav } from './Gross'
import { NachtschichtNav } from './Nachtschicht'
import { ProjektPicker, ProjektSwitch, useActiveProjekt } from './Projekte'
import { BrandMark, ConfirmDialog, IconButton, Kbd, MOD, cx, openEngineSettings, openPalette, openSettings, usePresence, useToast } from './ui'

export type Mode = 'chat' | 'bild'

interface Props {
  mode: Mode
  /** The settings page fills the main area (the sidebar keeps the last mode). */
  settingsOpen?: boolean
  chats: ChatsApi
  drawer: boolean
  /** The phone shows the mode switch as a tab bar; the drawer leaves it out. */
  showSwitch: boolean
  /** The last mode change came from the keyboard (⌘1/⌘2): the thumb jumps instead of sliding. */
  instantSwitch: boolean
  onClose: () => void
  onMode: (m: Mode) => void
  onNewChat: () => void
  onSelectChat: (id: string) => void
  onNewImage: () => void
  filter: GalleryFilter
  onFilter: (f: GalleryFilter) => void
  /** "In Arbeit" row: show that job's tile in the feed. */
  onShowJob: (id: string) => void
  /** Storyboards (Bild mode): the open one, and how to open one (null = new). */
  storyboardOpen?: boolean
  storyboardId?: string | null
  onOpenStoryboard?: (id: string | null) => void
  /** Night shift (Bild mode): the open one, and how to open one (null = plan a new one). */
  nachtschichtOpen?: boolean
  nachtschichtId?: string | null
  onOpenNachtschicht?: (id: string | null) => void
}

export function Sidebar(props: Props) {
  const { mode, drawer, showSwitch, onClose, onMode, instantSwitch, settingsOpen } = props
  return (
    <nav id="sidebar" className="sidebar" aria-label="Seitenleiste" tabIndex={-1}>
      <div className="sidebar__top">
        <div className="brand">
          <BrandMark />
          <span className="brand__name">
            Cloudfree<span className="brand__suffix"> Studio</span>
          </span>
          {!drawer && (
            <IconButton label={`Befehle und Suche (${MOD}K)`} size="sm" onClick={openPalette} className="brand__palette">
              <Command width={15} height={15} strokeWidth={1.75} aria-hidden />
            </IconButton>
          )}
          <IconButton
            label={`Einstellungen (${MOD},)`}
            size="sm"
            onClick={openSettings}
            className={cx('brand__settings', settingsOpen && 'is-on')}
            aria-current={settingsOpen ? 'page' : undefined}
          >
            <Settings width={15} height={15} strokeWidth={1.75} aria-hidden />
          </IconButton>
          {drawer && (
            <IconButton label="Seitenleiste schließen" onClick={onClose} className="brand__close">
              <X width={18} height={18} aria-hidden />
            </IconButton>
          )}
        </div>
        {showSwitch && <ModeSwitch mode={mode} onMode={onMode} instant={instantSwitch} aside={settingsOpen} />}
        <ProjektSwitch />
      </div>
      {mode === 'chat' ? <ChatNav {...props} /> : <ImageNav {...props} />}
      <div className="sidebar__foot">
        <SystemStatus mode={mode} />
        <EngineSettings />
        <BetriebRow />
        <SecurityStatus />
      </div>
    </nav>
  )
}

/**
 * Chat | Bild, like the Chat/Code switch of the Claude desktop app. Links, so the URL,
 * a middle click and the back button all behave; the thumb slides to the active side.
 */
export function ModeSwitch({
  mode,
  onMode,
  instant,
  aside,
}: {
  mode: Mode
  onMode: (m: Mode) => void
  instant?: boolean
  /** The settings page is open: the last mode stays marked, but dimmed and not as the current page. */
  aside?: boolean
}) {
  const { jobs } = useStudio()
  const active = jobs.filter((t) => isActive(t.job))
  const running = active.some((t) => t.job.state !== 'wartet')
  const item = (m: Mode, label: string, key: string, icon: React.ReactNode, extra?: React.ReactNode) => (
    <a
      href={m === 'chat' ? '/chat' : '/bild'}
      className={cx('mode-switch__opt', mode === m && !aside && 'is-on')}
      aria-current={mode === m && !aside ? 'page' : undefined}
      title={`${label} (${MOD}${key})`}
      onClick={(e) => {
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return
        e.preventDefault()
        onMode(m)
      }}
    >
      {icon}
      <span>{label}</span>
      {extra}
    </a>
  )
  return (
    <div
      className={cx('mode-switch', `mode-switch--${mode}`, aside && 'mode-switch--aside')}
      role="navigation"
      aria-label="Modus"
      data-instant={instant || undefined}
    >
      <span className="mode-switch__thumb" aria-hidden />
      {item('chat', 'Chat', '1', <MessageSquare width={16} height={16} strokeWidth={1.75} aria-hidden />)}
      {item(
        'bild',
        'Bild',
        '2',
        <ImagePlus width={16} height={16} strokeWidth={1.75} aria-hidden />,
        mode !== 'bild' && active.length > 0 ? (
          <span className={cx('mode-switch__badge', running && 'is-running')} aria-label={`${active.length} Aufträge aktiv`}>
            {active.length}
          </span>
        ) : null,
      )}
    </div>
  )
}

function ChatNav({ chats, mode, onNewChat, onSelectChat, settingsOpen }: Props) {
  const toast = useToast()
  const [menuFor, setMenuFor] = useState<string | null>(null)
  const [renaming, setRenaming] = useState<string | null>(null)
  const [deleting, setDeleting] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [moving, setMoving] = useState<string | null>(null)
  const deletingChat = chats.chats.find((c) => c.id === deleting)
  const movingChat = chats.chats.find((c) => c.id === moving)
  // the active project shows only its chats (the search still looks through all)
  const { projekt } = useActiveProjekt()
  const visible = projekt ? chats.chats.filter((c) => c.projekt_id === projekt.id) : chats.chats
  const search = useChatSearch(mode === 'chat')
  const resultsId = useId()

  // "Angeheftet" first, then the fixed order Heute, Gestern, Diese Woche, Älter, newest first
  // inside each; a chat with a broken date lands in "Älter" instead of opening a second group
  const byDate = (a: { updated_at: string }, b: { updated_at: string }) => dateValue(b.updated_at) - dateValue(a.updated_at)
  const pinned = visible.filter((c) => c.pinned).sort(byDate)
  const groups = [
    { label: 'Angeheftet', items: pinned },
    ...CHAT_GROUPS.map((label) => ({
      label,
      items: visible.filter((c) => !c.pinned && chatGroup(c.updated_at) === label).sort(byDate),
    })),
  ].filter((g) => g.items.length > 0)
  const listLabel = chats.chatsLoaded && visible.length === 0 ? 'chats-label' : undefined
  const showSearch = chats.chatsLoaded && chats.chats.length > 0

  // after a menu action the menu item is gone: focus goes back to the chat's row (⋯ or the link),
  // or to "Neuer Chat" when the row is gone too
  const focusChat = (id: string | null, part: 'link' | 'more' = 'more') =>
    requestAnimationFrame(() => {
      const row = id ? document.querySelector(`.chat-item [href="/chat/${CSS.escape(encodeURIComponent(id))}"]`)?.closest('.chat-item') : null
      const el = row?.querySelector<HTMLElement>(part === 'link' ? '.chat-item__main' : '.chat-item__more')
      ;(el ?? document.querySelector<HTMLElement>('.new-chat'))?.focus()
    })
  /** The chat that takes the place of a deleted one: the next in the list, else the one before. */
  const neighbour = (id: string) => {
    const order = groups.flatMap((g) => g.items)
    const i = order.findIndex((c) => c.id === id)
    return i < 0 ? null : (order[i + 1] ?? order[i - 1] ?? null)?.id ?? null
  }

  return (
    <>
      <div className="sidebar__action">
        <button type="button" className="new-chat" onClick={onNewChat}>
          <SquarePen width={16} height={16} strokeWidth={1.75} aria-hidden className="new-chat__icon" />
          <span>Neuer Chat</span>
          <span className="new-chat__kbd" aria-hidden>
            <Kbd>{MOD}</Kbd>
            <Kbd>⇧</Kbd>
            <Kbd>O</Kbd>
          </span>
        </button>
      </div>

      {showSearch && <SearchField search={search} resultsId={resultsId} />}

      {/* the date groups are h3 under this h2; visible only as the frame of the empty state */}
      <h2 className={cx('sidebar__label', !listLabel && 'sr-only')} id="chats-label">
        Chats
      </h2>
      {search.active && showSearch ? (
        <div className="sidebar__list" role="group" aria-label="Suchergebnisse">
          <SearchResults search={search} id={resultsId} activeId={mode === 'chat' && !settingsOpen ? chats.activeId : null} onOpen={onSelectChat} />
        </div>
      ) : (
        <div className="sidebar__list" role="group" aria-labelledby="chats-label">
          {!chats.chatsLoaded && !chats.chatsError && (
            <div aria-hidden>
              {[0, 1, 2, 3, 4].map((i) => (
                <div key={i} className="chat-item chat-item--sk">
                  <div className="sk sk--line" style={{ width: `${78 - i * 11}%` }} />
                </div>
              ))}
            </div>
          )}
          {chats.chatsError && !chats.chatsLoaded && (
            <div className="sidebar__error">
              <span>Chats nicht geladen.</span>
              <button type="button" className="link-btn" onClick={() => chats.reloadChats()}>
                <RotateCw width={13} height={13} aria-hidden /> Erneut
              </button>
            </div>
          )}
          {chats.chatsLoaded && visible.length === 0 && (
            <p className="sidebar__empty">
              {projekt
                ? `Noch keine Chats in „${projekt.name}“. Ein neuer Chat gehört automatisch dazu, und Qwen kennt den Projektkontext.`
                : 'Noch keine Chats. Deine Unterhaltungen erscheinen hier.'}
            </p>
          )}
          <BrokenChats />
          {groups.map((g) => (
            <section key={g.label} className="chat-group" aria-label={g.label}>
              <h3 className="chat-group__label">{g.label}</h3>
              <div role="list">
                {g.items.map((c) => {
                  // on the settings page no chat is the current page
                  const isOn = mode === 'chat' && !settingsOpen && c.id === chats.activeId
                  if (renaming === c.id)
                    return (
                      <RenameRow
                        key={c.id}
                        initial={c.title}
                        onDone={async (title, viaKey) => {
                          setRenaming(null)
                          // Enter or Esc: back to the chat's link (a blur keeps focus where it went)
                          if (viaKey) focusChat(c.id, 'link')
                          if (title && title !== c.title) {
                            try {
                              await chats.rename(c.id, title)
                            } catch (err) {
                              toast(`Umbenennen fehlgeschlagen: ${errorText(err)}`, 'error')
                            }
                          }
                        }}
                      />
                    )
                  return (
                    <div key={c.id} role="listitem" className={cx('chat-item', isOn && 'is-on', menuFor === c.id && 'has-menu')}>
                      <a
                        href={`/chat/${encodeURIComponent(c.id)}`}
                        className="chat-item__main"
                        aria-current={isOn ? 'page' : undefined}
                        title={`${c.title || 'Neuer Chat'} · ${chatDate(c.updated_at)}`}
                        onClick={(e) => {
                          if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return
                          e.preventDefault()
                          onSelectChat(c.id)
                        }}
                      >
                        <span className="chat-item__title">{c.title || 'Neuer Chat'}</span>
                      </a>
                      <ChatMenu
                        open={menuFor === c.id}
                        onToggle={(o) => setMenuFor(o ? c.id : null)}
                        title={c.title}
                        pinned={!!c.pinned}
                        onPin={async () => {
                          setMenuFor(null)
                          try {
                            await chats.setPinned(c.id, !c.pinned)
                          } catch (err) {
                            toast(`${c.pinned ? 'Lösen' : 'Anheften'} fehlgeschlagen: ${errorText(err)}`, 'error')
                          }
                          focusChat(c.id)
                        }}
                        onRename={() => {
                          setMenuFor(null)
                          setRenaming(c.id)
                        }}
                        onProject={() => {
                          setMenuFor(null)
                          setMoving(c.id)
                        }}
                        onDelete={() => {
                          setMenuFor(null)
                          setDeleting(c.id)
                        }}
                      />
                    </div>
                  )
                })}
              </div>
            </section>
          ))}
        </div>
      )}

      <ProjektPicker
        open={!!moving}
        title={`„${movingChat?.title || 'Neuer Chat'}“ in ein Projekt`}
        current={movingChat?.projekt_id ?? null}
        chatIds={moving ? [moving] : []}
        onClose={() => {
          focusChat(moving)
          setMoving(null)
        }}
        onDone={(pid) => {
          if (moving) chats.setProjekt(moving, pid)
        }}
      />
      <ConfirmDialog
        open={!!deleting}
        title="Chat löschen?"
        confirmLabel="Löschen"
        danger
        busy={busy}
        onCancel={() => {
          focusChat(deleting)
          setDeleting(null)
        }}
        onConfirm={async () => {
          if (!deleting) return
          setBusy(true)
          const next = neighbour(deleting)
          try {
            await chats.remove(deleting)
            toast('Chat gelöscht. Eine Kopie liegt im Ordner daten/chats/papierkorb.')
            focusChat(next)
          } catch (err) {
            focusChat(deleting)
            toast(`Löschen fehlgeschlagen: ${errorText(err)}`, 'error')
          } finally {
            setBusy(false)
            setDeleting(null)
          }
        }}
      >
        „{deletingChat?.title || 'Neuer Chat'}“ verschwindet aus der Liste. Eine Kopie bleibt im Ordner daten/chats/papierkorb;
        wiederherstellen geht nur im Finder.
      </ConfirmDialog>
    </>
  )
}

function ImageNav({
  onNewImage,
  filter,
  onFilter,
  onShowJob,
  storyboardOpen,
  storyboardId,
  onOpenStoryboard,
  nachtschichtOpen,
  nachtschichtId,
  onOpenNachtschicht,
}: Props) {
  const { gallery, status } = useStudio()
  // counts come from the server over the whole gallery (not only the loaded pages)
  const c = gallery.counts
  const counts: Record<GalleryFilter, number | null> = {
    // drafts under their Final are no tiles in "Alle": count like the grid
    alle: c?.gestapelt ?? c?.alle ?? status?.images_total ?? null,
    entwurf: c?.entwurf ?? null,
    final: c?.final ?? null,
    favoriten: c?.favoriten ?? null,
    papierkorb: c?.papierkorb ?? null,
  }
  const icon = { width: 16, height: 16, strokeWidth: 1.75, 'aria-hidden': true } as const
  const views: { value: GalleryFilter; label: string; icon: React.ReactNode }[] = [
    { value: 'alle', label: 'Alle Bilder', icon: <Images {...icon} /> },
    { value: 'entwurf', label: 'Entwürfe', icon: <Zap {...icon} /> },
    { value: 'final', label: 'Finals', icon: <Sparkles {...icon} /> },
    { value: 'favoriten', label: 'Favoriten', icon: <Star {...icon} /> },
    { value: 'papierkorb', label: 'Papierkorb', icon: <Trash2 {...icon} /> },
  ]
  return (
    <>
      <div className="sidebar__action">
        <button type="button" className="new-chat" onClick={onNewImage}>
          <ImagePlus width={16} height={16} strokeWidth={1.75} aria-hidden className="new-chat__icon" />
          <span>Neues Bild</span>
        </button>
      </div>
      <div className="sidebar__list sidebar__list--image">
        <SideJobs onShow={onShowJob} />
        <section className="side-group" aria-labelledby="side-gallery">
          <h2 className="sidebar__label" id="side-gallery">
            Galerie
          </h2>
          <ul className="side-views">
            {views.map((v) => {
              const n = counts[v.value]
              return (
                <li key={v.value}>
                  <button
                    type="button"
                    className={cx('nav-item', filter === v.value && !storyboardOpen && !nachtschichtOpen && 'is-on')}
                    aria-pressed={filter === v.value && !storyboardOpen && !nachtschichtOpen}
                    onClick={() => onFilter(v.value)}
                  >
                    {v.icon}
                    <span>{v.label}</span>
                    {n != null && n > 0 && <span className="nav-item__count">{integer(n)}</span>}
                  </button>
                </li>
              )
            })}
          </ul>
        </section>
        {onOpenStoryboard && <StoryboardNav open={!!storyboardOpen} activeId={storyboardId ?? null} onOpen={onOpenStoryboard} />}
        {onOpenNachtschicht && (
          <NachtschichtNav open={!!nachtschichtOpen} activeId={nachtschichtId ?? null} onOpen={onOpenNachtschicht} />
        )}
      </div>
    </>
  )
}

const MENU_H = 160

function ChatMenu({
  open,
  onToggle,
  title,
  pinned,
  onPin,
  onRename,
  onProject,
  onDelete,
}: {
  open: boolean
  onToggle: (open: boolean) => void
  title: string
  pinned: boolean
  onPin: () => void
  onRename: () => void
  onProject: () => void
  onDelete: () => void
}) {
  const ref = useRef<HTMLDivElement>(null)
  const pop = useRef<HTMLDivElement>(null)
  const toggleRef = useRef(onToggle)
  toggleRef.current = onToggle
  const menuId = useId()
  const { mounted, closing } = usePresence(open, 120)
  const [place, setPlace] = useState<{ top: number; right: number; up: boolean } | null>(null)

  // the menu lives in the top layer: no stacking context, no scroller clips it
  useLayoutEffect(() => {
    if (!open) return
    const btn = ref.current?.querySelector<HTMLElement>('.chat-item__more')
    if (!btn) return
    const r = btn.getBoundingClientRect()
    const up = r.bottom + 4 + MENU_H > window.innerHeight - 8
    setPlace({ top: up ? r.top - 4 : r.bottom + 4, right: Math.max(8, window.innerWidth - r.right), up })
  }, [open])

  useLayoutEffect(() => {
    const el = pop.current
    if (!el || !mounted || !place) return
    try {
      if (!el.matches(':popover-open')) el.showPopover()
    } catch {
      /* no popover API: the menu still renders fixed */
    }
  }, [mounted, place])

  useEffect(() => {
    if (!open) return
    const onToggle = (o: boolean) => toggleRef.current(o)
    requestAnimationFrame(() => pop.current?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus())
    const onDown = (e: PointerEvent) => {
      if (!ref.current?.contains(e.target as Node)) onToggle(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        onToggle(false)
        ref.current?.querySelector<HTMLButtonElement>('.chat-item__more')?.focus()
      }
      // Tab leaves the menu from its trigger (the browser moves on from there) and closes it
      if (e.key === 'Tab') {
        ref.current?.querySelector<HTMLButtonElement>('.chat-item__more')?.focus()
        onToggle(false)
        return
      }
      if (e.key === 'Home' || e.key === 'End') {
        const items = [...(pop.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') ?? [])]
        e.preventDefault()
        ;(e.key === 'Home' ? items[0] : items[items.length - 1])?.focus()
      }
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        const items = [...(pop.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') ?? [])]
        const i = items.indexOf(document.activeElement as HTMLButtonElement)
        const next = items[(i + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length]
        if (next) {
          e.preventDefault()
          next.focus()
        }
      }
    }
    const onScroll = () => onToggle(false)
    document.addEventListener('pointerdown', onDown)
    document.addEventListener('keydown', onKey, true)
    window.addEventListener('resize', onScroll)
    document.addEventListener('scroll', onScroll, true)
    return () => {
      document.removeEventListener('scroll', onScroll, true)
      document.removeEventListener('pointerdown', onDown)
      document.removeEventListener('keydown', onKey, true)
      window.removeEventListener('resize', onScroll)
    }
  }, [open])

  return (
    <div className="chat-item__menu" ref={ref}>
      <IconButton
        label={`Aktionen für „${title || 'Neuer Chat'}“`}
        size="sm"
        className="chat-item__more"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => onToggle(!open)}
      >
        <Ellipsis width={16} height={16} aria-hidden />
      </IconButton>
      {mounted && place && (
        <div
          ref={pop}
          popover="manual"
          id={menuId}
          className={cx('pop menu menu--float', place.up && 'menu--up')}
          role="menu"
          aria-label={`Aktionen für „${title || 'Neuer Chat'}“`}
          data-closing={closing || undefined}
          style={place.up ? { bottom: window.innerHeight - place.top, right: place.right } : { top: place.top, right: place.right }}
        >
          <button type="button" role="menuitem" tabIndex={-1} className="menu__item" onClick={onPin}>
            {pinned ? (
              <PinOff width={15} height={15} strokeWidth={1.75} aria-hidden />
            ) : (
              <Pin width={15} height={15} strokeWidth={1.75} aria-hidden />
            )}{' '}
            {pinned ? 'Nicht mehr anheften' : 'Anheften'}
          </button>
          <button type="button" role="menuitem" tabIndex={-1} className="menu__item" onClick={onRename}>
            <Pencil width={15} height={15} strokeWidth={1.75} aria-hidden /> Umbenennen
          </button>
          <button type="button" role="menuitem" tabIndex={-1} className="menu__item" onClick={onProject}>
            <FolderInput width={15} height={15} strokeWidth={1.75} aria-hidden /> In ein Projekt …
          </button>
          <button type="button" role="menuitem" tabIndex={-1} className="menu__item menu__item--danger" onClick={onDelete}>
            <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden /> Löschen …
          </button>
        </div>
      )}
    </div>
  )
}

function RenameRow({ initial, onDone }: { initial: string; onDone: (title: string | null, viaKey: boolean) => void }) {
  const [value, setValue] = useState(initial)
  const ref = useRef<HTMLInputElement>(null)
  useEffect(() => {
    ref.current?.focus()
    ref.current?.select()
  }, [])
  return (
    <div role="listitem" className="chat-item is-renaming">
      <label className="sr-only" htmlFor="rename-input">
        Neuer Titel
      </label>
      <input
        id="rename-input"
        ref={ref}
        className="rename-input"
        value={value}
        maxLength={80}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') onDone(value.trim(), true)
          if (e.key === 'Escape') {
            e.stopPropagation()
            onDone(null, true)
          }
        }}
        onBlur={() => onDone(value.trim(), false)}
      />
    </div>
  )
}

/**
 * Only speaks when something is wrong: offline, connecting, or (in Bild) the image engine not
 * ready. The engine problem is two lines at most and opens the engine popover with the full text;
 * in Chat it stays quiet, because the image engine does not block the chat.
 */
/**
 * Chat files the server could not read: not hidden silently. A copy lies in daten/defekt/chats/,
 * the original stays so a repair by hand shows up again.
 */
function BrokenChats() {
  const { status } = useStudio()
  const broken = status?.betrieb?.broken_chats ?? []
  if (broken.length === 0) return null
  return (
    <p className="sidebar__broken" role="status">
      <CircleAlert width={14} height={14} strokeWidth={1.75} aria-hidden className="sidebar__broken-icon" />
      <span>
        {broken.length === 1 ? 'Ein Chat ließ sich nicht lesen.' : `${broken.length} Chats ließen sich nicht lesen.`} Eine
        Kopie liegt in daten/defekt/chats/.
      </span>
    </p>
  )
}

function SystemStatus({ mode }: { mode: Mode }) {
  const { connection, status, retryConnection } = useStudio()
  if (connection === 'offline')
    return (
      <div className="sys sys--err" role="status">
        <div className="sys__row">
          <span className="dot dot--err" aria-hidden />
          <span className="sys__name">Cloudfree-Studio-Server nicht erreichbar</span>
        </div>
        <p className="sys__hint">Auf dem Mac im Projektordner ./start.sh ausführen. Cloudfree Studio verbindet sich dann von selbst.</p>
        <button type="button" className="link-btn" onClick={retryConnection}>
          <RotateCw width={13} height={13} aria-hidden /> Jetzt prüfen
        </button>
      </div>
    )
  const engine = status?.engine
  if (!status)
    return (
      <div className="sys" role="status">
        <div className="sys__row">
          <span className="dot dot--idle" aria-hidden />
          <span className="sys__name">Verbinde mit Cloudfree Studio …</span>
        </div>
      </div>
    )
  if (!engine || engine.ready || mode !== 'bild') return <span className="sr-only" role="status" />
  const problem = engineProblem(engine) ?? 'Aufträge warten, bis sie bereit ist.'
  return (
    <div role="status">
      <button type="button" className="sys sys--warn sys--button" onClick={openEngineSettings} title={problem}>
        <span className="sys__row">
          <span className="dot dot--warn" aria-hidden />
          <span className="sys__name">{engineName(engine)} nicht bereit</span>
        </span>
        <span className="sys__hint">{problem}</span>
      </button>
    </div>
  )
}
