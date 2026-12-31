import { SecurityModes } from './SecurityModes'
import { SettingsNav } from './SettingsNav'
import { useCallback, useEffect, useId, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { Check, ChevronDown, Menu, Search } from 'lucide-react'
import type { Settings, SettingsPatch } from '../api/types'
import { glassOff, onTheme, safeColors, setGlassOff, setSafeColors, setTheme, themePreference, type Theme } from '../lib/theme'
import { api } from '../api/client'
import { videosApi } from '../api/videos'
import { errorText, useStudio } from '../state/studio'
import { DEFAULT_STEPS, IMAGE_MODEL, SIZES, decimal, engineName, imagesAndVideos, parseDate } from '../lib/format'
import { askNotifyPermission, notifyPermission, notifyProblem, useNotifyPrefs, type Permission } from '../lib/notify'
import { shellApp } from '../lib/shellApp'
import { ChatSettings, type SettingsTab } from './ChatSettings'
import { KnowledgeSection } from './Knowledge'
import { PlatformSection, SdCppEngineSection } from './PlatformInfo'
import { isMacUI } from '../lib/platform'
import { BackupSection } from './BackupSection'
import { ChatImportSection } from './ChatImportEntry'
import { LocalApiSection } from './LocalApiSection'
import { McpSection } from './McpSection'
import { UpdateSection } from './UpdateSection'
import { MoreSection } from './MoreSection'
import { KeyboardSection } from './KeyboardSection'
import { VoiceRow } from './VoiceRow'
import { ChatNotifyRow, ChatViewRows, MannerRow } from './ChatViewSettings'
import { filterSettings } from '../lib/settingsSearch'
import { PLACES, type Place } from '../lib/settingsPlaces'
import { inAddress } from '../lib/workspaceAddress'
import { showSettingsPlace } from '../state/more'
import { openModelsPage } from '../state/models'
import '../styles/settings.css'
import { ConfirmDialog, ErrorNote, IconButton, SETTINGS_EVENT, SETTINGS_FIND_EVENT, Segmented, Spinner, cx, afterwards, useAnnounce, useToast } from './ui'
import { adoptServerLang, dateFormat, getLang, setLang, t as translate, useLang, useT, type Lang } from '../i18n'

/**
 * Settings: what the owner may change (Qwen's idle time, the default format,
 * notifications, "Render later", the trash deadline, base instruction and personas).
 * The image engine's parameters stay fixed and are only shown. Every control saves at once.
 */
export function SettingsPage({
  active,
  showMenuButton,
  onOpenDrawer,
  drawerOpen,
}: {
  active: boolean
  showMenuButton: boolean
  onOpenDrawer: (e?: React.MouseEvent) => void
  drawerOpen?: boolean
}) {
  const { settings, reloadSettings, patchSettings, connection, status } = useStudio()
  const toast = useToast()
  const tr = useT()
  const [filter, setFilter] = useState('')
  const settingsBody = useRef<HTMLDivElement>(null)
  const [noMatch, setNoMatch] = useState(false)
  useEffect(() => {
    setNoMatch(!filterSettings(settingsBody.current, filter, otherWords(tr)))
    // the texts searched change with the language, the settings and the state of this computer
  }, [filter, settings, status, tr])
  const [loadFailed, setLoadFailed] = useState(false)
  const [saving, setSaving] = useState<string | null>(null)
  const [saved, setSaved] = useState<string | null>(null)
  const [error, setError] = useState<{ key: string; text: string } | null>(null)
  const [chatDialog, setChatDialog] = useState<{ open: boolean; tab: SettingsTab }>({ open: false, tab: 'personas' })
  const [trashAsk, setTrashAsk] = useState<{ days: number; older: { images: number; videos: number } | 'unknown' | null } | null>(null)
  const savedTimer = useRef<number | undefined>(undefined)
  const headingRef = useRef<HTMLHeadingElement>(null)

  // whoever sends a person here means one place, not what was searched for last time
  useEffect(() => {
    const on = () => setFilter('')
    const find = (e: Event) => {
      setFilter((e as CustomEvent<string>).detail)
      // after the heading, which takes the focus when the page opens
      afterwards(() => settingsBody.current?.querySelector<HTMLElement>('input[type=search]')?.focus())
    }
    window.addEventListener(SETTINGS_EVENT, on)
    window.addEventListener(SETTINGS_FIND_EVENT, find)
    return () => {
      window.removeEventListener(SETTINGS_EVENT, on)
      window.removeEventListener(SETTINGS_FIND_EVENT, find)
    }
  }, [])

  // the section in view stands in the address: a reload, Back or a bookmark comes to it again
  useEffect(() => {
    if (!active) return
    const open = () => {
      const place = PLACES.find((p) => location.hash === `#${p.id}`)
      if (place) showSettingsPlace(translate(place.title))
    }
    open()
    window.addEventListener('popstate', open)
    return () => window.removeEventListener('popstate', open)
  }, [active])
  const inView = useCallback((title: string) => {
    if (inAddress()) return
    // the first one is where the page starts anyway
    const at = PLACES.findIndex((p) => translate(p.title) === title)
    history.replaceState(history.state, '', location.pathname + location.search + (at > 0 ? `#${PLACES[at].id}` : ''))
  }, [])

  // fresh values whenever the page opens (another tab may have changed them)
  useEffect(() => {
    if (!active || connection === 'offline') return
    reloadSettings().then((s) => setLoadFailed(!s))
  }, [active, connection, reloadSettings])

  // the page took the main area: move focus to its heading, like a new page
  useEffect(() => {
    if (active) requestAnimationFrame(() => headingRef.current?.focus({ preventScroll: true }))
  }, [active])

  useEffect(() => () => window.clearTimeout(savedTimer.current), [])

  /** Save one setting; false when the server refused (the error shows at the row or in the dialog). */
  const save = async (key: string, patch: SettingsPatch): Promise<boolean> => {
    setSaving(key)
    setError(null)
    try {
      await patchSettings(patch)
      setSaved(key)
      window.clearTimeout(savedTimer.current)
      savedTimer.current = window.setTimeout(() => setSaved(null), 1800)
      return true
    } catch (err) {
      setError({ key, text: errorText(err) })
      return false
    } finally {
      setSaving(null)
    }
  }

  // the trash deadline takes things away: ask first and say how many go right away
  const askTrash = async (days: number | null) => {
    if (days == null) {
      await save('papierkorb', { papierkorb_tage: null })
      return
    }
    setTrashAsk({ days, older: null })
    try {
      const [images, { videos }] = await Promise.all([api.trash(), videosApi.trash()])
      const cutoff = Date.now() - days * 86400e3
      const old = (since: string | null | undefined) => {
        const at = parseDate(since)
        return at != null && at.getTime() < cutoff
      }
      const older = {
        images: images.filter((i) => old((i as { trashed_at?: string }).trashed_at)).length,
        videos: videos.filter((v) => old(v.deleted_at)).length,
      }
      setTrashAsk((a) => (a && a.days === days ? { ...a, older } : a))
    } catch {
      setTrashAsk((a) => (a && a.days === days ? { ...a, older: 'unknown' } : a))
    }
  }

  const older = trashAsk?.older
  const s = settings
  const row = (key: string) => ({
    busy: saving === key,
    saved: saved === key,
    error: error?.key === key ? error.text : null,
  })

  return (
    <main className="pane settings" aria-label={tr('shell.settings.title')} hidden={!active || undefined}>
      <header className="pane-head">
        {showMenuButton && (
          <IconButton
            label={tr('common.a11y.openSidebar')}
            onClick={onOpenDrawer}
            className="pane-head__menu"
            aria-expanded={drawerOpen}
            aria-controls="sidebar"
          >
            <Menu width={20} height={20} strokeWidth={1.75} aria-hidden />
          </IconButton>
        )}
        <h1 className="pane-head__title" ref={headingRef} tabIndex={-1}>
          {tr('shell.settings.title')}
        </h1>
      </header>
      <div className="settings__scroll settings__scroll--nav">
        <SettingsNav body={settingsBody} active={active} searching={!!filter.trim()} onView={inView} />
        <div className="settings__body" ref={settingsBody}>
          <div className="library-tools settings__find">
            <Search width={16} height={16} strokeWidth={1.75} aria-hidden />
            <input type="search" value={filter} onChange={e => setFilter(e.target.value)}
              placeholder={tr('look.settings.find')} aria-label={tr('look.settings.findLabel')} />
          </div>
          <div role="status" className={noMatch ? 'settings__none' : 'sr-only'}>
            {noMatch && <p>{tr('look.settings.none', { query: filter.trim() })}</p>}
          </div>
          {noMatch && <button type="button" className="btn btn--secondary btn--sm settings__clear" onClick={() => setFilter('')}>{tr('look.settings.clear')}</button>}
          <Group id="general" title={tr('look.settings.group.general')}>
            <LanguageSection />
            <AppearanceSection />
            <NotifySection />
            <KeyboardSection />
          </Group>
          {!s && !loadFailed && (
            <p className="settings__loading">
              <Spinner size={16} /> {tr('shell.settings.loading')}
            </p>
          )}
          {!s && loadFailed && (
            <ErrorNote onRetry={() => reloadSettings().then((x) => setLoadFailed(!x))}>
              {tr('shell.settings.loadFailed')}
            </ErrorNote>
          )}
          <Group id="chat" title={tr('look.settings.group.chat')} hidden={!s}>
            {s && (
              <>
              <Section title={tr('look.settings.answers')}>
                <MannerRow settings={s} save={save} row={row} />
                <ActionRow
                  label={tr('shell.settings.chat.baseInstruction')}
                  hint={tr('shell.settings.chat.baseHint')}
                  action={tr('shell.settings.chat.edit')}
                  onClick={() => setChatDialog({ open: true, tab: 'grundanweisung' })}
                />
                <ActionRow
                  label={tr('shell.settings.chat.personas')}
                  hint={tr('shell.settings.chat.personasHint')}
                  action={tr('shell.settings.chat.open')}
                  onClick={() => setChatDialog({ open: true, tab: 'personas' })}
                />
                <ToggleRow
                  label={tr('shell.settings.chat.imagesInChat')}
                  hint={tr('shell.settings.chat.imagesHint')}
                  checked={s.bilder_im_chat}
                  onChange={(v) => save('chatbilder', { bilder_im_chat: v })}
                  {...row('chatbilder')}
                />
              </Section>
              <Section title={tr('look.settings.helpers')}>
                <ChatViewRows settings={s} save={save} row={row} />
                <ToggleRow
                  label={tr('sources.settings.suggest')}
                  hint={tr('sources.settings.suggestHint')}
                  checked={s.suggest_notes ?? true}
                  onChange={(v) => save('suggest_notes', { suggest_notes: v })}
                  {...row('suggest_notes')}
                />
                <VoiceRow />
              </Section>
              <KnowledgeSection settings={s} save={save} row={row} />
              </>
            )}
          </Group>
          <Group id="models" title={tr('look.settings.group.models')}>
            <Section title={tr('models.settings.title')}>
              <ActionRow
                label={tr('models.settings.row')}
                hint={
                  status?.models?.drive_missing
                    ? tr('backup.drive.text', { path: status.models.drive_missing })
                    : status?.models && !status.models.active_chat && status.models.needs_setup
                    ? tr('models.settings.hintNone')
                    : tr('models.settings.hint', { name: status?.llm.model ?? '–' })
                }
                action={tr('models.settings.open')}
                onClick={openModelsPage}
              />
            </Section>
            {s && (
              <Section title={tr('shell.settings.image.title')}>
                <SelectRow
                  label={tr('shell.settings.image.defaultFormat')}
                  hint={tr('shell.settings.image.defaultFormatHint')}
                  value={s.standardformat}
                  options={SIZES.filter((x) => s.auswahl.standardformat.includes(x.key)).map((x) => ({
                    value: x.key,
                    label: `${x.label} · ${x.w} × ${x.h}`,
                  }))}
                  onChange={(v) => save('format', { standardformat: v })}
                  {...row('format')}
                />
              </Section>
            )}
            {/* Windows/Linux: what runs here and why the rest does not (never on the Mac) */}
            {!isMacUI(status) && <PlatformSection status={status} active={active} />}
          </Group>
          <Group id="data" title={tr('look.settings.group.data')}>
            {status?.protection?.switchable ? <SecurityModes state={status.protection} /> : status && !status.enterprise && (
              <Section title={tr('models.workspace.securityTitle')}>
                <p className="set-sec__intro">{tr('look.settings.modesOnlyApp')}</p>
              </Section>
            )}
            {/* these need the server, not the settings file: shown even if settings did not load */}
            {connection !== 'offline' && <BackupSection active={active} />}
            {connection !== 'offline' && <ChatImportSection />}
            {s && (
              <Section title={tr('shell.settings.trash.title')}>
                <SelectRow
                  label={tr('shell.settings.trash.deleteForGood')}
                  hint={tr('shell.settings.trash.hint')}
                  value={s.papierkorb_tage == null ? '' : String(s.papierkorb_tage)}
                  options={[
                    { value: '', label: tr('shell.settings.trash.never') },
                    ...s.auswahl.papierkorb_tage.map((d) => ({ value: String(d), label: tr('shell.settings.trash.afterDays', { count: d }) })),
                  ]}
                  onChange={(v) => askTrash(v === '' ? null : Number(v))}
                  {...row('papierkorb')}
                />
              </Section>
            )}
          </Group>
          <Group id="help" title={tr('look.settings.group.help')}>
            {connection !== 'offline' && <MoreSection save={save} row={row} />}
            {status?.enterprise ? (
              <Section title={tr('shell.settings.about.title')}>
                <div className="set-row">
                  <div className="set-row__text">
                    <span className="set-row__label">Cloudfree Studio {status.version}</span>
                    <p className="set-row__hint">
                      {tr(status.protection?.mode === 'offline' ? 'models.workspace.mode_offline' : 'models.workspace.enterprise')}. {tr('look.settings.noUpdates')}
                    </p>
                  </div>
                </div>
              </Section>
            ) :
              <UpdateSection active={active} version={status?.version} applyState={status?.update?.apply} os={status?.features?.platform.os} />}
          </Group>
          <Group id="expert" title={tr('look.settings.group.expert')} note={tr('look.settings.group.expertNote')} folded searching={!!filter.trim()}>
            {s && (
              <>
              <Section title={tr('shell.settings.qwen.title')}>
                <SelectRow
                  label={tr('shell.settings.qwen.unloadAfter')}
                  hint={tr('shell.settings.qwen.unloadHint')}
                  value={s.leerlauf_minuten == null ? '' : String(s.leerlauf_minuten)}
                  options={[
                    { value: '', label: tr('shell.settings.defaultValue', { value: minutesText(s.leerlauf_standard) }) },
                    ...s.auswahl.leerlauf_minuten.map((m) => ({ value: String(m), label: m === 0 ? tr('shell.settings.qwen.neverAuto') : minutesText(m) })),
                  ]}
                  onChange={(v) => save('leerlauf', { leerlauf_minuten: v === '' ? null : Number(v) })}
                  {...row('leerlauf')}
                />
              </Section>
              <Section title={tr('shell.settings.later.title')}>
                <SelectRow
                  label={tr('shell.settings.later.nightFrom')}
                  hint={tr('shell.settings.later.nightHint')}
                  value={s.nacht_ab == null ? '' : String(s.nacht_ab)}
                  options={[
                    { value: '', label: tr('shell.settings.defaultValue', { value: hourText(s.standard.nacht_ab) }) },
                    ...s.auswahl.nacht_ab.map((h) => ({ value: String(h), label: hourText(h) })),
                  ]}
                  onChange={(v) => save('nacht', { nacht_ab: v === '' ? null : Number(v) })}
                  {...row('nacht')}
                />
                <SelectRow
                  label={tr('shell.settings.later.cooldown')}
                  hint={tr('shell.settings.later.cooldownHint')}
                  value={s.abkuehlen_minuten == null ? '' : String(s.abkuehlen_minuten)}
                  options={[
                    { value: '', label: tr('shell.settings.defaultValue', { value: tr('common.unit.minutes', { n: decimalMax1(s.standard.abkuehlen_minuten) }) }) },
                    ...s.auswahl.abkuehlen_minuten.map((m) => ({ value: String(m), label: m === 0 ? tr('shell.settings.later.none') : tr('common.unit.minutes', { n: m }) })),
                  ]}
                  onChange={(v) => save('abkuehlen', { abkuehlen_minuten: v === '' ? null : Number(v) })}
                  {...row('abkuehlen')}
                />
              </Section>
              </>
            )}
            {connection !== 'offline' && <McpSection active={active} blocked={status?.enterprise ? (status.protection?.mode === 'offline' ? 'offline' : 'enterprise') : undefined} />}
            {connection !== 'offline' && <LocalApiSection active={active} blocked={status?.enterprise ? (status.protection?.mode === 'offline' ? 'offline' : 'enterprise') : undefined} />}
            {s && (
              <>
              {status?.engine?.id === 'sdcpp' ? (
                <SdCppEngineSection
                  status={status}
                  engineLabel={engineName(status.engine)}
                  version={status.engine.version ?? null}
                  ready={status.engine.ready ?? null}
                  active={active}
                />
              ) : (
                <EngineSection settings={s} engineLabel={engineName(status?.engine)} version={status?.engine?.version ?? null} ready={status?.engine?.ready ?? null} />
              )}
              </>
            )}
          </Group>
        </div>
      </div>

      <ChatSettings
        open={chatDialog.open}
        tab={chatDialog.tab}
        onTab={(tab) => setChatDialog((d) => ({ ...d, tab }))}
        onClose={() => setChatDialog((d) => ({ ...d, open: false }))}
        onPersonasChanged={() => undefined}
      />
      <ConfirmDialog
        open={!!trashAsk}
        title={trashAsk ? tr('shell.settings.trash.confirmTitle', { count: trashAsk.days }) : ''}
        confirmLabel={tr('shell.settings.trash.confirmLabel')}
        cancelLabel={tr('common.action.cancel')}
        danger
        busy={saving === 'papierkorb'}
        error={error?.key === 'papierkorb' ? error.text : null}
        onCancel={() => setTrashAsk(null)}
        onConfirm={async () => {
          if (!trashAsk) return
          // not saved: the dialog stays open and shows the error
          if (!(await save('papierkorb', { papierkorb_tage: trashAsk.days }))) return
          setTrashAsk(null)
          toast(tr('shell.settings.trash.done', { count: trashAsk.days }))
        }}
      >
        <p>
          {trashAsk ? tr('shell.settings.trash.confirmBody', { count: trashAsk.days }) : ''}{' '}
          {!older || older === 'unknown'
            ? ''
            : older.images + older.videos
              ? tr('shell.settings.trash.olderGone', { count: older.images + older.videos, what: imagesAndVideos(older.images, older.videos) })
              : tr('shell.settings.trash.noneOlder')}
        </p>
      </ConfirmDialog>
    </main>
  )
}

/** What people type for a section or a row that is called something else ("microphone", "delete"). */
const otherWords = (tr: typeof translate): Record<string, string> => Object.fromEntries(
  (PLACES as readonly Place[]).flatMap(({ title, words, rows = [] }) => [{ label: title, words }, ...rows]).flatMap((x) => (x.words ? [[tr(x.label), tr(x.words)]] : [])),
)

/** What people look for together. The last group is folded: few need it, and it says so. */
function Group({ id, title, note, folded, searching, hidden, children }: {
  id: string
  title: string
  note?: string
  folded?: boolean
  /** A search opens the group, so what it finds can be seen. */
  searching?: boolean
  hidden?: boolean
  children: ReactNode
}) {
  const [open, setOpen] = useState(false)
  if (!folded)
    return (
      <div className="set-group" role="group" aria-labelledby={`set-group-${id}`} hidden={hidden || undefined}>
        <p className="set-group__title" id={`set-group-${id}`}>{title}</p>
        {children}
      </div>
    )
  return (
    <details className="set-group" open={open || searching} onToggle={(e) => { if (!searching) setOpen(e.currentTarget.open) }}>
      <summary>
        <span className="set-group__title">{title}</span>
        <span className="set-group__note">{note}</span>
      </summary>
      {children}
    </details>
  )
}

/**
 * Language / Sprache: always shown first and in both languages, so anyone finds it. The choice
 * applies at once in this browser (localStorage) and is saved on the server as `language`
 * (best effort: the Mac app and fresh browsers follow it; older servers ignore the key).
 */
function LanguageSection() {
  const { settings, patchSettings, connection } = useStudio()
  const lang = useLang()
  const tr = useT()
  const announce = useAnnounce()
  const id = useId()
  const [saved, setSaved] = useState(false)
  const serverLang = settings?.language

  // a browser without its own choice follows the Studio-wide language
  useEffect(() => {
    adoptServerLang(serverLang)
  }, [serverLang])

  const choose = (next: Lang) => {
    if (next === getLang()) return
    setLang(next)
    announce(translate('common.language.changed'))
    setSaved(false)
    if (connection === 'offline') return
    patchSettings({ language: next })
      .then(() => setSaved(true))
      .catch(() => {
        /* the choice still holds in this browser */
      })
  }

  return (
    <Section title={tr('common.language.title')}>
      <div className="set-row">
        <div className="set-row__text">
          <span className="set-row__label" id={`${id}-l`}>
            {tr('common.language.label')}
          </span>
          <p className="set-row__hint" id={`${id}-h`}>
            {tr('common.language.hint')}
          </p>
        </div>
        <div className="set-row__control">
          <RowState saved={saved} />
          <Segmented<Lang>
            name="language"
            label={tr('common.language.title')}
            value={lang}
            onChange={choose}
            options={[
              { value: 'en', label: <span lang="en">{tr('common.language.en')}</span> },
              { value: 'de', label: <span lang="de">{tr('common.language.de')}</span> },
            ]}
          />
        </div>
      </div>
    </Section>
  )
}

/** Light, dark or like the system: applies at once, and the workspace state keeps it on the server. */
function AppearanceSection() {
  const tr = useT()
  const theme = useSyncExternalStore(onTheme, themePreference)
  const solid = useSyncExternalStore(onTheme, glassOff)
  const colors = useSyncExternalStore(onTheme, safeColors)
  return (
    <Section title={tr('look.appearance.title')}>
      <SelectRow
        label={tr('look.appearance.label')}
        hint={tr('look.appearance.hint')}
        value={theme}
        options={(['light', 'dark', 'system'] as const).map((value) => ({ value, label: tr(`look.appearance.${value}`) }))}
        onChange={(value) => setTheme(value as Theme)}
      />
      <ToggleRow label={tr('look.appearance.solid')} hint={tr('look.appearance.solidHint')} checked={solid} onChange={setGlassOff} />
      <ToggleRow label={tr('appMore.colors.label')} hint={tr('appMore.colors.hint')} checked={colors} onChange={setSafeColors} />
    </Section>
  )
}

function minutesText(m: number) {
  if (m === 0) return translate('shell.settings.never')
  if (m >= 60 && m % 60 === 0) return translate('common.count.hours', { count: m / 60 })
  return translate('common.unit.minutes', { n: decimalMax1(m) })
}

/** "2.5" / "2,5", whole numbers without decimals. */
function decimalMax1(n: number): string {
  return Number.isInteger(n) ? String(n) : decimal(n)
}

/** An hour of the day as the language writes it: "10 PM" / "22 Uhr". */
function hourText(h: number): string {
  return dateFormat({ hour: 'numeric' }).format(new Date(2000, 0, 1, h))
}

export function Section({ title, children }: { title: string; children: ReactNode }) {
  const id = useId()
  return (
    <section className="set-sec" aria-labelledby={id}>
      <h2 className="set-sec__title" id={id}>
        {title}
      </h2>
      <div className="set-sec__rows">{children}</div>
    </section>
  )
}

export function RowState({ busy, saved, error }: { busy?: boolean; saved?: boolean; error?: string | null }) {
  const tr = useT()
  return (
    <>
      <span className={cx('set-row__state', (busy || saved) && 'is-on')} aria-hidden>
        {busy ? <Spinner size={13} /> : saved ? <Check width={14} height={14} strokeWidth={2} /> : null}
      </span>
      <span className="sr-only" role="status">
        {saved ? tr('common.state.saved') : ''}
      </span>
      {error && (
        <div className="set-row__error">
          <ErrorNote>{error}</ErrorNote>
        </div>
      )}
    </>
  )
}

export function ToggleRow({
  label,
  hint,
  checked,
  onChange,
  busy,
  saved,
  error,
}: {
  label: string
  hint: string
  checked: boolean
  onChange: (v: boolean) => void
  busy?: boolean
  saved?: boolean
  error?: string | null
}) {
  const id = useId()
  return (
    <div className="set-row">
      <div className="set-row__text">
        <span className="set-row__label" id={`${id}-l`}>
          {label}
        </span>
        <p className="set-row__hint" id={`${id}-h`}>
          {hint}
        </p>
      </div>
      <div className="set-row__control">
        <RowState busy={busy} saved={saved} />
        <Switch checked={checked} onChange={onChange} labelledBy={`${id}-l`} describedBy={`${id}-h`} disabled={busy} />
      </div>
      {error && <RowState error={error} />}
    </div>
  )
}

export function SelectRow({
  label,
  hint,
  value,
  options,
  onChange,
  busy,
  saved,
  error,
}: {
  label: string
  hint: string
  value: string
  options: { value: string; label: string }[]
  onChange: (value: string) => void
  busy?: boolean
  saved?: boolean
  error?: string | null
}) {
  const id = useId()
  return (
    <div className="set-row">
      <div className="set-row__text">
        <label className="set-row__label" htmlFor={id}>
          {label}
        </label>
        <p className="set-row__hint" id={`${id}-hint`}>
          {hint}
        </p>
      </div>
      <div className="set-row__control">
        <RowState busy={busy} saved={saved} />
        <span className="cs-select-wrap">
          <select
            id={id}
            className="input cs-select set-select"
            value={value}
            aria-describedby={`${id}-hint`}
            disabled={busy}
            onChange={(e) => onChange(e.target.value)}
          >
            {options.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
          <ChevronDown className="cs-select-wrap__chev" width={15} height={15} strokeWidth={1.75} aria-hidden />
        </span>
      </div>
      {error && <RowState error={error} />}
    </div>
  )
}

export function ActionRow({ label, hint, action, onClick }: { label: string; hint: string; action: string; onClick: () => void }) {
  const id = useId()
  return (
    <div className="set-row">
      <div className="set-row__text">
        <span className="set-row__label" id={id}>
          {label}
        </span>
        <p className="set-row__hint" id={`${id}-hint`}>
          {hint}
        </p>
      </div>
      <div className="set-row__control">
        <button type="button" className="btn btn--secondary btn--sm" aria-describedby={`${id} ${id}-hint`} onClick={onClick}>
          {action}
        </button>
      </div>
    </div>
  )
}

export function Switch({
  checked,
  onChange,
  labelledBy,
  describedBy,
  disabled,
}: {
  checked: boolean
  onChange: (v: boolean) => void
  labelledBy: string
  describedBy?: string
  disabled?: boolean
}) {
  return (
    <button
      type="button"
      role="switch"
      className="switch"
      aria-checked={checked}
      aria-labelledby={labelledBy}
      aria-describedby={describedBy}
      disabled={disabled}
      onClick={() => onChange(!checked)}
    >
      <span className="switch__thumb" aria-hidden />
    </button>
  )
}

/** Notifications belong to this browser (its permission, its localStorage), not to the server. */
function NotifySection() {
  const [prefs, setPrefs] = useNotifyPrefs()
  const [perm, setPerm] = useState<Permission>(notifyPermission)
  const [asking, setAsking] = useState(false)
  const toast = useToast()
  const tr = useT()
  const doneId = useId()
  const titleId = useId()

  // the owner may change the permission in the browser while the page is open
  useEffect(() => {
    const on = () => setPerm(notifyPermission())
    window.addEventListener('focus', on)
    return () => window.removeEventListener('focus', on)
  }, [])

  const toggleDone = async (on: boolean) => {
    if (!on) {
      setPrefs({ fertig: false })
      return
    }
    setAsking(true)
    const answer = await askNotifyPermission()
    setAsking(false)
    setPerm(answer)
    if (answer === 'granted') {
      setPrefs({ fertig: true })
      toast(translate('shell.settings.notify.on'))
    } else {
      setPrefs({ fertig: false })
    }
  }

  const blocked = perm === 'denied'
  const doneHint = tr(notifyProblem(perm) ?? 'shell.settings.notify.hint')
  if (perm === 'unsupported' && shellApp())
    return <Section title={tr('shell.settings.notify.title')}><p className="set-row__hint">{doneHint}</p></Section>
  return (
    <Section title={tr('shell.settings.notify.title')}>
      <div className="set-row">
        <div className="set-row__text">
          <span className="set-row__label" id={`${doneId}-l`}>
            {tr('shell.settings.notify.done')}
          </span>
          <p className={cx('set-row__hint', blocked && 'is-warn')} id={`${doneId}-h`}>
            {doneHint}
          </p>
          {prefs.fertig && perm === 'granted' && (
            <button
              type="button"
              className="link-btn set-row__link"
              onClick={() => {
                try {
                  const n = new Notification('Cloudfree Studio', { body: tr('shell.settings.notify.testBody'), tag: 'studio-probe' })
                  n.onclick = () => {
                    window.focus()
                    n.close()
                  }
                } catch {
                  toast(tr('shell.settings.notify.testFailed'), 'error')
                }
              }}
            >
              {tr('shell.settings.notify.test')}
            </button>
          )}
        </div>
        <div className="set-row__control">
          <span className={cx('set-row__state', asking && 'is-on')} aria-hidden>
            {asking ? <Spinner size={13} /> : null}
          </span>
          <Switch
            checked={prefs.fertig && perm === 'granted'}
            onChange={toggleDone}
            labelledBy={`${doneId}-l`}
            describedBy={`${doneId}-h`}
            disabled={perm === 'unsupported' || blocked || asking}
          />
        </div>
      </div>
      <ChatNotifyRow />
      <div className="set-row">
        <div className="set-row__text">
          <span className="set-row__label" id={`${titleId}-l`}>
            {tr('shell.settings.notify.tabTitle')}
          </span>
          <p className="set-row__hint" id={`${titleId}-h`}>
            {tr('shell.settings.notify.tabTitleHint')}
          </p>
        </div>
        <div className="set-row__control">
          <Switch checked={prefs.titel} onChange={(v) => setPrefs({ titel: v })} labelledBy={`${titleId}-l`} describedBy={`${titleId}-h`} />
        </div>
      </div>
    </Section>
  )
}

/** The image engine: shown, not settable (SPEC: fixed parameters keep times and results comparable). */
function EngineSection({
  settings,
  engineLabel,
  version,
  ready,
}: {
  settings: Settings
  engineLabel: string
  version: string | null
  ready: boolean | null
}) {
  const tr = useT()
  const w = settings.waerme
  const heat =
    w.quelle === 'gemessen' && w.dauer_s_pro_schritt && w.start_s_pro_schritt
      ? tr('shell.settings.engine.heatMeasured', { count: w.laeufe, start: decimal(w.start_s_pro_schritt), after: decimal(w.dauer_s_pro_schritt) })
      : tr('shell.settings.engine.heatGuide', { factor: decimal(w.faktor) })
  return (
    <section className="set-sec" aria-labelledby="set-engine">
      <h2 className="set-sec__title" id="set-engine">
        {tr('shell.settings.engine.title')}
      </h2>
      <p className="set-sec__intro">{tr('shell.settings.engine.intro')}</p>
      <dl className="set-facts">
        <div>
          <dt>{tr('shell.settings.engine.engine')}</dt>
          <dd>
            {engineLabel}
            {version ? ` ${version}` : ''}
            {ready === false ? ` · ${tr('shell.settings.engine.notReady')}` : ''}
          </dd>
        </div>
        <div>
          <dt>{tr('shell.settings.engine.model')}</dt>
          <dd>
            {IMAGE_MODEL} · {tr('common.unit.steps', { count: DEFAULT_STEPS })}
          </dd>
        </div>
        <div>
          <dt>{tr('shell.settings.engine.chip')}</dt>
          <dd>{heat}</dd>
        </div>
      </dl>
    </section>
  )
}
