import type { GalleryFilter } from './format'

/** What the gallery and the videos show stands in the address: /bild?ansicht=favoriten. */
const KEY = 'ansicht'

/** What the address asks for in this area ('/bild' or '/video'); everything when it says nothing. */
export function shelfIn(area: string): GalleryFilter {
  if (`${location.pathname}/`.indexOf(`${area}/`) !== 0) return 'alle'
  const asked = new URLSearchParams(location.search).get(KEY)
  return asked === 'favoriten' || asked === 'papierkorb' ? asked : 'alle'
}

/** Writes it into the address. `step`: Back returns to what was shown before. */
export function keepShelf(shelf: GalleryFilter, step: boolean) {
  const search = new URLSearchParams(location.search)
  if (shelf === 'alle') search.delete(KEY)
  else search.set(KEY, shelf)
  const now = `${search}` && `?${search}`
  if (now === location.search) return
  // with the workspace open its entry lies on top, and its own Back must not change
  if (step && !location.hash) history.pushState(null, '', location.pathname + now)
  else history.replaceState(history.state, '', location.pathname + now + location.hash)
}
