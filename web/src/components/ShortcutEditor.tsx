import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { RotateCcw } from 'lucide-react'
import {
  SHORTCUTS, combosOf, keyNames, keyProblem, ownShortcuts, refused, resetShortcuts, setPlainKeys, setShortcut, shortcut, usedBy,
  type KeyProblem, type Shortcut, type ShortcutId, type ShortcutScope,
} from '../lib/shortcuts'
import { useT } from '../i18n'
import { Keys, useOwnShortcuts } from './ShortcutKeys'
import { useAnnounce, useToast } from './ui'
import './ShortcutEditor.css'

const SCOPES: readonly { scope: ShortcutScope; title: 'shell.keys.sec.everywhere' | 'shell.keys.sec.chat' | 'shell.keys.sec.image' | 'shell.keys.sec.viewer' | 'look.keys.title' }[] = [
  { scope: 'everywhere', title: 'shell.keys.sec.everywhere' },
  { scope: 'chat', title: 'shell.keys.sec.chat' },
  { scope: 'image', title: 'shell.keys.sec.image' },
  { scope: 'viewer', title: 'shell.keys.sec.viewer' },
  { scope: 'workspace', title: 'look.keys.title' },
]
const LIST = SHORTCUTS as readonly (Shortcut & { id: ShortcutId })[]

