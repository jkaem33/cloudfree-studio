import { useEffect, useMemo, useState } from 'react'
import { json } from '../api/client'
import type { ChartSpec } from '../lib/chart'
import { approx, hourStyle } from '../lib/format'
import { dateFormat, numberFormat, t, useT } from '../i18n'
import { errorText } from '../state/studio'
import { ChartTable, DrawingView } from './Diagram'
import { MoreDialog } from './MoreDialog'
import { ErrorNote, Segmented, Spinner } from './ui'

type Period = 'weeks4' | 'weeks12' | 'year' | 'all'
type Named = { name: string; count: number }

export interface UsageView {
  from: string
  to: string
  totals: {
    chats: number; questions: number; answers: number; images: number; videos: number
    words_asked: number; words_answered: number; answer_seconds: number; thinking_seconds: number
  }
  unit: 'week' | 'month'
  spans: { start: string; chats: number; questions: number; answers: number; images: number; videos: number }[]
  hours: number[]
  weekdays: number[]
  models: { name: string; answers: number; thinking_seconds: number; tokens_per_second: number | null }[]
  models_unknown: number
  skills: Named[]
  personas: Named[]
  projects: Named[]
  longest: { id: string; title: string; messages: number; words: number }[]
}

/** "2026-12-21" is a day here, not midnight in Greenwich. */
const day = (iso: string) => new Date(`${iso}T12:00:00`)
const hour = (h: number) => dateFormat({ hour: hourStyle() }).format(new Date(2026, 0, 1, h))
/** Below a bar there is room for "14" or "2p", no more. */
const shortHour = (h: number) => {
  const parts = dateFormat({ hour: hourStyle() }).formatToParts(new Date(2026, 0, 1, h))
  return String(parts.find((p) => p.type === 'hour')?.value ?? h) + (parts.find((p) => p.type === 'dayPeriod')?.value[0].toLowerCase() ?? '')
}
/** 5 January 2026 was a Monday. */
const weekday = (n: number, style: 'long' | 'short') => dateFormat({ weekday: style }).format(new Date(2026, 0, 5 + n))
const most = (values: number[]) => values.indexOf(Math.max(...values))

function charts(view: UsageView, tables: boolean): ChartSpec[] {
  const labels = view.spans.map((s) => dateFormat(view.unit === 'week' ? { day: 'numeric', month: 'numeric' } : { month: 'short', year: '2-digit' }).format(day(s.start)))
  const bars = (title: string, names: string[], series: { name: string; values: number[] }[]): ChartSpec => ({ type: 'bar', title, unit: '', labels: names, series })
  const out = [bars(t(`appMore.usage.per.${view.unit}`), labels, [
    { name: t('appMore.usage.chats'), values: view.spans.map((s) => s.chats) },
    { name: t('appMore.usage.answers'), values: view.spans.map((s) => s.answers) },
  ])]
  if (view.totals.images) {
    out.push(bars(t(`appMore.usage.imagesPer.${view.unit}`), labels, [{ name: t('appMore.usage.images'), values: view.spans.map((s) => s.images) }]))
  }
  if (view.totals.videos) {
    out.push(bars(t(`appMore.usage.videosPer.${view.unit}`), labels, [{ name: t('appMore.usage.videos'), values: view.spans.map((s) => s.videos) }]))
  }
  if (view.totals.questions) {
    const asked = (values: number[]) => [{ name: t('appMore.usage.questions'), values }]
    out.push(bars(t('appMore.usage.byHour'), view.hours.map((_, h) => (tables ? hour(h) : shortHour(h))), asked(view.hours)))
    out.push(bars(t('appMore.usage.byDay'), view.weekdays.map((_, d) => weekday(d, tables ? 'long' : 'short')), asked(view.weekdays)))
  }
  return out
}

function openChat(id: string) {
  window.history.pushState(null, '', `/chat/${encodeURIComponent(id)}`)
  window.dispatchEvent(new PopStateEvent('popstate'))
}

