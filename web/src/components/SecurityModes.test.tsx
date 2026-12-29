// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { renderToStaticMarkup } from 'react-dom/server'
import { it, expect, vi } from 'vitest'
import { SecurityModes } from './SecurityModes'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

it.each([true, false])('enforces pinned mode %s and routes switches only through the native bridge', pinned => {
  const postMessage = vi.fn()
  vi.stubGlobal('webkit', { messageHandlers: { studioMode: { postMessage } } })
  const host = document.createElement('div')
  const root = createRoot(host)
  try {
    act(() => root.render(<SecurityModes state={{ mode:'enterprise', switchable:true, pinned, idle:5, backup:false,
      profile:'enterprise',violations:0,sample:null,retention:0,downloads:[],tools:['vision'] }} />))
    const buttons = host.querySelectorAll<HTMLButtonElement>('.security-choices button')
    expect(buttons.length).toBe(3)
    expect(buttons[2].getAttribute('aria-pressed')).toBe('true')
    buttons[1].click()
    if (pinned) expect(postMessage).not.toHaveBeenCalled()
    else expect(postMessage).toHaveBeenCalledWith('offline')
    host.querySelector<HTMLButtonElement>('.library-tools button')?.click()
    expect(postMessage).toHaveBeenLastCalledWith('lock')
    expect(host.querySelector('dl')?.textContent).toContain('Recognize text in images')
    act(() => root.render(<SecurityModes state={{ mode:'enterprise', switchable:true, pinned, idle:null, backup:false,
      profile:'high',violations:0,sample:null,retention:30,downloads:[],tools:[] }} />))
    const facts = host.querySelector('dl')!.textContent!
    expect(facts).toContain('30 days, then moved to the Trash')
    expect(facts).toContain('Chat only')
    expect(facts).not.toContain('Locks after inactivity')
  } finally {
    act(() => root.unmount())
    vi.unstubAllGlobals()
  }
})

it('keeps showing a connection that was found before the last restart',()=>{
  const state = { mode:'enterprise', switchable:true, pinned:false, profile:'enterprise', violations:1, sample:null, retention:0, idle:5, backup:false } as const
  const show = (last: number | null) => renderToStaticMarkup(<SecurityModes state={{ ...state, downloads:[], tools:[], last_violation:last }} />)
  expect(show(1_790_000_000)).toContain('role="alert"')
  expect(show(null)).not.toContain('role="alert"')
})

it('asks in the page and then the server on Windows and Linux', async () => {
  const fetchMock = vi.fn(async () => new Response('{"detail":"No"}', { status: 403, headers: { 'content-type': 'application/json' } }))
  vi.stubGlobal('fetch', fetchMock)
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  const base = { mode: 'enterprise', switchable: true, pinned: false, idle: 5, backup: false, profile: 'enterprise', violations: 0,
    sample: null, retention: 0, downloads: [], tools: [] } as const
  try {
    act(() => root.render(<SecurityModes state={{ ...base, downloads: [], tools: [] }} />))
    expect(host.querySelector<HTMLButtonElement>('.security-choices button')!.disabled).toBe(true) // a browser
    act(() => root.render(<SecurityModes state={{ ...base, downloads: [], tools: [], by_page: true }} />))
    act(() => host.querySelector<HTMLButtonElement>('.security-choices button')!.click())
    const dialog = host.querySelector('dialog')!
    expect(dialog.open).toBe(true)
    expect(dialog.textContent).toContain('administrator')
    expect(fetchMock).not.toHaveBeenCalled()
    await act(async () => { dialog.querySelectorAll('button')[1].click(); await new Promise(done => setTimeout(done)) })
    expect(fetchMock).toHaveBeenCalledWith('/api/app/mode', expect.objectContaining({ body: '{"action":"standard"}' }))
    expect(dialog.textContent).toContain('No')
    act(() => dialog.querySelectorAll('button')[0].click())
    expect(dialog.open).toBe(false)
  } finally {
    act(() => root.unmount())
    host.remove()
    vi.unstubAllGlobals()
  }
})