/** Own keys for every changeable shortcut. `recording` tells the dialog around it that Esc means "cancel" here. */
export function ShortcutEditor({ onRecording }: { onRecording?: (on: boolean) => void }) {
  const t = useT()
  const own = useOwnShortcuts()
  const toast = useToast()
  const announce = useAnnounce()
  const [recording, setRecording] = useState<ShortcutId | null>(null)
  /** What was pressed and cannot simply be saved, or what to know about what was saved. */
  const [note, setNote] = useState<{ id: ShortcutId; keys: string; problem: KeyProblem | null; other: ShortcutId | null } | null>(null)
  const root = useRef<HTMLDivElement>(null)
  const name = (id: ShortcutId) => t(LIST.find((s) => s.id === id)!.text)
  const text = (keys: string) => keyNames(keys).join(' ')

  const record = (id: ShortcutId | null) => {
    setRecording(id)
    onRecording?.(id !== null)
  }
  const back = (id: ShortcutId) =>
    requestAnimationFrame(() => root.current?.querySelector<HTMLElement>(`[data-change="${id}"]`)?.focus())
  const save = (id: ShortcutId, keys: string, problem: KeyProblem | null) => {
    setShortcut(id, keys)
    setNote(problem ? { id, keys, problem, other: null } : null)
    record(null)
    announce(t('appMore.keys.saved', { name: name(id), keys: text(keys) }))
    back(id)
  }

  const press = useEffectEvent((e: KeyboardEvent) => {
    const id = recording!
    if (e.key === 'Tab' && !e.metaKey && !e.ctrlKey && !e.altKey) return record(null)
    // the first listener of the window: nothing else in Studio may act on these keys
    e.preventDefault()
    e.stopImmediatePropagation()
    if (e.key === 'Escape' && !e.metaKey && !e.ctrlKey && !e.altKey && !e.shiftKey) {
      setNote(null)
      record(null)
      return back(id)
    }
    const keys = combosOf(e)[0]
    if (!keys || e.repeat) return
    const problem = keyProblem(id, keys)
    if (refused(problem)) return setNote({ id, keys, problem, other: null })
    const other = usedBy(id, keys)
    if (other) {
      record(null)
      return setNote({ id, keys, problem, other })
    }
    save(id, keys, problem)
  })
  useEffect(() => {
    if (!recording) return
    const listen = (e: KeyboardEvent) => press(e)
    window.addEventListener('keydown', listen, true)
    return () => window.removeEventListener('keydown', listen, true)
  }, [recording])
  useEffect(() => {
    if (note?.other) root.current?.querySelector<HTMLElement>('[data-take]')?.focus()
  }, [note])

  return (
    <div className="keys-edit" ref={root}>
      <div className="keys-edit__top">
        <p>{t('appMore.keys.editHint')}</p>
        <button
          type="button"
          className="btn btn--secondary btn--sm"
          disabled={!Object.keys(own.keys).length && own.plain}
          onClick={() => {
            const before = ownShortcuts()
            resetShortcuts()
            setNote(null)
            toast(t('appMore.keys.resetAllDone'), 'neutral', {
              label: t('common.action.undo'),
              onClick: () => {
                for (const [id, keys] of Object.entries(before.keys)) setShortcut(id as ShortcutId, keys)
                setPlainKeys(before.plain)
              },
            })
          }}
        >
          {t('appMore.keys.resetAll')}
        </button>
      </div>
      {!own.plain && <p className="keys-edit__off">{t('appMore.keys.plainOff')}</p>}
      {SCOPES.map(({ scope, title }) => {
        const rows = LIST.filter((s) => s.scope === scope)
        return rows.length > 0 && (
          <section key={scope} className="keys-sec">
            <h3 className="keys-sec__title">{t(title)}</h3>
            <ul className="keys-edit__list">
              {rows.map((s) => {
                const keys = own.keys[s.id] ?? s.keys
                const changed = own.keys[s.id] !== undefined
                const open = recording === s.id
                const about = note?.id === s.id ? note : null
                return (
                  <li key={s.id} className="keys-edit__row">
                    <span className="keys-edit__text">{t(s.text)}</span>
                    <span className="keys-edit__keys">
                      {open ? <span className="keys-edit__press" role="status">{t('appMore.keys.press')} {t('appMore.keys.pressHint')}</span>
                        : !keys ? t('appMore.keys.none')
                          : <>{shortcut(s.id) ? null : <span>{t('appMore.keys.off')}</span>}<Keys combo={keys} /></>}
                    </span>
                    <span className="keys-edit__actions">
                      <button type="button" className="btn btn--secondary btn--xs" data-change={s.id} aria-pressed={open}
                        aria-label={t('appMore.keys.changeFor', { name: t(s.text) })}
                        onClick={() => { setNote(null); record(open ? null : s.id) }}>
                        {t('appMore.keys.change')}
                      </button>
                      {keys && !open && (
                        <button type="button" className="btn btn--ghost btn--xs" aria-label={t('appMore.keys.removeFor', { name: t(s.text) })}
                          onClick={() => { setNote(null); setShortcut(s.id, ''); announce(t('appMore.keys.removed', { name: t(s.text) })); back(s.id) }}>
                          {t('appMore.keys.remove')}
                        </button>
                      )}
                      {changed && !open && (
                        <button type="button" className="btn btn--ghost btn--xs"
                          aria-label={t('appMore.keys.resetFor', { keys: text(s.keys), name: t(s.text) })}
                          onClick={() => {
                            const other = usedBy(s.id, s.keys)
                            if (other) return setNote({ id: s.id, keys: s.keys, problem: null, other })
                            setNote(null)
                            setShortcut(s.id, null)
                            back(s.id)
                          }}>
                          <RotateCcw size={13} aria-hidden /> {t('appMore.keys.reset')}
                        </button>
                      )}
                    </span>
                    {about && (
                      <div className="keys-edit__note" role="alert">
                        {about.other ? (
                          <>
                            <p>{t('appMore.keys.taken', { keys: text(about.keys), other: name(about.other) })} {t('appMore.keys.takeHint', { other: name(about.other) })}</p>
                            <button type="button" className="btn btn--secondary btn--xs" data-take onClick={() => {
                              setShortcut(about.other!, '')
                              save(s.id, about.keys, about.problem)
                            }}>{t('appMore.keys.take')}</button>
                            <button type="button" className="btn btn--ghost btn--xs" onClick={() => { setNote(null); record(s.id) }}>{t('appMore.keys.otherKeys')}</button>
                          </>
                        ) : about.problem && <p>{t(`appMore.keys.problem.${about.problem}`, { keys: text(about.keys) })}</p>}
                      </div>
                    )}
                  </li>
                )
              })}
            </ul>
          </section>
        )
      })}
    </div>
  )
}
