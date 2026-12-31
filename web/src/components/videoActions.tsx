import { useMemo } from 'react'
import { Download, ListPlus, Pencil, Play, RefreshCw, RotateCcw, Scissors, Star, StepForward, Trash2 } from 'lucide-react'
import { videosApi, type Video } from '../api/videos'
import { request } from '../api/client'
import { useT } from '../i18n'
import { openTool } from '../lib/workspaceTools'
import { errorText } from '../state/studio'
import { dropVideo, isWorking, loadVideos, newVideo, putVideo } from '../state/videos'
import type { MenuEntry } from './ChatExtras'
import { undoHint, useToast } from './ui'

const ICON = { width: 15, height: 15, strokeWidth: 1.75, 'aria-hidden': true } as const

/** Saves the file under the name of the video. */
export function downloadVideo(video: Video) {
  if (!video.url) return
  const link = document.createElement('a')
  link.href = video.url + '?download=1'
  link.download = ''
  document.body.append(link)
  link.click()
  link.remove()
}

/** The video as a file with its name, for a tool that works with files. */
export async function videoFile(video: Video, signal?: AbortSignal) {
  const blob = await (await request(video.url!, { signal })).blob()
  return new File([blob], `${video.title || 'Video'}.${video.type === 'video/webm' ? 'webm' : 'mp4'}`, { type: video.type ?? 'video/mp4' })
}

/** Everything that can be done with a video, the same in the list, in the player and in the trash. */
export function useVideoActions() {
  const t = useT()
  const toast = useToast()
  return useMemo(() => {
    const ordering = new Set<string>()
    const attempt = async (work: () => Promise<unknown>) => {
      try {
        await work()
        return true
      } catch (err) {
        toast(errorText(err), 'error')
        void loadVideos()
        return false
      }
    }
    const restore = (video: Video) => attempt(async () => {
      putVideo(await videosApi.restore(video.id))
      toast(t('video.act.restored', { title: video.title }))
      void loadVideos()
    })
    return {
      restore,
      stop: (video: Video) => attempt(async () => putVideo(await videosApi.stop(video.id))),
      again: (video: Video, finish = false) => attempt(async () => {
        if (ordering.has(video.id)) return // a double click
        ordering.add(video.id)
        const next = await videosApi.again(video.id, finish).finally(() => ordering.delete(video.id))
        // the server takes a failed order off the list: the new one stands in its place
        if (video.state !== 'done') dropVideo(video.id)
        else if (finish) putVideo({ ...video, unfinished: false })
        putVideo(next)
        toast(t('video.act.ordered'))
      }),
      change: (video: Video, change: { title?: string; favorite?: boolean }) => attempt(async () => putVideo(await videosApi.change(video.id, change))),
      remove: (video: Video) => attempt(async () => {
        await videosApi.remove(video.id)
        dropVideo(video.id)
        void loadVideos()
        toast(t('video.act.removed', { title: video.title }) + undoHint(), 'neutral', { label: t('video.act.undo'), undo: true, onClick: () => void restore(video) })
      }),
      purge: (video: Video) => attempt(async () => {
        await videosApi.purge(video.id)
        toast(t('video.act.purged', { title: video.title }))
        void loadVideos()
      }),
      /** Into the cutting room of the workspace. */
      cut: async (...videos: Video[]) => {
        try {
          const files: File[] = []
          for (const video of videos) files.push(await videoFile(video))
          // the cutting room has to be open to take the clips
          openTool('film')
          requestAnimationFrame(() => window.dispatchEvent(new CustomEvent('studio:clip', { detail: { files } })))
        } catch {
          toast(t('video.act.cutFailed'), 'error')
        }
      },
    }
  }, [t, toast])
}
export type VideoActions = ReturnType<typeof useVideoActions>

export interface VideoAct {
  key: string
  label: string
  icon: React.ReactNode
  run: () => void
  danger?: boolean
}

/** What makes sense for this video right now, the most useful first. */
export function videoActs(video: Video, does: VideoActions, t: ReturnType<typeof useT>, more: { models: boolean; animates: boolean }): VideoAct[] {
  const done = video.state === 'done' && !!video.url
  const made = video.kind === 'film' ? !!video.film?.images.length : video.kind === 'clip' && more.models
  const acts: (VideoAct | false)[] = [
    done && video.unfinished && more.models && { key: 'finish', label: t('video.act.finish'), icon: <ListPlus {...ICON} />, run: () => void does.again(video, true) },
    done && more.animates && { key: 'extend', label: t('video.act.extend'), icon: <StepForward {...ICON} />, run: () => newVideo({ video }) },
    !isWorking(video) && !done && video.kind !== 'file' && { key: 'retry', label: t('video.act.retry'), icon: <RotateCcw {...ICON} />, run: () => void does.again(video) },
    !isWorking(video) && made && { key: 'change', label: t('video.act.change'), icon: <Pencil {...ICON} />, run: () => newVideo({ like: video }) },
    done && video.kind === 'clip' && more.models && { key: 'again', label: t('video.act.again'), icon: <RefreshCw {...ICON} />, run: () => void does.again(video) },
    done && { key: 'cut', label: t('video.act.cut'), icon: <Scissors {...ICON} />, run: () => void does.cut(video) },
    done && { key: 'download', label: t('video.act.download'), icon: <Download {...ICON} />, run: () => downloadVideo(video) },
  ]
  return acts.filter((a) => a !== false)
}

export function videoMenu(video: Video, does: VideoActions, t: ReturnType<typeof useT>, more: { models: boolean; animates: boolean }, open?: () => void): MenuEntry[] {
  return [
    ...(open && video.url ? [{ key: 'play', label: t('video.act.play'), icon: <Play {...ICON} />, onSelect: open }] : []),
    ...videoActs(video, does, t, more).map((a) => ({ key: a.key, label: a.label, icon: a.icon, onSelect: a.run })),
    ...(video.state === 'done' ? [{
      key: 'favorite', label: t(video.favorite ? 'video.list.unfavorite' : 'video.list.favorite'), icon: <Star {...ICON} />, onSelect: () => void does.change(video, { favorite: !video.favorite }),
    }] : []),
    { key: 'remove', label: t('video.act.remove'), icon: <Trash2 {...ICON} />, danger: true, separated: true, onSelect: () => void does.remove(video) },
  ]
}
