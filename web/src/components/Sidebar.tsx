import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { CircleAlert, Clapperboard, Ellipsis, FolderInput, ImagePlus, Images, MessageSquare, Package, Pencil, Pin, PinOff, RotateCw, Save, Search, Settings, SquarePen, Star, Trash2, X } from 'lucide-react'
import type { ChatsApi } from '../state/chats'
import { errorText, useStudio } from '../state/studio'
import { CHAT_GROUP_IDS, chatDate, chatGroupId, chatGroupLabel, dateValue, integer, isActive, type GalleryFilter } from '../lib/format'
import { SideJobs } from './Jobs'
import { openModelsPage } from '../state/models'
import { Workspace } from './Workspace'
import { StatusRows } from './StatusRows'
import { VideoNav } from './VideoNav'
import { isWorking, useVideos, type VideoStart } from '../state/videos'
import { ChatImportLink } from './ChatImportEntry'
import { DeletedChats } from './DeletedChats'
import { api } from '../api/client'
import { SearchField, SearchResults, useChatSearch } from './ChatSearch'
import { StoryboardNav } from './BigIdeas'
import { ArchiveHead } from './Archive'
import { MoreChats, ShelfItems, UnseenDot } from './SidebarShelf'
import { NachtschichtNav } from './NightShift'
import { ProjektPicker, ProjektSwitch, useActiveProjekt } from './Projects'
import { Keys, useNameWithKeys } from './ShortcutKeys'
import type { ShortcutId } from '../lib/shortcuts'
import { BrandMark, ConfirmDialog, IconButton, cx, openPalette, openSettings, usePresence, useToast } from './ui'
import { useChatAction } from '../lib/chatView'
import { useT } from '../i18n'

export type Mode = 'chat' | 'bild' | 'video'

interface Props {
  mode: Mode
  /** The settings page fills the main area (the sidebar keeps the last mode). */
  settingsOpen?: boolean
  /** … and it is the Models page. */
  modelsOpen?: boolean
  chats: ChatsApi
  drawer: boolean
  /** The handles on the sidebar's edge (width, hide). They belong to its landmark. */
  edge?: React.ReactNode
  /** The phone shows the mode switch as a tab bar; the drawer leaves it out. */
  showSwitch: boolean
  /** The last mode change came from the keyboard (⌘1/⌘2): the thumb jumps instead of sliding. */
  instantSwitch: boolean
  onClose: () => void
  onMode: (m: Mode) => void
  onNewChat: () => void
  onSelectChat: (id: string) => void
  onNewImage: () => void
  /** Video mode: a new video, and the open one. */
  onNewVideo: (start?: VideoStart) => void
  videoId: string | null
  onOpenVideo: (id: string | null) => void
  filter: GalleryFilter
  onFilter: (f: GalleryFilter) => void
  /** "In Arbeit" row: show that job's tile in the feed. */
  onShowJob: (id: string) => void
  /** Storyboards (Image mode): the open one, and how to open one (null = new). */
  storyboardOpen?: boolean
  storyboardId?: string | null
  onOpenStoryboard?: (id: string | null) => void
  /** Night shift (Image mode): the open one, and how to open one (null = plan a new one). */
  nachtschichtOpen?: boolean
  nachtschichtId?: string | null
  onOpenNachtschicht?: (id: string | null) => void
}

