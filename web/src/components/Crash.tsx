import { Component, type ReactNode } from 'react'
import { t } from '../i18n'

/**
 * An error while drawing would leave an empty window: say so, and offer a way on. With `tool`, the
 * name of one tool in the workspace, only its place says so: the others go on with what is open there.
 */
export class Crash extends Component<{ children: ReactNode; tool?: string }, { error?: unknown }> {
  state: { error?: unknown } = {}

  static getDerivedStateFromError(error: unknown) {
    return { error: error ?? 'unknown' }
  }

  render() {
    const { error } = this.state
    const { children, tool } = this.props
    if (error === undefined) return children
    const details = (
      <details>
        <summary>{t('common.crash.details')}</summary>
        <pre tabIndex={0}>{error instanceof Error ? `${error.name}: ${error.message}` : String(error)}</pre>
      </details>
    )
    if (tool)
      return (
        <section className="crash-tool" role="alert">
          <h3>{t('common.crash.tool', { name: tool })}</h3>
          <p>{t('common.crash.toolText')}</p>
          <button type="button" className="btn btn--secondary btn--sm" onClick={() => this.setState({ error: undefined })}>
            {t('common.crash.again')}
          </button>
          {details}
        </section>
      )
    return (
      <main className="boot crash" role="alert">
        <h1>{t('common.crash.title')}</h1>
        <p>{t('common.crash.text')}</p>
        <div className="crash__ways">
          <button type="button" className="btn btn--primary" autoFocus onClick={() => window.location.reload()}>
            {t('common.crash.reload')}
          </button>
          {/* another page, in case this one fails again */}
          <a className="btn btn--secondary" href="/einstellungen">{t('common.crash.settings')}</a>
        </div>
        {details}
      </main>
    )
  }
}
