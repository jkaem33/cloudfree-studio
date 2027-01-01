// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, useRef, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MenuButton, type MenuEntry } from './ChatExtras'
import { ConfirmDialog, ToastProvider, useToast, useToastHost } from './ui'

/* MenuButton, ConfirmDialog and the toasts: what the screen reader and the keyboard get. */

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  window.matchMedia = ((q: string) => ({
    matches: false,
    media: q,
    addEventListener: () => {},
    removeEventListener: () => {},
  })) as unknown as typeof window.matchMedia
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.useRealTimers()
})

const flushFrames = () => act(() => new Promise<void>((r) => requestAnimationFrame(() => r())))

const key = (k: string, init: KeyboardEventInit = {}) =>
  act(() => {
    document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...init }))
  })

function styleItems(onPick: (k: string) => void): MenuEntry[] {
  return [
    { key: 'praezise', label: 'Präzise', hint: 'Sachlich, wenig Zufall', checked: false, onSelect: () => onPick('praezise') },
    { key: 'normal', label: 'Normal', hint: 'Empfehlung von Qwen', checked: true, onSelect: () => onPick('normal') },
    { key: 'kreativ', label: 'Kreativ', checked: false, onSelect: () => onPick('kreativ') },
  ]
}

function Harness({ onPick }: { onPick: (k: string) => void }) {
  return (
    <>
      <MenuButton label="Antwortstil" className="chip" items={styleItems(onPick)} placement="up">
        Normal
      </MenuButton>
      <button type="button">danach</button>
    </>
  )
}

describe('MenuButton', () => {
  it('radio items: role, aria-checked, label as name and hint as description', async () => {
    act(() => root.render(<Harness onPick={() => {}} />))
    const trigger = host.querySelector<HTMLButtonElement>('[aria-haspopup="menu"]')!
    act(() => trigger.click())
    await flushFrames()

    const menu = host.querySelector('[role="menu"]')!
    expect(menu.getAttribute('aria-label')).toBe('Antwortstil')
    expect(trigger.getAttribute('aria-controls')).toBe(menu.id)
    const items = [...menu.querySelectorAll<HTMLButtonElement>('[role="menuitemradio"]')]
    expect(items).toHaveLength(3)
    expect(items.map((b) => b.getAttribute('aria-checked'))).toEqual(['false', 'true', 'false'])
    // out of the Tab order: arrows move, Tab leaves
    expect(items.every((b) => b.tabIndex === -1)).toBe(true)

    const text = (ids: string | null) => (ids ?? '').split(' ').map((id) => document.getElementById(id)?.textContent).join(' ')
    expect(text(items[0].getAttribute('aria-labelledby'))).toBe('Präzise')
    expect(text(items[0].getAttribute('aria-describedby'))).toBe('Sachlich, wenig Zufall')
    expect(items[2].hasAttribute('aria-describedby')).toBe(false)
    // the checked item gets focus
    expect(document.activeElement).toBe(items[1])
  })

  it('in a list that scrolls it opens to the side where the list goes on', async () => {
    Object.defineProperty(HTMLElement.prototype, 'offsetWidth', { configurable: true, get: () => 300 })
    try {
      act(() => root.render(<div style={{ overflowY: 'auto' }}><MenuButton float label="Mehr" className="chip" items={styleItems(() => {})}>…</MenuButton></div>))
      const trigger = host.querySelector<HTMLButtonElement>('[aria-haspopup="menu"]')!
      const list = host.querySelector<HTMLElement>('div')!
      list.getBoundingClientRect = () => ({ left: 260, right: 1000, top: 0, bottom: 700 }) as DOMRect
      const openAt = async (left: number) => {
        trigger.getBoundingClientRect = () => ({ left, right: left + 20, top: 100, bottom: 120 }) as DOMRect
        act(() => trigger.click())
        await flushFrames()
        const { style } = host.querySelector<HTMLElement>('[role="menu"]')!
        act(() => trigger.click())
        await act(async () => { await new Promise((r) => setTimeout(r, 160)) })
        return [style.left, style.right]
      }
      expect(await openAt(400)).toEqual(['400px', ''])
      expect(await openAt(900)).toEqual(['', `${window.innerWidth - 920}px`])

      // a group of it is narrower and would fit on the other side: it stays where the menu is
      act(() => root.render(<div style={{ overflowY: 'auto' }}><MenuButton float label="Mehr" className="chip" items={[{ key: 'g', label: 'Gruppe', items: styleItems(() => {}), onSelect: () => {} }]}>…</MenuButton></div>))
      const more = host.querySelector<HTMLButtonElement>('[aria-haspopup="menu"]')!
      host.querySelector<HTMLElement>('div')!.getBoundingClientRect = list.getBoundingClientRect
      more.getBoundingClientRect = () => ({ left: 480, right: 500, top: 100, bottom: 120 }) as DOMRect
      act(() => more.click())
      await flushFrames()
      Object.defineProperty(HTMLElement.prototype, 'offsetWidth', { configurable: true, get: () => 200 })
      act(() => host.querySelector<HTMLButtonElement>('[role="menuitem"]')!.click())
      await flushFrames()
      expect(host.querySelector('[role="menu"]')!.textContent).toContain('Präzise')
      expect(host.querySelector<HTMLElement>('[role="menu"]')!.style.left).toBe('480px')
    } finally {
      delete (HTMLElement.prototype as { offsetWidth?: number }).offsetWidth
    }
  })

  it('Tab closes the menu and leaves focus on the trigger (not on <body>)', async () => {
    act(() => root.render(<Harness onPick={() => {}} />))
    const trigger = host.querySelector<HTMLButtonElement>('[aria-haspopup="menu"]')!
    act(() => trigger.click())
    await flushFrames()
    key('Tab')
    expect(document.activeElement).toBe(trigger)
    expect(trigger.getAttribute('aria-expanded')).toBe('false')
  })

  it('typeahead jumps to the next label with that letter; arrow keys open from the trigger', async () => {
    const picked: string[] = []
    act(() => root.render(<Harness onPick={(k) => picked.push(k)} />))
    const trigger = host.querySelector<HTMLButtonElement>('[aria-haspopup="menu"]')!
    trigger.focus()
    act(() => {
      trigger.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }))
    })
    await flushFrames()
    expect(trigger.getAttribute('aria-expanded')).toBe('true')
    key('k')
    expect(document.activeElement?.textContent).toContain('Kreativ')
    key('p')
    expect(document.activeElement?.textContent).toContain('Präzise')
    key('End')
    expect(document.activeElement?.textContent).toContain('Kreativ')
    act(() => (document.activeElement as HTMLButtonElement).click())
    expect(picked).toEqual(['kreativ'])
    expect(document.activeElement).toBe(trigger)
  })
})

