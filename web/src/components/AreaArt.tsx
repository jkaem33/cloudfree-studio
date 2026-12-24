/** The areas of the workspace that have a picture on its start page. */
export type Area = 'workflowTab' | 'soundTab' | 'visualTab' | 'timeline' | 'textTab' | 'learnTab'

/**
 * Small drawings of what an area is for. Neutral on purpose: green points and orange marks work in
 * progress, so neither decorates (DESIGN.md). Colours come from workspace.css.
 */
const ART: Record<Area, React.ReactNode> = {
  workflowTab: <>
    <path d="M38 28h16M82 28h8q6 0 6-6v-2M82 28h8q6 0 6 6v2" />
    <rect x="10" y="18" width="28" height="20" rx="5" /><rect x="54" y="18" width="28" height="20" rx="5" className="is-strong" />
    <rect x="84" y="6" width="24" height="14" rx="4" /><rect x="84" y="36" width="24" height="14" rx="4" />
  </>,
  soundTab: <>
    <path d="M14 25v6M24 19v18M34 12v32M44 21v14M54 8v40M64 17v22" className="is-wave" />
    <path d="M78 20h28M78 28h28M78 36h16" />
  </>,
  visualTab: <>
    <rect x="34" y="6" width="66" height="38" rx="5" /><rect x="20" y="12" width="66" height="38" rx="5" className="is-strong" />
    <circle cx="36" cy="24" r="4.5" /><path d="M22 45l18-13 11 8 14-14 19 17" />
  </>,
  timeline: <>
    <rect x="10" y="12" width="40" height="14" rx="4" className="is-strong" /><rect x="54" y="12" width="26" height="14" rx="4" />
    <rect x="22" y="32" width="50" height="14" rx="4" /><rect x="76" y="32" width="32" height="14" rx="4" />
    <path d="M62 5v46" className="is-ink" /><path d="M58 4h8l-4 5z" className="is-ink" />
  </>,
  learnTab: <>
    <rect x="26" y="8" width="58" height="34" rx="5" /><rect x="34" y="14" width="58" height="36" rx="5" className="is-strong" />
    <path d="M43 25h24M43 33h16" /><path d="M72 37l5 5 9-11" className="is-ink" />
  </>,
  textTab: <>
    <rect x="12" y="7" width="44" height="42" rx="5" /><rect x="64" y="7" width="44" height="42" rx="5" className="is-strong" />
    <path d="M20 18h28M20 26h20M20 34h28M72 18h28M72 34h28" /><path d="M72 26h22" className="is-ink" />
  </>,
}

export function AreaArt({ area }: { area: Area }) {
  return <svg className="area-art" viewBox="0 0 118 56" width="118" height="56" aria-hidden focusable="false">{ART[area]}</svg>
}
