import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { Check, ChevronDown, Menu } from 'lucide-react'
import type { Settings, SettingsPatch } from '../api/types'
import { api } from '../api/client'
import { errorText, useStudio } from '../state/studio'
import { MODEL_LABEL, REFINE, SIZES, decimal, engineName, integer, parseDate, strengthText } from '../lib/format'
import { askNotifyPermission, notifyPermission, useNotifyPrefs, type Permission } from '../lib/notify'
import { ChatSettings, type SettingsTab } from './ChatSettings'
import { KnowledgeSection } from './Wissen'
import { ConfirmDialog, ErrorNote, IconButton, Spinner, cx, useToast } from './ui'

/**
 * Einstellungen: what the owner may change (Qwen's idle time, the default format,
 * notifications, "Später rechnen", the trash deadline, base instruction and personas).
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
  const [loadFailed, setLoadFailed] = useState(false)
  const [saving, setSaving] = useState<string | null>(null)
  const [saved, setSaved] = useState<string | null>(null)
  const [error, setError] = useState<{ key: string; text: string } | null>(null)
  const [chatDialog, setChatDialog] = useState<{ open: boolean; tab: SettingsTab }>({ open: false, tab: 'personas' })
  const [trashAsk, setTrashAsk] = useState<{ days: number; older: number | null } | null>(null)
  const savedTimer = useRef<number | undefined>(undefined)
  const headingRef = useRef<HTMLHeadingElement>(null)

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

  // the trash deadline deletes for good: ask first and say how many images go right away
  const askTrash = async (days: number | null) => {
    if (days == null) {
      await save('papierkorb', { papierkorb_tage: null })
      return
    }
    setTrashAsk({ days, older: null })
    try {
      const items = await api.trash()
      const cutoff = Date.now() - days * 86400e3
      const older = items.filter((i) => {
        const at = parseDate((i as { trashed_at?: string }).trashed_at)
        return at != null && at.getTime() < cutoff
      }).length
      setTrashAsk((a) => (a && a.days === days ? { ...a, older } : a))
    } catch {
      setTrashAsk((a) => (a && a.days === days ? { ...a, older: -1 } : a))
    }
  }

  const s = settings
  const row = (key: string) => ({
    busy: saving === key,
    saved: saved === key,
    error: error?.key === key ? error.text : null,
  })

  return (
    <main className="pane settings" aria-label="Einstellungen" hidden={!active || undefined}>
      <header className="pane-head">
        {showMenuButton && (
          <IconButton
            label="Seitenleiste öffnen"
            onClick={onOpenDrawer}
            className="pane-head__menu"
            aria-expanded={drawerOpen}
            aria-controls="sidebar"
          >
            <Menu width={20} height={20} strokeWidth={1.75} aria-hidden />
          </IconButton>
        )}
        <h1 className="pane-head__title" ref={headingRef} tabIndex={-1}>
          Einstellungen
        </h1>
      </header>
      <div className="settings__scroll">
        <div className="settings__body">
          {!s && !loadFailed && (
            <p className="settings__loading">
              <Spinner size={16} /> Einstellungen werden geladen …
            </p>
          )}
          {!s && loadFailed && (
            <ErrorNote onRetry={() => reloadSettings().then((x) => setLoadFailed(!x))}>
              Einstellungen nicht geladen. Cloudfree-Studio-Server nicht erreichbar.
            </ErrorNote>
          )}
          {s && (
            <>
              <Section title="Qwen">
                <SelectRow
                  label="Entladen nach"
                  hint="Nach so langer Pause gibt Qwen den Arbeitsspeicher frei und lädt bei der nächsten Nachricht neu, das dauert einige Sekunden."
                  value={s.leerlauf_minuten == null ? '' : String(s.leerlauf_minuten)}
                  options={[
                    { value: '', label: `Standard (${minutesText(s.leerlauf_standard)})` },
                    ...s.auswahl.leerlauf_minuten.map((m) => ({ value: String(m), label: m === 0 ? 'Nie automatisch' : minutesText(m) })),
                  ]}
                  onChange={(v) => save('leerlauf', { leerlauf_minuten: v === '' ? null : Number(v) })}
                  {...row('leerlauf')}
                />
              </Section>

              <Section title="Bild">
                <SelectRow
                  label="Standardformat"
                  hint="Gilt für „Neues Bild“ und den allerersten Entwurf. Im Eingabefeld wählst du es jederzeit um."
                  value={s.standardformat}
                  options={SIZES.filter((x) => s.auswahl.standardformat.includes(x.key)).map((x) => ({
                    value: x.key,
                    label: `${x.label} · ${x.w} × ${x.h}`,
                  }))}
                  onChange={(v) => save('format', { standardformat: v })}
                  {...row('format')}
                />
              </Section>

              <NotifySection />

              <Section title="Später rechnen">
                <SelectRow
                  label="Nachts ab"
                  hint="„Später rechnen · nachts“ startet ab dieser Uhrzeit, bis 7 Uhr morgens."
                  value={s.nacht_ab == null ? '' : String(s.nacht_ab)}
                  options={[
                    { value: '', label: `Standard (${s.standard.nacht_ab} Uhr)` },
                    ...s.auswahl.nacht_ab.map((h) => ({ value: String(h), label: `${h} Uhr` })),
                  ]}
                  onChange={(v) => save('nacht', { nacht_ab: v === '' ? null : Number(v) })}
                  {...row('nacht')}
                />
                <SelectRow
                  label="Abkühlpause"
                  hint="So lange wartet ein Auftrag für später nach dem letzten Render. Das lüfterlose Air rechnet kühl schneller."
                  value={s.abkuehlen_minuten == null ? '' : String(s.abkuehlen_minuten)}
                  options={[
                    { value: '', label: `Standard (${s.standard.abkuehlen_minuten.toLocaleString('de-DE', { maximumFractionDigits: 1 })} min)` },
                    ...s.auswahl.abkuehlen_minuten.map((m) => ({ value: String(m), label: m === 0 ? 'Keine' : `${m} min` })),
                  ]}
                  onChange={(v) => save('abkuehlen', { abkuehlen_minuten: v === '' ? null : Number(v) })}
                  {...row('abkuehlen')}
                />
              </Section>

              <Section title="Papierkorb">
                <SelectRow
                  label="Bilder endgültig löschen"
                  hint="Ohne Frist bleibt alles im Papierkorb, bis du es wiederherstellst. Mit Frist löscht Cloudfree Studio ältere Bilder endgültig, ohne Wiederherstellen."
                  value={s.papierkorb_tage == null ? '' : String(s.papierkorb_tage)}
                  options={[
                    { value: '', label: 'Nie (Standard)' },
                    ...s.auswahl.papierkorb_tage.map((d) => ({ value: String(d), label: `Nach ${d} Tagen` })),
                  ]}
                  onChange={(v) => askTrash(v === '' ? null : Number(v))}
                  {...row('papierkorb')}
                />
              </Section>

              <KnowledgeSection settings={s} save={save} row={row} />

              <Section title="Chat">
                <ToggleRow
                  label="Bilder im Chat"
                  hint="Bittest du Qwen im Chat um ein Bild, bestellt es selbst einen Entwurf. Die Karte zeigt erst den Auftrag, dann das Bild. Für den Render wird Qwen entladen und bei deiner nächsten Nachricht neu geladen. Ein Final gibt es nur, wenn du es an der Karte anforderst."
                  checked={s.bilder_im_chat}
                  onChange={(v) => save('chatbilder', { bilder_im_chat: v })}
                  {...row('chatbilder')}
                />
                <ActionRow
                  label="Grundanweisung"
                  hint="Steht vor jedem Chat: Datum, Sprache, wie Qwen antwortet."
                  action="Bearbeiten …"
                  onClick={() => setChatDialog({ open: true, tab: 'grundanweisung' })}
                />
                <ActionRow
                  label="Personas und Notizen"
                  hint="Profile mit eigener Anweisung und was Qwen über dich wissen darf."
                  action="Öffnen …"
                  onClick={() => setChatDialog({ open: true, tab: 'personas' })}
                />
              </Section>

              <EngineSection settings={s} engineLabel={engineName(status?.engine)} version={status?.engine?.version ?? null} ready={status?.engine?.ready ?? null} />
            </>
          )}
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
        title={trashAsk ? `Papierkorb nach ${trashAsk.days} Tagen leeren?` : ''}
        confirmLabel="Frist einschalten"
        cancelLabel="Abbrechen"
        danger
        busy={saving === 'papierkorb'}
        error={error?.key === 'papierkorb' ? error.text : null}
        onCancel={() => setTrashAsk(null)}
        onConfirm={async () => {
          if (!trashAsk) return
          // not saved: the dialog stays open and shows the error
          if (!(await save('papierkorb', { papierkorb_tage: trashAsk.days }))) return
          setTrashAsk(null)
          toast(`Papierkorb: Bilder werden nach ${trashAsk.days} Tagen endgültig gelöscht.`)
        }}
      >
        <p>
          Bilder, die länger als {trashAsk?.days} Tage im Papierkorb liegen, löscht Cloudfree Studio endgültig. Das lässt sich nicht
          rückgängig machen.{' '}
          {trashAsk?.older == null
            ? ''
            : trashAsk.older > 0
              ? `${integer(trashAsk.older)} ${trashAsk.older === 1 ? 'Bild liegt' : 'Bilder liegen'} schon so lange dort und ${trashAsk.older === 1 ? 'ist' : 'sind'} gleich weg.`
              : trashAsk.older === 0
                ? 'Gerade liegt kein Bild so lange dort.'
                : ''}
        </p>
      </ConfirmDialog>
    </main>
  )
}

function minutesText(m: number) {
  if (m === 0) return 'nie'
  if (m >= 60 && m % 60 === 0) return m === 60 ? '1 Stunde' : `${m / 60} Stunden`
  return `${m.toLocaleString('de-DE', { maximumFractionDigits: 1 })} min`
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
  return (
    <>
      <span className={cx('set-row__state', (busy || saved) && 'is-on')} aria-hidden>
        {busy ? <Spinner size={13} /> : saved ? <Check width={14} height={14} strokeWidth={2} /> : null}
      </span>
      <span className="sr-only" role="status">
        {saved ? 'Gespeichert' : ''}
      </span>
      {error && (
        <div className="set-row__error">
          <ErrorNote>{error}</ErrorNote>
        </div>
      )}
    </>
  )
}

function ToggleRow({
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

function SelectRow({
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

function ActionRow({ label, hint, action, onClick }: { label: string; hint: string; action: string; onClick: () => void }) {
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
      toast('Mitteilungen an. Cloudfree Studio meldet sich, wenn ein Bild fertig ist und du woanders bist.')
    } else {
      setPrefs({ fertig: false })
    }
  }

  const blocked = perm === 'denied'
  const doneHint =
    perm === 'unsupported'
      ? 'Dieser Browser kann keine Mitteilungen anzeigen.'
      : blocked
        ? 'Der Browser blockiert Mitteilungen für localhost. Erlaube sie in den Website-Einstellungen des Browsers, dann hier einschalten.'
        : 'Eine Mitteilung vom Mac, wenn ein Bild fertig ist oder fehlschlägt. Nur, wenn Cloudfree Studio gerade nicht vorn ist.'
  return (
    <Section title="Mitteilungen">
      <div className="set-row">
        <div className="set-row__text">
          <span className="set-row__label" id={`${doneId}-l`}>
            Mitteilung, wenn ein Bild fertig ist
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
                  const n = new Notification('Cloudfree Studio', { body: 'So sieht eine Mitteilung aus.', tag: 'studio-probe' })
                  n.onclick = () => {
                    window.focus()
                    n.close()
                  }
                } catch {
                  toast('Die Probe-Mitteilung ging nicht.', 'error')
                }
              }}
            >
              Probe senden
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
      <div className="set-row">
        <div className="set-row__text">
          <span className="set-row__label" id={`${titleId}-l`}>
            Fortschritt im Tab-Titel
          </span>
          <p className="set-row__hint" id={`${titleId}-h`}>
            „62 % · B-0004“ steht im Tab, so siehst du den Stand auch aus einem anderen Tab.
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
  const w = settings.waerme
  const heat =
    w.quelle === 'gemessen' && w.dauer_s_pro_schritt && w.start_s_pro_schritt
      ? `Am Anfang ${decimal(w.start_s_pro_schritt)} s pro Schritt, nach zwei Minuten Volllast ${decimal(w.dauer_s_pro_schritt)} s. Gelernt aus ${w.laeufe === 1 ? 'einem langen Lauf' : `${integer(w.laeufe)} langen Läufen`}; die Restzeit rechnet damit.`
      : `Noch kein langer Lauf gemessen. Bis dahin rechnet die Restzeit mit dem Laborwert: nach zwei Minuten etwa ${decimal(w.faktor)}× so lange pro Schritt.`
  return (
    <section className="set-sec" aria-labelledby="set-engine">
      <h2 className="set-sec__title" id="set-engine">
        Bild-Engine
      </h2>
      <p className="set-sec__intro">Fest eingestellt, damit Zeiten und Ergebnisse vergleichbar bleiben.</p>
      <dl className="set-facts">
        <div>
          <dt>Engine</dt>
          <dd>
            {engineLabel}
            {version ? ` ${version}` : ''}
            {ready === false ? ' · nicht bereit' : ''}
          </dd>
        </div>
        <div>
          <dt>Entwurf</dt>
          <dd>{MODEL_LABEL.entwurf} · 8 Schritte</dd>
        </div>
        <div>
          <dt>Final</dt>
          <dd>
            {MODEL_LABEL.final} · verfeinert {REFINE.steps} Schritte bei Stärke {strengthText(REFINE.strength)}, frei 40 Schritte
          </dd>
        </div>
        <div>
          <dt>Chip</dt>
          <dd>{heat}</dd>
        </div>
      </dl>
    </section>
  )
}