export function Sidebar(props: Props) {
  const { mode, drawer, showSwitch, onClose, onMode, instantSwitch, settingsOpen, modelsOpen } = props
  const tr = useT()
  const named = useNameWithKeys()
  return (
    <nav id="sidebar" className="sidebar" aria-label={tr('shell.sidebar.label')} tabIndex={-1}>
      <div className="sidebar__top">
        <div className="brand">
          <BrandMark />
          <span className="brand__name">
            Cloudfree<span className="brand__suffix"> Studio</span>
          </span>
          {!drawer && (
            <IconButton label={named('shell.sidebar.palette', 'app.palette')} size="sm" onClick={openPalette} className="brand__palette">
              <Search width={15} height={15} strokeWidth={1.75} aria-hidden />
            </IconButton>
          )}
          <IconButton
            label={named('shell.sidebar.settings', 'app.settings')}
            size="sm"
            onClick={openSettings}
            className={cx('brand__settings', settingsOpen && !modelsOpen && 'is-on')}
            aria-current={settingsOpen && !modelsOpen ? 'page' : undefined}
          >
            <Settings width={15} height={15} strokeWidth={1.75} aria-hidden />
          </IconButton>
          {drawer && (
            <IconButton label={tr('shell.sidebar.close')} onClick={onClose} className="brand__close">
              <X width={18} height={18} aria-hidden />
            </IconButton>
          )}
        </div>
        {showSwitch && <ModeSwitch mode={mode} onMode={onMode} instant={instantSwitch} aside={settingsOpen} />}
        {/* videos belong to no project: a choice without effect would only confuse */}
        {mode !== 'video' && <ProjektSwitch />}
      </div>
      {mode === 'chat' ? <ChatNav {...props} /> : mode === 'video' ? (
        <VideoNav openId={settingsOpen ? null : props.videoId} aside={!!settingsOpen} onNew={props.onNewVideo} onOpen={props.onOpenVideo} />
      ) : <ImageNav {...props} />}
      <div className="sidebar__foot">
        <SystemStatus />
        <Workspace />
        <button className={cx('sys sys--button sys--nav', modelsOpen && 'is-on')} aria-current={modelsOpen ? 'page' : undefined} onClick={openModelsPage}>
          <Package width={16} height={16} strokeWidth={1.75} aria-hidden /><span>{tr('models.page.title')}</span>
        </button>
        <StatusRows mode={mode} />
      </div>
      {props.edge}
    </nav>
  )
}

/**
 * Chat | Image | Video, like the Chat/Code switch of the Claude desktop app. Links, so the URL,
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
  const tr = useT()
  const active = jobs.filter((j) => isActive(j.job))
  const clips = useVideos((s) => s.videos.filter(isWorking).length)
  const running = active.some((j) => j.job.state !== 'wartet')
  const named = useNameWithKeys()
  const item = (m: Mode, label: string, key: ShortcutId, icon: React.ReactNode, extra?: React.ReactNode) => (
    <a
      href={`/${m}`}
      className={cx('mode-switch__opt', mode === m && !aside && 'is-on')}
      aria-current={mode === m && !aside ? 'page' : undefined}
      title={named('shell.word.withKeys', key, { label })}
      onClick={(e) => {
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return
        e.preventDefault()
        onMode(m)
      }}
    >
      {/* a number of running jobs takes the place of the icon: beside it, three words do not fit */}
      {extra ?? icon}
      <span>{label}</span>
    </a>
  )
  return (
    <div
      className={cx('mode-switch', `mode-switch--${mode}`, aside && 'mode-switch--aside')}
      role="navigation"
      aria-label={tr('shell.app.modeNav')}
      data-instant={instant || undefined}
    >
      <span className="mode-switch__thumb" aria-hidden />
      {item('chat', tr('shell.word.chat'), 'app.chat',<MessageSquare width={16} height={16} strokeWidth={1.75} aria-hidden />)}
      {item(
        'bild',
        tr('shell.word.image'),
        'app.image',
        <ImagePlus width={16} height={16} strokeWidth={1.75} aria-hidden />,
        mode !== 'bild' && active.length > 0 ? (
          <span className={cx('mode-switch__badge', running && 'is-running')} aria-label={tr('shell.word.jobsActive', { count: active.length })}>
            {active.length}
          </span>
        ) : null,
      )}
      {item(
        'video',
        tr('video.word'),
        'app.video',
        <Clapperboard width={16} height={16} strokeWidth={1.75} aria-hidden />,
        mode !== 'video' && clips > 0 ? (
          <span className="mode-switch__badge is-running" aria-label={tr('video.working', { count: clips })}>{clips}</span>
        ) : null,
      )}
    </div>
  )
}

/** Rows of the chat list drawn at once. */
const CHATS_STEP = 200

