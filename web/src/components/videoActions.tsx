import { useMemo } from 'react'
import { CircleCheck, Combine, Download, ListPlus, Pencil, Play, RefreshCw, RotateCcw, Scissors, Star, StepForward, TextCursorInput, Trash2 } from 'lucide-react'
import { videosApi, type Video } from '../api/videos'
import { request } from '../api/client'
import { useT } from '../i18n'
import { openTool } from '../lib/workspaceTools'
import { errorText } from '../state/studio'
import { dropVideo, hasVideo, isWorking, loadVideos, newVideo, putVideo } from '../state/videos'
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

/**
 * A button that goes away takes the focus with it. Called before that; the answer brings the focus back to the card of
 * this video, or to the one in its place when it is gone. Nothing happens if there was none (WebKit gives a clicked
 * button no focus) or if it is somewhere else by then.
 */
export function cardFocus(id: string) {
  const cards = () => [...document.querySelectorAll<HTMLElement>('[data-card]')]
  const order = cards().map((card) => card.dataset.card)
  const at = order.indexOf(id)
  const nowhere = () => !document.activeElement || document.activeElement === document.body
  if (at < 0 || nowhere()) return () => {}
  return () => requestAnimationFrame(() => requestAnimationFrame(() => {
    if (!nowhere() && !document.activeElement!.closest('[inert]')) return
    const left = new Map(cards().map((card) => [card.dataset.card, card]))
    const card = left.get([...order.slice(at), ...order.slice(0, at).reverse()].find((one) => left.has(one)))
    const to = ['.video-card__pick', '[aria-haspopup="menu"]', 'button'].map((what) => card?.querySelector<HTMLElement>(what)).find((el) => el)
    ;(to ?? document.getElementById('video-main'))?.focus({ preventScroll: true })
  }))
}

/** Everything that can be done with a video, the same in the list, in the player and in the trash. */
export function useVideoActions() {
  const t = useT()
  const toast = useToast()
  return useMemo(() => {
    const ordering = new Set<string>()
    const attempt = async (work: () => Promise<unknown>, video?: Video) => {
      const back = video && cardFocus(video.id)
      try {
        await work()
        return true
      } catch (err) {
        toast(errorText(err), 'error')
        void loadVideos()
        return false
      } finally {
        back?.()
      }
    }
    /** One after the other. What is through when one of them fails counts, and is said by `then`. */
    const each = (videos: Video[], work: (video: Video) => Promise<unknown>, then: (through: Video[]) => void) => attempt(async () => {
      const through: Video[] = []
      try {
        for (const video of videos) {
          await work(video)
          through.push(video)
        }
      } finally {
        if (through.length) then(through)
        void loadVideos()
      }
    }, videos.at(-1))
    const say = (what: 'removed' | 'restored' | 'purged', videos: Video[]) =>
      videos.length > 1 ? t(`video.act.${what}Many`, { count: videos.length }) : t(`video.act.${what}`, { title: videos[0].title })
    const restore = (...videos: Video[]) => each(videos, async (v) => putVideo(await videosApi.restore(v.id)), (back) => toast(say('restored', back)))
    return {
      restore,
      stop: (video: Video) => attempt(async () => putVideo(await videosApi.stop(video.id)), video),
      again: (video: Video, finish = false) => attempt(async () => {
        if (ordering.has(video.id)) return // a double click
        ordering.add(video.id)
        const next = await videosApi.again(video.id, finish).finally(() => ordering.delete(video.id))
        // the server takes a failed order off the list: the new one stands in its place
        if (video.state !== 'done') dropVideo(video.id)
        else if (finish) putVideo({ ...video, unfinished: false })
        putVideo(next)
        toast(t('video.act.ordered'))
      }, video),
      change: (video: Video, change: { title?: string; favorite?: boolean }) => attempt(async () => putVideo(await videosApi.change(video.id, change)), video),
      remove: (...videos: Video[]) => each(videos, async (v) => { await videosApi.remove(v.id); dropVideo(v.id) },
        (gone) => toast(say('removed', gone) + undoHint(), 'neutral', { label: t('video.act.undo'), undo: true, onClick: () => void restore(...gone) })),
      purge: (...videos: Video[]) => each(videos, (v) => videosApi.purge(v.id), (gone) => toast(say('purged', gone))),
      /** A clip and what it goes on from become one film. */
      join: (video: Video) => attempt(async () => {
        putVideo(await videosApi.join(video.id))
        toast(t('video.act.joining'))
      }, video),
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
    done && !!video.follows && hasVideo(video.follows) && { key: 'join', label: t('video.act.join'), icon: <Combine {...ICON} />, run: () => void does.join(video) },
    !isWorking(video) && !done && video.kind !== 'file' && { key: 'retry', label: t('video.act.retry'), icon: <RotateCcw {...ICON} />, run: () => void does.again(video) },
    !isWorking(video) && made && { key: 'change', label: t('video.act.change'), icon: <Pencil {...ICON} />, run: () => newVideo({ like: video }) },
    done && video.kind === 'clip' && more.models && { key: 'again', label: t('video.act.again'), icon: <RefreshCw {...ICON} />, run: () => void does.again(video) },
    done && { key: 'cut', label: t('video.act.cut'), icon: <Scissors {...ICON} />, run: () => void does.cut(video) },
    done && { key: 'download', label: t('video.act.download'), icon: <Download {...ICON} />, run: () => downloadVideo(video) },
  ]
  return acts.filter((a) => a !== false)
}

export function videoMenu(video: Video, does: VideoActions, t: ReturnType<typeof useT>, more: { models: boolean; animates: boolean }, own: { open?: () => void; rename: () => void; select: () => void }): MenuEntry[] {
  return [
    ...(own.open ? [{ key: 'play', label: t('video.act.play'), icon: <Play {...ICON} />, onSelect: own.open }] : []),
    ...videoActs(video, does, t, more).map((a) => ({ key: a.key, label: a.label, icon: a.icon, onSelect: a.run })),
    ...(video.state === 'done' ? [{
      key: 'favorite', label: t(video.favorite ? 'video.list.unfavorite' : 'video.list.favorite'), icon: <Star {...ICON} />, onSelect: () => void does.change(video, { favorite: !video.favorite }),
    }] : []),
    { key: 'rename', label: t('video.act.rename'), icon: <TextCursorInput {...ICON} />, onSelect: own.rename },
    ...(isWorking(video) ? [] : [{ key: 'select', label: t('video.act.select'), icon: <CircleCheck {...ICON} />, onSelect: own.select }]),
    { key: 'remove', label: t('video.act.remove'), icon: <Trash2 {...ICON} />, danger: true, separated: true, onSelect: () => void does.remove(video) },
  ]
}
