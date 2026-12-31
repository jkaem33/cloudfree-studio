// @vitest-environment jsdom
import { act, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { FlowEditor } from './FlowEditor'
import { setDraft } from '../lib/drafts'
import { node, type FlowNode } from '../lib/flow'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
let host: HTMLElement
let root: Root
let error = ''
const calls: string[] = []

function Page() {
  const [nodes, set] = useState<FlowNode[]>([{ ...node(1), instruction: 'My own step' }])
  return <FlowEditor models={[]} propose={() => {}} nodes={nodes} set={set} source="text" steps={[]} profile="normal" busy={false} onOutput={() => {}}
    material={async () => ''} progress={() => {}} blocked={null}
    fail={() => {}} perform={async task => { try { await task(new AbortController().signal) } catch (e) { error = String(e) } }} />
}
const button = (text: string) => Array.from(host.querySelectorAll('button')).find(b => b.textContent === text)!
const instructions = () => Array.from(host.querySelectorAll<HTMLTextAreaElement>('.flow-node textarea')).map(e => e.value)

beforeEach(async () => {
  error = ''
  calls.length = 0
  setDraft('work.flowWish', 'Shorten it')
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  await act(async () => root.render(<Page />))
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  setDraft('work.flowWish', '')
  vi.unstubAllGlobals()
})
const answer = (nodes: unknown) => vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
  calls.push(url + ' ' + String(init.body))
  return Response.json({ nodes, model: 'm' })
})

it('shows the draft in the editor, runs nothing, and brings the old graph back', async () => {
  answer([{ ...node(1), instruction: 'Shorten' }, { ...node(2, [1]), instruction: 'Translate' }])
  await act(async () => button('Draft the steps').click())
  expect(instructions()).toEqual(['Shorten', 'Translate'])
  expect(calls).toEqual(['/api/workspace/step/draft {"description":"Shorten it"}'])
  expect(host.textContent).toContain('nothing has run yet')
  await act(async () => button('Bring back the previous workflow').click())
  expect(instructions()).toEqual(['My own step'])
})

it('leaves the graph alone when the answer is no workflow', async () => {
  answer([{ ...node(1), parents: [5] }])
  await act(async () => button('Draft the steps').click())
  expect(instructions()).toEqual(['My own step'])
  expect(error).not.toBe('')
})
