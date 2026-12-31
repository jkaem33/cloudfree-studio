import { wordsIn } from './amount'
import type { AgentRun, AgentStep } from '../api/agent'
import { formatDate, formatNumber, t } from '../i18n'
import { plain } from './plainText'

const TOOLS = ['list', 'search', 'read', 'edit', 'create', 'rename', 'delete', 'tasks', 'plan', 'finish', 'unclear', 'check'] as const

/** "Read src/app.py": what a step does, in words. */
export function toolText(tool: string | null | undefined, target = ''): string {
  if (!(TOOLS as readonly string[]).includes(tool ?? '')) return tool ?? ''
  return t(`agent.folder.tool.${tool as (typeof TOOLS)[number]}`, { target: target && target !== '.' ? plain(target) : t('agent.folder.here') })
}
export const secondsText = (seconds: number) => t('agent.folder.seconds', { n: formatNumber(seconds, { maximumFractionDigits: seconds < 10 ? 1 : 0 }) })
export const stepMeta = (step: AgentStep) => [secondsText(step.seconds), step.tokens ? t('chat.answer.amount', { count: wordsIn(step.tokens) }) : ''].filter(Boolean).join(' · ')

/** A fence longer than every run of backticks in the text. */
const fence = (text: string) => '`'.repeat(Math.max(3, ...[...text.matchAll(/`+/g)].map(m => m[0].length + 1)))

/** The whole run as Markdown. */
export function runMarkdown(run: AgentRun): string {
  const out = [
    `# ${t('agent.folder.md.title', { folder: run.folder_name })}`,
    [`- ${t('agent.folder.md.goal')}: ${run.goal.replace(/\s*\n\s*/g, ' ')}`,
      `- ${t('agent.folder.md.rights')}: ${t(`agent.folder.right.${run.rights}`)}`,
      `- ${t('agent.folder.md.started')}: ${formatDate(run.created, { dateStyle: 'medium', timeStyle: 'short' })}`].join('\n'),
  ]
  if (run.plan) out.push(`## ${t('agent.folder.planTitle')}`, run.plan)
  if (run.tasks.length) out.push(`## ${t('agent.folder.tasks')}`, run.tasks.map(task => `- [${task.state === 'done' ? 'x' : ' '}] ${task.title}${task.unsure ? ` (${t('agent.folder.task.unsure')})` : ''}`).join('\n'))
  if (run.report) out.push(`## ${t('agent.folder.report')}`, run.report)
  if (run.check) out.push(`## ${t('agent.folder.md.check')}`, [verdict(run), run.check.reason].filter(Boolean).join('. '))
  if (run.reason) out.push(run.reason)
  if (run.changes.length) out.push(`## ${t('agent.folder.changes')}`, run.changes.map(c =>
    `- ${t(`agent.folder.kind.${c.kind}`)}: ${plain([c.source, c.target].filter((p, i, all) => p && all.indexOf(p) === i).join(' → '))} (+${c.added} −${c.removed}, ${t(`agent.folder.state.${c.partial ? 'partly' : c.state}`)})`).join('\n'))
  if (run.skipped.length) out.push(`## ${t('agent.folder.skipped', { count: run.skipped.length + (run.skipped_more ?? 0) })}`, [
    ...run.skipped.map(s => `- ${plain(s.path)}: ${t(`agent.folder.why.${s.why}`)}`),
    ...(run.skipped_more ? [`- ${t('agent.folder.skippedMore', { count: run.skipped_more })}`] : []),
  ].join('\n'))
  out.push(`## ${t('agent.folder.md.steps')}`)
  for (const step of run.steps) {
    out.push(`${step.n}. ${toolText(step.tool, step.target)} (${stepMeta(step)})${step.note ? `: ${plain(step.note)}` : ''}`)
    if (step.result) { const f = fence(step.result); out.push(`${f}\n${step.result}\n${f}`) }
  }
  return out.join('\n\n') + '\n'
}

export function verdict(run: Pick<AgentRun, 'check'>): string {
  const reached = run.check?.reached
  return t(reached ? 'agent.folder.reached' : reached === false ? 'agent.folder.notReached' : 'agent.folder.unsure')
}
