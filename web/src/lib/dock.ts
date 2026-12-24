type Native = { webkit?: { messageHandlers?: { studioDock?: { postMessage: (value: number | null) => void } } } }

let last: number | null = null

/** Progress of the running job on the Dock icon of the Mac app (0 to 1, null = no bar). Does nothing in a browser. */
export function dockProgress(value: number | null) {
  const next = value == null || !Number.isFinite(value) ? null : Math.round(Math.min(1, Math.max(0, value)) * 100) / 100
  if (next === last) return
  last = next
  ;(globalThis as Native).webkit?.messageHandlers?.studioDock?.postMessage(next)
}
