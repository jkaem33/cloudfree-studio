// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import type { Status } from '../api/types'
import { ALL_TOOLS, WORKSPACE_TOOL_EVENT } from '../lib/workspaceTools'
import { agentCommands } from './agentCommands'
import { startCommands } from './startCommands'
import { workspaceCommands } from './workspaceCommands'

const status = (images: boolean) => ({ features: { platform: { os: 'linux', apple_silicon: false }, images: images ? { supported: true, available: true } : { supported: false, available: false, reason: 'platform' } } }) as unknown as Status
afterEach(() => vi.unstubAllGlobals())

it('finds every tool of the workspace once, also the ones the start page brings', () => {
  const own = workspaceCommands(status(true)), others = [...startCommands(status(true)), ...agentCommands()]
  expect(own.map(c => c.id)).toEqual(ALL_TOOLS.filter(tool => !['clip', 'learn', 'schedule', 'folder', 'song'].includes(tool)).map(tool => 'werkzeug-' + tool))
  expect(others.map(c => c.id)).toEqual(expect.arrayContaining(['neues-video', 'lernen', 'regelmaessig', 'agent']))
  // tools that need the picture engine are not offered where there is none
  expect(workspaceCommands(status(false)).map(c => c.id)).not.toContain('werkzeug-render')
})

it('opens the tool itself, not only its area', () => {
  vi.stubGlobal('requestAnimationFrame', (run: () => void) => run())
  const opened: string[] = []
  const listen = (event: Event) => { opened.push((event as CustomEvent<string>).detail) }
  window.addEventListener(WORKSPACE_TOOL_EVENT, listen)
  workspaceCommands(status(true)).find(c => c.id === 'werkzeug-diff')!.run!()
  startCommands(status(true)).find(c => c.id === 'regelmaessig')!.run!()
  window.removeEventListener(WORKSPACE_TOOL_EVENT, listen)
  expect(opened).toEqual(['diff', 'schedule'])
})