describe('ConfirmDialog', () => {
  it('links the explanation as the description', () => {
    HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
      this.setAttribute('open', '')
    }
    HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
      this.removeAttribute('open')
    }
    act(() =>
      root.render(
        <ConfirmDialog open title="Chat löschen?" confirmLabel="Löschen" onConfirm={() => {}} onCancel={() => {}}>
          Eine Kopie bleibt im Ordner.
        </ConfirmDialog>,
      ),
    )
    const d = host.querySelector('dialog')!
    expect(document.getElementById(d.getAttribute('aria-describedby') ?? '')?.textContent).toBe('Eine Kopie bleibt im Ordner.')
  })
})

describe('Toasts', () => {
  function Pusher({ dialogOpen }: { dialogOpen: boolean }) {
    const toast = useToast()
    const ref = useRef<HTMLDivElement>(null)
    useToastHost(ref, dialogOpen)
    const [undone, setUndone] = useState(false)
    return (
      <>
        <div ref={ref} className="fake-dialog" />
        <button type="button" id="note" onClick={() => toast('B-0004 liegt im Papierkorb', 'neutral', { label: 'Rückgängig', undo: true, onClick: () => setUndone(true) })}>
          note
        </button>
        <button type="button" id="err" onClick={() => toast('Papierkorb ging nicht', 'error')}>
          err
        </button>
        <span id="undone">{String(undone)}</span>
      </>
    )
  }

  it('the dialog on top shows the notices, and the one below takes over again when it closes', () => {
    function Host({ name }: { name: string }) {
      const ref = useRef<HTMLDivElement>(null)
      useToastHost(ref)
      return <div ref={ref} className={name} />
    }
    const show = (nested: boolean) =>
      act(() =>
        root.render(
          <ToastProvider>
            <Host name="workspace" />
            {nested && <Host name="editor" />}
          </ToastProvider>,
        ),
      )
    const parent = () => host.querySelector('.toasts')!.parentElement!.className
    show(false)
    expect(parent()).toBe('workspace')
    show(true)
    expect(parent()).toBe('editor')
    show(false)
    expect(parent()).toBe('workspace')
  })

  it('a closed dialog does not swallow the toasts; errors go to role="alert"; ⌘Z undoes', () => {
    act(() =>
      root.render(
        <ToastProvider>
          <Pusher dialogOpen={false} />
        </ToastProvider>,
      ),
    )
    act(() => host.querySelector<HTMLButtonElement>('#note')!.click())
    act(() => host.querySelector<HTMLButtonElement>('#err')!.click())
    const stack = host.querySelector('.toasts')!
    expect(stack.closest('.fake-dialog')).toBeNull()
    expect(host.querySelector('[role="status"][aria-live="polite"].toasts__list')?.textContent).toContain('liegt im Papierkorb')
    expect(host.querySelector('[role="alert"]')?.textContent).toContain('Papierkorb ging nicht')

    act(() => {
      document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'z', metaKey: true, bubbles: true, cancelable: true }))
    })
    expect(host.querySelector('#undone')?.textContent).toBe('true')
  })

  it('an open dialog takes the toasts while open', () => {
    act(() =>
      root.render(
        <ToastProvider>
          <Pusher dialogOpen />
        </ToastProvider>,
      ),
    )
    expect(host.querySelector('.fake-dialog .toasts')).not.toBeNull()
    act(() =>
      root.render(
        <ToastProvider>
          <Pusher dialogOpen={false} />
        </ToastProvider>,
      ),
    )
    expect(host.querySelector('.fake-dialog .toasts')).toBeNull()
    expect(host.querySelector('.toasts')).not.toBeNull()
  })
})