/** Counted when it opens, from the chats, images and videos on this computer (server: usage.py). */
export function UsageOverview({ onClose }: { onClose: () => void }) {
  const tr = useT()
  const [period, setPeriod] = useState<Period>('weeks12')
  const [view, setView] = useState<UsageView | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [tables, setTables] = useState(false)
  const [turn, setTurn] = useState(0)
  useEffect(() => {
    let gone = false
    json<UsageView>(`/api/usage?period=${period}`)
      .then((next) => { if (!gone) { setView(next); setError(null) } })
      .catch((err: unknown) => { if (!gone) setError(errorText(err)) })
    return () => { gone = true }
  }, [period, turn])
  const drawn = useMemo(() => (view ? charts(view, tables) : []), [view, tables])
  const n = numberFormat({ maximumFractionDigits: 0 })
  const speed = numberFormat({ maximumFractionDigits: 1 })
  const total = view?.totals
  const empty = !!total && !total.questions && !total.answers && !total.images && !total.videos

  return (
    <MoreDialog wide title={tr('appMore.usage.title')} onClose={onClose}>
      <div className="us-bar">
        <Segmented<Period>
          name="usage-period"
          size="sm"
          label={tr('appMore.usage.period')}
          value={period}
          onChange={setPeriod}
          options={(['weeks4', 'weeks12', 'year', 'all'] as const).map((value) => ({ value, label: tr(`appMore.usage.periods.${value}`) }))}
        />
        {view && !empty && (
          <label className="bt-check">
            <input type="checkbox" checked={tables} onChange={(e) => setTables(e.target.checked)} />
            {tr('appMore.usage.tables')}
          </label>
        )}
      </div>
      {error && <ErrorNote onRetry={() => setTurn((x) => x + 1)}>{error}</ErrorNote>}
      {!view && !error && <p className="us-wait"><Spinner size={16} /> {tr('appMore.usage.counting')}</p>}
      {view && total && (
        <>
          <p className="bt-sub" role="status">
            {tr('appMore.usage.span', {
              from: dateFormat({ dateStyle: 'medium' }).format(day(view.from)),
              to: dateFormat({ dateStyle: 'medium' }).format(day(view.to)),
            })}
          </p>
          {empty ? <p className="us-empty">{tr('appMore.usage.empty')}</p> : (
            <>
              <dl className="us-totals">
                <Total name={tr('appMore.usage.chats')} value={n.format(total.chats)} />
                <Total name={tr('appMore.usage.questions')} value={n.format(total.questions)} />
                <Total name={tr('appMore.usage.answers')} value={n.format(total.answers)} />
                <Total name={tr('appMore.usage.images')} value={n.format(total.images)} />
                <Total name={tr('appMore.usage.videos')} value={n.format(total.videos)} />
                <Total name={tr('appMore.usage.wordsAsked')} value={n.format(total.words_asked)} />
                <Total name={tr('appMore.usage.wordsAnswered')} value={n.format(total.words_answered)} />
                <Total name={tr('appMore.usage.answering')} value={approx(total.answer_seconds)} />
                <Total name={tr('appMore.usage.thinking')} value={approx(total.thinking_seconds)} />
              </dl>
              {total.questions > 0 && (
                <p className="us-busy">
                  {tr('appMore.usage.busiest', {
                    day: weekday(most(view.weekdays), 'long'),
                    from: hour(most(view.hours)),
                    to: hour((most(view.hours) + 1) % 24),
                  })}
                </p>
              )}
              <div className="us-charts md">
                {drawn.map((chart) => (
                  <div key={chart.title} className="us-chart">{tables ? <ChartTable chart={chart} /> : <DrawingView drawing={{ kind: 'chart', chart }} />}</div>
                ))}
              </div>
              {view.models.length > 0 && (
                <section className="bt-sec">
                  <h3 className="bt-sec__title">{tr('appMore.usage.models')}</h3>
                  <div className="us-scroll" role="group" tabIndex={0} aria-label={tr('appMore.usage.models')}>
                    <table className="us-table">
                      <thead>
                        <tr>
                          <th scope="col">{tr('appMore.usage.model')}</th>
                          <th scope="col">{tr('appMore.usage.answers')}</th>
                          <th scope="col">{tr('appMore.usage.speed')}</th>
                          <th scope="col">{tr('appMore.usage.thinking')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {view.models.map((m) => (
                          <tr key={m.name}>
                            <th scope="row">{m.name}</th>
                            <td>{n.format(m.answers)}</td>
                            <td>{m.tokens_per_second === null ? '–' : tr('appMore.usage.tokens', { n: speed.format(m.tokens_per_second) })}</td>
                            <td>{m.thinking_seconds ? approx(m.thinking_seconds) : '–'}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {view.models_unknown > 0 && <p className="bt-sub">{tr('appMore.usage.unknown', { count: view.models_unknown })}</p>}
                </section>
              )}
              {[view.skills, view.personas, view.projects].some((list) => list.length > 0) && (
                <div className="us-tops">
                  <Top title={tr('appMore.usage.skills')} list={view.skills} />
                  <Top title={tr('appMore.usage.personas')} list={view.personas} />
                  <Top title={tr('appMore.usage.projects')} list={view.projects} />
                </div>
              )}
              {view.longest.length > 0 && (
                <section className="bt-sec">
                  <h3 className="bt-sec__title">{tr('appMore.usage.longest')}</h3>
                  <ol className="us-longest">
                    {view.longest.map((c) => (
                      <li key={c.id}>
                        <button type="button" className="link-btn" onClick={() => { onClose(); openChat(c.id) }}>{c.title}</button>
                        <span className="bt-sub">{tr('appMore.usage.messages', { count: c.messages })}, {tr('appMore.usage.words_', { count: c.words, n: n.format(c.words) })}</span>
                      </li>
                    ))}
                  </ol>
                </section>
              )}
            </>
          )}
          <section className="bt-sec">
            <h3 className="bt-sec__title">{tr('appMore.usage.how')}</h3>
            <p className="bt-rule">{tr('appMore.usage.howLocal')}</p>
            <p className="bt-rule">{tr('appMore.usage.howCounts')}</p>
            <p className="bt-rule">{tr('appMore.usage.howNot')}</p>
          </section>
        </>
      )}
    </MoreDialog>
  )
}

function Total({ name, value }: { name: string; value: string }) {
  return <div><dt>{name}</dt><dd>{value}</dd></div>
}

function Top({ title, list }: { title: string; list: Named[] }) {
  const tr = useT()
  if (!list.length) return null
  return (
    <section>
      <h3 className="bt-sec__title">{title}</h3>
      <ol>
        {list.map((x) => <li key={x.name}><span>{x.name}</span> <span className="bt-sub">{tr('appMore.usage.times', { count: x.count })}</span></li>)}
      </ol>
    </section>
  )
}
