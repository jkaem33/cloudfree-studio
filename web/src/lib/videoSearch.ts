import type { Video } from '../api/videos'

/** Videos with every word of the search in their name or description. An empty search finds all. */
export function findVideos(videos: Video[], query: string): Video[] {
  const words = query.toLocaleLowerCase().split(/\s+/).filter(Boolean)
  return words.length ? videos.filter((v) => { const text = `${v.title} ${v.prompt}`.toLocaleLowerCase(); return words.every((w) => text.includes(w)) }) : videos
}