function ChatNav({ chats, mode, onNewChat, onSelectChat, settingsOpen }: Props) {
  const toast = useToast()
  const tr = useT()
  const [menuFor, setMenuFor] = useState<string | null>(null)
  const [menuAt, setMenuAt] = useState<{ x: number; y: number } | null>(null)
  const [renaming, setRenaming] = useState<string | null>(null)
  const [deleting, setDeleting] = useState<string | null>(null)
  const [trashOpen, setTrashOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [moving, setMoving] = useState<string | null>(null)
  const deletingChat = chats.chats.find((c) => c.id === deleting)
  const movingChat = chats.chats.find((c) => c.id === moving)
  // the active project shows only its chats (the search still looks through all)
  const { projekt } = useActiveProjekt()
  const all = projekt ? chats.chats.filter((c) => c.projekt_id === projekt.id) : chats.chats
  const visible = all.filter((c) => !c.archived)
  /** The archived chats: closed, open where they stand (end of the list), or first (opened from the menu). */
  const [archive, setArchive] = useState<'end' | 'first' | null>(null)
  const search = useChatSearch(mode === 'chat')
  const resultsId = useId()

  // "Pinned" first, then the fixed order Today, Yesterday, This week, Older, newest first
  // inside each; a chat with a broken date lands in "Older" instead of opening a second group
  const byDate = (a: { updated_at: string }, b: { updated_at: string }) => dateValue(b.updated_at) - dateValue(a.updated_at)
  const saved = visible.filter((c) => !c.temporary)
  const pinned = saved.filter((c) => c.pinned).sort(byDate)
  const groups = [
    { id: 'temporary', label: tr('chatTools.temporary.group'), items: visible.filter((c) => c.temporary).sort(byDate) },
    { id: 'pinned', label: tr('shell.sidebar.pinned'), items: pinned },
    ...CHAT_GROUP_IDS.map((id) => ({
      id,
      label: chatGroupLabel(id),
      items: saved.filter((c) => !c.pinned && chatGroupId(c.updated_at) === id).sort(byDate),
    })),
  ].filter((g) => g.items.length > 0)
  // the archive ends the list; its rows are there only while it is open
  const shelf = all.filter((c) => c.archived).sort(byDate)
  const shelfGroup = { id: 'archived', label: tr('chatView.archive.title'), items: archive ? shelf : [] }
  if (archive === 'first') groups.unshift(shelfGroup)
  else if (shelf.length || archive) groups.push(shelfGroup)
  // thousands of chats: draw the first ones, and more when the end of the list comes near
  const [drawn, setDrawn] = useState(CHATS_STEP)
  const more = useRef<HTMLButtonElement>(null)
  // the open chat and the one the focus goes back to (unpinned, it may have moved far down) are always drawn
  const [wanted, setWanted] = useState<string | null>(null)
  const order = groups.flatMap((g) => g.items)
  const limit = Math.max(drawn, ...[chats.activeId, wanted].map((id) => order.findIndex((c) => c.id === id) + 1))
  let left = limit
  const drawnGroups = groups
    .map((g) => {
      const items = g.items.slice(0, left)
      left -= items.length
      return { ...g, items }
    })
    .filter((g) => g.items.length > 0 || (g.id === 'archived' && (archive === 'first' || order.length <= limit)))
  const hasMore = order.length > limit
  useEffect(() => {
    const el = more.current
    if (!hasMore || !el || typeof IntersectionObserver === 'undefined') return
    const io = new IntersectionObserver((entries) => {
      if (entries.at(-1)!.isIntersecting) setDrawn(limit + CHATS_STEP)
    }, { root: el.closest('.sidebar__list'), rootMargin: '800px 0px' })
    io.observe(el)
    return () => io.disconnect()
  }, [hasMore, limit])
  const listLabel = chats.chatsLoaded && visible.length === 0 ? 'chats-label' : undefined
  const showSearch = chats.chatsLoaded && chats.chats.length > 0

  // after a menu action the menu item is gone: focus goes back to the chat's row (⋯ or the link),
  // or to "New chat" when the row is gone too
  const focusChat = (id: string | null, part: 'link' | 'more' = 'more') => {
    setWanted(id)
    requestAnimationFrame(() => {
      const row = id ? document.querySelector(`.chat-item [href="/chat/${CSS.escape(encodeURIComponent(id))}"]`)?.closest('.chat-item') : null
      const el = row?.querySelector<HTMLElement>(part === 'link' ? '.chat-item__main' : '.chat-item__more')
      ;(el ?? document.querySelector<HTMLElement>('.new-chat'))?.focus()
    })
  }
  const showArchive = () => {
    search.setQuery('')
    setArchive('first')
    requestAnimationFrame(() => {
      const head = document.querySelector<HTMLElement>('.archive-head')
      head?.closest('.sidebar__list')?.scrollTo?.({ top: 0 })
      head?.focus()
    })
  }
  useChatAction((action) => {
    if (action.do === 'deleted') setTrashOpen(true)
    else if (action.do === 'archive') showArchive()
  })
  /** Who gets the focus once the question is gone: behind an open dialog the list takes none. */
  const afterDeleting = useRef<string | null | undefined>(undefined)
  useEffect(() => {
    if (deleting || afterDeleting.current === undefined) return
    focusChat(afterDeleting.current)
    afterDeleting.current = undefined
  }, [deleting])
  /** Undo of a deletion; if that does not work, the deleted chats open. */
  const bringBack = async (id: string) => {
    try {
      const gone = (await api.deletedChats()).find((c) => c.id === id)
      if (!gone) return setTrashOpen(true)
      const chat = await api.restoreChat(gone.key)
      await chats.restored(chat.id)
      onSelectChat(chat.id)
    } catch {
      setTrashOpen(true)
    }
  }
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
          <span>{tr('shell.word.newChat')}</span>
          <span className="new-chat__kbd" aria-hidden>
            <Keys id="app.newChat" />
          </span>
        </button>
      </div>

      <div className="side-tools">
        {showSearch && <SearchField search={search} resultsId={resultsId} />}
        {/* the date groups are h3 under this h2; visible only as the frame of the empty state */}
        <h2 className={cx('sidebar__label', (showSearch || !listLabel) && 'sr-only')} id="chats-label">
          {tr('shell.sidebar.chats')}
        </h2>
        {chats.chatsLoaded && (
          <MoreChats
            archived={shelf.length}
            onArchive={showArchive}
            onDeleted={() => setTrashOpen(true)}
          />
        )}
      </div>
      {search.active && showSearch ? (
        <div className="sidebar__list" role="group" aria-label={tr('shell.sidebar.searchResults')}>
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
              <span>{tr('shell.sidebar.chatsNotLoaded')}</span>
              <button type="button" className="link-btn" onClick={() => chats.reloadChats()}>
                <RotateCw width={13} height={13} aria-hidden /> {tr('shell.sidebar.retry')}
              </button>
            </div>
          )}
          {chats.chatsLoaded && visible.length === 0 && (
            <p className="sidebar__empty">
              {shelf.length
                ? tr('chatView.archive.allArchived')
                : projekt
                ? tr('shell.sidebar.emptyProject', { name: projekt.name })
                : tr('shell.sidebar.empty')}
            </p>
          )}
          {chats.chatsLoaded && chats.chats.length === 0 && <ChatImportLink />}
          <BrokenChats />
          {drawnGroups.map((g) => (
            <section key={g.id} className="chat-group" aria-label={g.label}>
              {g.id === 'archived'
                ? <ArchiveHead count={shelf.length} open={!!archive} onToggle={() => setArchive(archive ? null : 'end')} onChanged={() => void chats.reloadChats()} />
                : <h3 className="chat-group__label">{g.label}</h3>}
              <div role={g.items.length ? 'list' : undefined}>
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
                              toast(tr('shell.sidebar.renameFailed', { error: errorText(err) }), 'error')
                            }
                          }
                        }}
                      />
                    )
                  return (
                    <div
                      key={c.id}
                      role="listitem"
                      className={cx('chat-item', isOn && 'is-on', menuFor === c.id && 'has-menu')}
                      onContextMenu={(e) => {
                        e.preventDefault()
                        // the context-menu key carries no pointer position: open at the button
                        setMenuAt(e.clientX || e.clientY ? { x: e.clientX, y: e.clientY } : null)
                        setMenuFor(c.id)
                      }}
                    >
                      <a
                        href={`/chat/${encodeURIComponent(c.id)}`}
                        className="chat-item__main"
                        aria-current={isOn ? 'page' : undefined}
                        title={`${c.title || tr('shell.word.newChat')} · ${chatDate(c.updated_at)}`}
                        onClick={(e) => {
                          if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return
                          e.preventDefault()
                          onSelectChat(c.id)
                        }}
                      >
                        <span className={cx('chat-item__title', c.unseen && 'is-new')}>{c.title || tr('shell.word.newChat')}</span>
                        {c.unseen && <UnseenDot />}
                      </a>
                      <ChatMenu
                        open={menuFor === c.id}
                        at={menuFor === c.id ? menuAt : null}
                        onToggle={(o) => {
                          setMenuAt(null)
                          setMenuFor(o ? c.id : null)
                        }}
                        title={c.title}
                        pinned={!!c.pinned}
                        onKeep={
                          c.temporary
                            ? async () => {
                                setMenuFor(null)
                                try {
                                  await chats.keep(c.id)
                                  toast(tr('chatTools.temporary.kept'))
                                } catch (err) {
                                  toast(tr('chatTools.temporary.keepFailed', { error: errorText(err) }), 'error')
                                }
                                focusChat(c.id)
                              }
                            : undefined
                        }
                        onPin={async () => {
                          setMenuFor(null)
                          try {
                            await chats.setPinned(c.id, !c.pinned)
                          } catch (err) {
                            toast(tr(c.pinned ? 'shell.sidebar.unpinFailed' : 'shell.sidebar.pinFailed', { error: errorText(err) }), 'error')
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
                        extra={
                          <ShelfItems
                            chat={c}
                            openId={mode === 'chat' && !settingsOpen ? chats.activeId : undefined}
                            onDone={(gone) => {
                              setMenuFor(null)
                              focusChat(gone ? neighbour(c.id) : c.id)
                            }}
                          />
                        }
                      />
                    </div>
                  )
                })}
              </div>
            </section>
          ))}
          {hasMore && (
            <button type="button" ref={more} className="link-btn chat-more" onClick={() => setDrawn(limit + CHATS_STEP)}>
              {tr('shell.sidebar.more')}
            </button>
          )}
        </div>
      )}

      <ProjektPicker
        open={!!moving}
        title={tr('shell.sidebar.moveTitle', { title: movingChat?.title || tr('shell.word.newChat') })}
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
      <DeletedChats
        open={trashOpen}
        onClose={() => setTrashOpen(false)}
        onRestored={(id) => {
          setTrashOpen(false)
          void chats.restored(id).then(() => onSelectChat(id))
        }}
      />
      <ConfirmDialog
        open={!!deleting}
        title={deletingChat?.temporary ? tr('chatTools.temporary.deleteTitle') : tr('shell.sidebar.deleteTitle')}
        confirmLabel={tr('common.action.delete')}
        danger
        busy={busy}
        onCancel={() => {
          afterDeleting.current = deleting
          setDeleting(null)
        }}
        onConfirm={async () => {
          if (!deleting) return
          setBusy(true)
          afterDeleting.current = neighbour(deleting)
          try {
            await chats.remove(deleting)
            if (deletingChat?.temporary) toast(tr('chatTools.temporary.deleted'))
            else toast(tr('shell.sidebar.deleted'), 'neutral', { label: tr('common.action.undo'), onClick: () => void bringBack(deleting) })
          } catch (err) {
            afterDeleting.current = deleting
            toast(tr('shell.sidebar.deleteFailed', { error: errorText(err) }), 'error')
          } finally {
            setBusy(false)
            setDeleting(null)
          }
        }}
      >
        {tr(deletingChat?.temporary ? 'chatTools.temporary.deleteBody' : 'shell.sidebar.deleteBody', { title: deletingChat?.title || tr('shell.word.newChat') })}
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
  const tr = useT()
  // counts come from the server over the whole gallery (not only the loaded pages)
  const c = gallery.counts
  const counts: Record<GalleryFilter, number | null> = {
    alle: c?.alle ?? status?.images_total ?? null,
    favoriten: c?.favoriten ?? null,
    papierkorb: c?.papierkorb ?? null,
  }
  const icon = { width: 16, height: 16, strokeWidth: 1.75, 'aria-hidden': true } as const
  const views: { value: GalleryFilter; label: string; icon: React.ReactNode }[] = [
    { value: 'alle', label: tr('shell.view.alle'), icon: <Images {...icon} /> },
    { value: 'favoriten', label: tr('shell.view.favoriten'), icon: <Star {...icon} /> },
    { value: 'papierkorb', label: tr('shell.view.papierkorb'), icon: <Trash2 {...icon} /> },
  ]
  return (
    <>
      <div className="sidebar__action">
        <button type="button" className="new-chat" onClick={onNewImage}>
          <ImagePlus width={16} height={16} strokeWidth={1.75} aria-hidden className="new-chat__icon" />
          <span>{tr('shell.word.newImage')}</span>
        </button>
      </div>
      <div className="sidebar__list sidebar__list--image">
        <SideJobs onShow={onShowJob} />
        <section className="side-group" aria-labelledby="side-gallery">
          <h2 className="sidebar__label" id="side-gallery">
            {tr('shell.sidebar.gallery')}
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

const MENU_H = 230
const MENU_W = 240 // a little more than the longest label needs

function ChatMenu({
  open,
  at,
  onToggle,
  title,
  pinned,
  onKeep,
  onPin,
  onRename,
  onProject,
  onDelete,
  extra,
}: {
  open: boolean
  /** Where the pointer asked for the menu (right click); null: at the button. */
  at: { x: number; y: number } | null
  onToggle: (open: boolean) => void
  title: string
  pinned: boolean
  /** A temporary chat: it can be kept, and is neither pinned nor moved before. */
  onKeep?: () => void
  onPin: () => void
  onRename: () => void
  onProject: () => void
  onDelete: () => void
  /** More lines, above "Delete". */
  extra?: React.ReactNode
}) {
  const ref = useRef<HTMLDivElement>(null)
  const pop = useRef<HTMLDivElement>(null)
  const toggleRef = useRef(onToggle)
  toggleRef.current = onToggle
  const menuId = useId()
  const tr = useT()
  const menuLabel = tr('shell.sidebar.actionsFor', { title: title || tr('shell.word.newChat') })
  const { mounted, closing } = usePresence(open, 120)
  const [place, setPlace] = useState<{ top: number; left?: number; right?: number; up: boolean } | null>(null)

  // the menu lives in the top layer: no stacking context, no scroller clips it
  useLayoutEffect(() => {
    if (!open) return
    if (at) {
      const up = at.y + MENU_H > window.innerHeight - 8
      setPlace({ top: at.y, left: Math.max(8, Math.min(at.x, window.innerWidth - MENU_W - 8)), up })
      return
    }
    const btn = ref.current?.querySelector<HTMLElement>('.chat-item__more')
    if (!btn) return
    const r = btn.getBoundingClientRect()
    const up = r.bottom + 4 + MENU_H > window.innerHeight - 8
    setPlace({ top: up ? r.top - 4 : r.bottom + 4, right: Math.max(8, window.innerWidth - r.right), up })
  }, [open, at])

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
        label={menuLabel}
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
          aria-label={menuLabel}
          data-closing={closing || undefined}
          style={{
            left: place.left,
            right: place.right,
            ...(place.up ? { bottom: window.innerHeight - place.top } : { top: place.top }),
            transformOrigin: place.left === undefined ? undefined : place.up ? 'bottom left' : 'top left',
          }}
        >
          {onKeep ? (
            <button type="button" role="menuitem" tabIndex={-1} className="menu__item" onClick={onKeep}>
              <Save width={15} height={15} strokeWidth={1.75} aria-hidden /> {tr('chatTools.temporary.keep')}
            </button>
          ) : (
            <button type="button" role="menuitem" tabIndex={-1} className="menu__item" onClick={onPin}>
              {pinned ? (
                <PinOff width={15} height={15} strokeWidth={1.75} aria-hidden />
              ) : (
                <Pin width={15} height={15} strokeWidth={1.75} aria-hidden />
              )}{' '}
              {pinned ? tr('shell.sidebar.unpin') : tr('shell.sidebar.pin')}
            </button>
          )}
          <button type="button" role="menuitem" tabIndex={-1} className="menu__item" onClick={onRename}>
            <Pencil width={15} height={15} strokeWidth={1.75} aria-hidden /> {tr('common.action.rename')}
          </button>
          {!onKeep && (
            <button type="button" role="menuitem" tabIndex={-1} className="menu__item" onClick={onProject}>
              <FolderInput width={15} height={15} strokeWidth={1.75} aria-hidden /> {tr('shell.sidebar.toProject')}
            </button>
          )}
          {extra}
          <button type="button" role="menuitem" tabIndex={-1} className="menu__item menu__item--danger" onClick={onDelete}>
            <Trash2 width={15} height={15} strokeWidth={1.75} aria-hidden /> {tr('shell.sidebar.delete')}
          </button>
        </div>
      )}
    </div>
  )
}

