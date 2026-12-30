import { useState, type ReactNode } from 'react'
import { request } from '../api/client'
import { useT } from '../i18n'
import { useDraft } from '../lib/drafts'
import { validFlow, type FlowNode } from '../lib/flow'

/** Describe a workflow, and the chat model drafts its steps. They only appear in the editor; nothing runs. */
export function FlowDraft({ blocked, perform, progress, onDraft }: {
  blocked: ReactNode
  perform: (task: (signal: AbortSignal) => Promise<void>) => Promise<void>
  progress: (text: string) => void
  onDraft: (nodes: FlowNode[]) => void
}) {
  const t = useT()
  const [wish, setWish] = useDraft('work.flowWish')
  const [done, finish] = useState(false)
  return <div className="flow-draft">
    <label>{t('connect.draft.label')}
      <textarea rows={2} maxLength={4000} value={wish} placeholder={t('connect.draft.example')} onChange={e => { setWish(e.target.value); finish(false) }} />
    </label>
    <button type="button" className="btn btn--secondary btn--sm" disabled={!!blocked || !wish.trim()} onClick={() => void perform(async signal => {
      finish(false)
      progress(t('connect.draft.writing'))
      const { nodes } = await (await request('/api/workspace/step/draft', { method: 'POST', signal, body: JSON.stringify({ description: wish }) })).json()
      if (!validFlow(nodes)) throw Error(t('work.flow.notFlow'))
      onDraft(nodes)
      finish(true)
    })}>{t('connect.draft.go')}</button>
    <p className="schedule-note" role="status">{t(done ? 'connect.draft.done' : 'connect.draft.hint')}</p>
  </div>
}
