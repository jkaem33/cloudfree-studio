/**
 * The feed draws only the tiles near the viewport. Whoever needs the tile of one image (the viewer
 * gives the focus back to it) asks for it here first; it is in the page two frames later.
 */
type Listener = (id: string) => void
const listeners = new Set<Listener>()

export const revealTile = (id: string) => listeners.forEach((listen) => listen(id))

export function onRevealTile(listen: Listener): () => void {
  listeners.add(listen)
  return () => void listeners.delete(listen)
}