function RenameRow({ initial, onDone }: { initial: string; onDone: (title: string | null, viaKey: boolean) => void }) {
  const [value, setValue] = useState(initial)
  const tr = useT()
  const ref = useRef<HTMLInputElement>(null)
  useEffect(() => {
    ref.current?.focus()
    ref.current?.select()
  }, [])
  return (
    <div role="listitem" className="chat-item is-renaming">
      <label className="sr-only" htmlFor="rename-input">
        {tr('shell.sidebar.newTitle')}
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
 * Chat files the server could not read: not hidden silently. A copy lies in the data folder's
 * broken-files folder (data/broken/chats/, or daten/defekt/chats/ in legacy installs), the original stays so a
 * repair by hand shows up again.
 */
function BrokenChats() {
  const { status } = useStudio()
  const tr = useT()
  const broken = status?.betrieb?.broken_chats ?? []
  if (broken.length === 0) return null
  const folder = copyFolder(broken)
  return (
    <p className="sidebar__broken" role="status">
      <CircleAlert width={14} height={14} strokeWidth={1.75} aria-hidden className="sidebar__broken-icon" />
      <span>
        {tr('shell.sidebar.broken', { count: broken.length })}{' '}
        {folder ? tr('shell.sidebar.brokenCopyIn', { folder }) : tr('shell.sidebar.brokenCopy')}
      </span>
    </p>
  )
}

/** The folder of the copies of broken chats ("data/broken/chats/", legacy "daten/defekt/chats/"), when all lie in one. */
function copyFolder(broken: { copy?: string | null }[]): string | null {
  const dirs = new Set(broken.map((b) => (b.copy && b.copy.includes('/') ? b.copy.slice(0, b.copy.lastIndexOf('/') + 1) : null)))
  if (dirs.size !== 1) return null
  return [...dirs][0]
}

/**
 * Only speaks when something is wrong with the server: offline or connecting. An image engine that is
 * not ready says so in its own row below, and in Image mode above the prompt field.
 */
function SystemStatus() {
  const { connection, status, retryConnection } = useStudio()
  const tr = useT()
  if (connection === 'offline')
    return (
      <div className="sys sys--err" role="status">
        <div className="sys__row">
          <span className="dot dot--err" aria-hidden />
          <span className="sys__name">{tr('shell.word.serverOffline')}</span>
        </div>
        <p className="sys__hint">{tr('shell.sidebar.offlineHint')}</p>
        <button type="button" className="link-btn" onClick={retryConnection}>
          <RotateCw width={13} height={13} aria-hidden /> {tr('shell.word.checkNow')}
        </button>
      </div>
    )
  if (!status)
    return (
      <div className="sys" role="status">
        <div className="sys__row">
          <span className="dot dot--idle" aria-hidden />
          <span className="sys__name">{tr('shell.sidebar.connecting')}</span>
        </div>
      </div>
    )
  return <span className="sr-only" role="status" />
}
