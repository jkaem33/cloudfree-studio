import { useId, type ReactNode } from 'react'
import { Copy } from 'lucide-react'
import type { LocalApiView } from '../api/types'
import { formatNumber, useT } from '../i18n'
import { pagesIn } from '../lib/amount'

/** Lines that set variables, in the shell of this computer. */
export function variables(shell: LocalApiView['shell'], values: Record<string, string>): string {
  const quote = (text: string) => `'${text.replaceAll("'", shell === 'powershell' ? "''" : "'\\''")}'`
  return Object.entries(values).map(([name, value]) => shell === 'powershell' ? `$env:${name} = ${quote(value)}` : `export ${name}=${quote(value)}`).join('\n')
}

/** Settings › Local API: how the terminal and coding agents use it, ready to copy. */
export function LocalApiPrograms({ view, token, copy }: { view: LocalApiView; token: string | null; copy: (text: string) => void }) {
  const t = useT()
  const key = token ?? '<token>'
  const anthropic = variables(view.shell, {
    ANTHROPIC_BASE_URL: view.anthropic_base_url, ANTHROPIC_AUTH_TOKEN: key, ANTHROPIC_MODEL: 'local',
    ANTHROPIC_DEFAULT_HAIKU_MODEL: 'local', ANTHROPIC_DEFAULT_SONNET_MODEL: 'local', ANTHROPIC_DEFAULT_OPUS_MODEL: 'local',
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: '1',
  }) + '\nclaude'
  const values: [string, string][] = [['base URL', view.base_url], ['api', 'openai-completions'], ['model id', view.model ?? '–'],
    ['context window', String(view.context_length)], ['apiKeyEnv', 'CFS_TOKEN']]
  return <div className="lapi__programs">
    <h3 className="lapi__example-title">{t('connect.programs.title')}</h3>
    <Program title={t('connect.programs.terminal')}>
      <p>{t('connect.programs.terminalHint')}</p>
      <Snippet label={t('connect.programs.terminal')} text={`${view.terminal} "${t('connect.programs.question')}"`} copy={copy} />
      <p>{t(view.shell === 'powershell' ? 'connect.programs.pipeWindows' : 'connect.programs.pipe')}</p>
    </Program>
    <Program title="Claude Code">
      <p>{t('connect.programs.claude')}</p>
      <Snippet label="Claude Code" text={anthropic} copy={copy} />
      {!token && <p>{t('connect.programs.placeholder')}</p>}
    </Program>
    <Program title={t('connect.programs.agents')}>
      <p>{t('connect.programs.agentsHint')}</p>
      <dl className="set-facts lapi__facts">
        {values.map(([name, value]) => <div key={name}><dt lang="en" translate="no">{name}</dt><dd><code className="lapi__code">{value}</code></dd></div>)}
      </dl>
      <Snippet label={t('connect.programs.agents')} text={variables(view.shell, { CFS_TOKEN: key, DSH_TELEMETRY_MODE: 'DISABLED' })} copy={copy} />
      {!token && <p>{t('connect.programs.placeholder')}</p>}
    </Program>
    <p className="set-row__hint">{t('connect.programs.honest', { pages: formatNumber(pagesIn(view.context_length)) })}</p>
  </div>
}

function Program({ title, children }: { title: string; children: ReactNode }) {
  return <details className="lapi__program"><summary>{title}</summary>{children}</details>
}

function Snippet({ label, text, copy }: { label: string; text: string; copy: (text: string) => void }) {
  const t = useT()
  const id = useId()
  return <div className="lapi__snippet">
    <pre id={id} className="lapi__pre" tabIndex={0} role="region" aria-label={label} translate="no"><code>{text}</code></pre>
    <button type="button" className="btn btn--ghost btn--xs" aria-describedby={id} onClick={() => copy(text)}>
      <Copy width={13} height={13} aria-hidden /> {t('connect.programs.copy')}</button>
  </div>
}
