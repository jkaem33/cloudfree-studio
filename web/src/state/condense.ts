/** Condensing a part of the open chat (condense.py): the run, its text while it is written, and what came of it. */
import { useCallback, useRef, useState } from 'react'
import { api } from '../api/client'
import { chunkText, detailText, postStream } from '../api/sse'
import { t } from '../i18n'
import type { ChatsApi } from './chats'
import { createTextBatcher } from './chatStream'
import { errorText } from './studio'

export interface CondenseRun {
  chatId: string
  text: string
  error: string | null
  running: boolean
  range: { first?: string; last?: string }
}

export function useCondense(chats: ChatsApi, onDone: () => void) {
  const [run, setRun] = useState<CondenseRun | null>(null)
  const ctrl = useRef<AbortController | null>(null)
  const after = useRef(onDone)
  after.current = onDone
  const { activeId, refreshMeta } = chats

  const start = useCallback(async (range: CondenseRun['range'] = {}) => {
    const chatId = activeId
    if (!chatId || ctrl.current) return
    const mine = new AbortController()
    ctrl.current = mine
    setRun({ chatId, text: '', error: null, running: true, range })
    const batcher = createTextBatcher((d) => setRun((r) => r && { ...r, text: r.text + d.content }))
    let error: string | null = null
    let done = false
    try {
      await postStream(`/api/chats/${encodeURIComponent(chatId)}/condense`, range, (ev) => {
        if (ev.event === 'token') batcher.push('content', chunkText(ev.data))
        else if (ev.event === 'done') done = !!(ev.data as { condensed?: unknown } | null)?.condensed
        else if (ev.event === 'error') error = detailText(ev.data, t('flow.condense.failed'))
      }, mine.signal)
    } catch (err) {
      if (!mine.signal.aborted) error = errorText(err)
    } finally {
      batcher.flush()
      ctrl.current = null
    }
    if (error && !mine.signal.aborted) return setRun((r) => r && { ...r, running: false, error })
    setRun(null)
    if (done) {
      await refreshMeta(chatId)
      after.current()
    }
  }, [activeId, refreshMeta])

  const cancel = useCallback(() => {
    if (ctrl.current && run) {
      ctrl.current.abort()
      api.stopChat(run.chatId).catch(() => {})
    }
    setRun(null)
  }, [run])

  return { run: run?.chatId === activeId ? run : null, busy: !!run?.running, start, cancel }
}
