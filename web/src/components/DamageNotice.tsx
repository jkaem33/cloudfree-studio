import { useRef, useState } from 'react'
import { CircleAlert } from 'lucide-react'
import { json } from '../api/client'
import { useT } from '../i18n'
import { openMore } from '../state/more'
import { errorText, useStudio } from '../state/studio'
import { useToast } from './ui'

const SHOWN = 2 // the check under "What helps?" names the rest

/** What could not be read from the disk, in the sidebar: until the person has read it or two weeks are over. */
export function DamageNotice() {
  const { status } = useStudio()
  const tr = useT()
  const [read, setRead] = useState('')
  const box = useRef<HTMLDivElement>(null)
  const damaged = status?.damaged
  if (!damaged || damaged.texts.join() === read) return null
  const rest = damaged.texts.length - SHOWN
  const gone = () => {
    const next = box.current?.nextElementSibling ?? box.current?.parentElement
    setRead(damaged.texts.join())
    requestAnimationFrame(() => {
      if (!document.activeElement || document.activeElement === document.body) next?.querySelector<HTMLElement>('a, button')?.focus({ preventScroll: true })
    })
  }
  return (
    <div className="sidebar__broken" role="status" ref={box}>
      <CircleAlert width={14} height={14} strokeWidth={1.75} aria-hidden className="sidebar__broken-icon" />
      <div>
        {damaged.texts.slice(0, SHOWN).map((said) => <p key={said}>{said}</p>)}
        <p>
          {rest > 0 && <>{tr('backup.files.more', { count: rest })} </>}
          {tr('backup.files.kept', { folder: damaged.folder })}
        </p>
        <DamageButtons onRead={gone} />
      </div>
    </div>
  )
}

export function DamageButtons({ onRead, onHelp }: { onRead?: () => void; onHelp?: () => void }) {
  const tr = useT()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const read = async () => {
    setBusy(true)
    try {
      await json('/api/self-check/understood', { method: 'POST' })
      onRead?.()
    } catch (err) {
      toast(errorText(err), 'error')
    }
    setBusy(false)
  }
  return (
    <div className="damage__acts">
      <button type="button" className="link-btn" disabled={busy} onClick={() => void read()}>{tr('backup.files.read')}</button>
      <button type="button" className="link-btn" onClick={() => { onHelp?.(); openMore('check') }}>{tr('backup.files.help')}</button>
    </div>
  )
}
