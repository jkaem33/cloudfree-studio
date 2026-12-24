import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { CircleAlert, X } from 'lucide-react'
import { api } from '../api/client'
import type { ChatImage } from '../api/types'
import { keptFiles, useKeepFiles } from '../lib/attachments'
import { errorText } from '../state/studio'
import { t as translate, useT } from '../i18n'
import { IconButton, Spinner, cx, useToastHost } from './ui'

/** What the file picker offers for Qwen's eyes; the server checks the content again. */
export const IMAGE_ACCEPT = 'image/png,image/jpeg,image/webp,image/heic,image/heif,.heic,.heif'
export const IMAGE_MAX_BYTES = 40 * 1024 * 1024
export const IMAGE_MAX_COUNT = 4
const IMAGE_EXT = /\.(png|jpe?g|webp|heic|heif)$/i

export function isImageFile(file: File): boolean {
  return file.type.startsWith('image/') || IMAGE_EXT.test(file.name)
}

/** Served cleaned copy (JPEG, at most 1024 px, without EXIF/GPS). */
export function chatImageUrl(id: string): string {
  return `/api/chatbilder/${encodeURIComponent(id)}`
}

export interface ImageDraft {
  key: string
  /** Name of the unsent message it belongs to (`chatDraft`): another chat does not show it. */
  chat: string
  name: string
  state: 'uploading' | 'ready' | 'error'
  image?: ChatImage
  error?: string
  ctrl?: AbortController
  /** Local preview while uploading (only for formats the browser can show; not HEIC in Chrome). */
  preview?: string
  /** Sent with the message that is being answered: hidden, dropped once the send is through. */
  sending?: boolean
}

let seq = 0

/** Images attached in the composer of `chat`: uploaded (cleaned, shrunk) right away, sent with the message. */
export function useImageDrafts(chat: string) {
  const [drafts, setDrafts] = useState<ImageDraft[]>(() =>
    keptFiles<ChatImage>('images').map(({ chat, value }) => ({ key: `i${++seq}`, chat, name: value.name, state: 'ready', image: value })))
  useKeepFiles('images', drafts.flatMap((d) => (d.image && !d.sending ? [{ chat: d.chat, value: d.image }] : [])))
  const ref = useRef(drafts)
  ref.current = drafts

  const patch = (key: string, fn: (d: ImageDraft) => ImageDraft) => setDrafts((all) => all.map((d) => (d.key === key ? fn(d) : d)))

  // previews are object URLs: give them back when the composer goes away
  useEffect(
    () => () => {
      for (const d of ref.current) if (d.preview) URL.revokeObjectURL(d.preview)
    },
    [],
  )

  const add = useCallback((files: Iterable<File>) => {
    const list = [...files]
    const room = IMAGE_MAX_COUNT - ref.current.filter((d) => d.chat === chat && d.state !== 'error' && !d.sending).length
    const next: ImageDraft[] = []
    list.forEach((file, i) => {
      const key = `i${++seq}`
      const name = file.name || translate('chat.images.clipboardName')
      if (i >= room) {
        next.push({ key, chat, name, state: 'error', error: translate('chat.images.tooMany', { count: IMAGE_MAX_COUNT }) })
        return
      }
      if (file.size > IMAGE_MAX_BYTES) {
        next.push({ key, chat, name, state: 'error', error: translate('chat.images.tooLarge', { n: IMAGE_MAX_BYTES / 1024 / 1024 }) })
        return
      }
      const ctrl = new AbortController()
      const showable = /^image\/(png|jpeg|webp|gif)$/.test(file.type)
      const preview = showable ? URL.createObjectURL(file) : undefined
      next.push({ key, chat, name, state: 'uploading', ctrl, preview })
      api
        .uploadChatImage(file, name, ctrl.signal)
        .then((image) => patch(key, (d) => ({ ...d, state: 'ready', image, ctrl: undefined })))
        .catch((err) => {
          if (ctrl.signal.aborted) return
          patch(key, (d) => ({ ...d, state: 'error', error: errorText(err), ctrl: undefined }))
        })
    })
    setDrafts((all) => [...all, ...next])
  }, [chat])

  const remove = useCallback((key: string) => {
    const d = ref.current.find((x) => x.key === key)
    if (!d) return
    d.ctrl?.abort()
    if (d.preview) URL.revokeObjectURL(d.preview)
    // attached but not sent: the server drops its copy
    if (d.state === 'ready' && d.image) void api.discardChatImage(d.image.id).catch(() => {})
    setDrafts((all) => all.filter((x) => x.key !== key))
  }, [])

  /**
   * Sending: the ready images leave the composer at once (they show on the message). Returns
   * `done(sent)`: sent = drop them for good; otherwise (the send failed) they come back.
   */
  const take = useCallback(() => {
    const keys = new Set(ref.current.filter((d) => d.chat === chat && d.state === 'ready' && d.image && !d.sending).map((d) => d.key))
    setDrafts((all) => all.map((d) => (keys.has(d.key) ? { ...d, sending: true } : d)))
    return (sent: boolean) => {
      if (sent) {
        for (const d of ref.current) if (keys.has(d.key) && d.preview) URL.revokeObjectURL(d.preview)
        setDrafts((all) => all.filter((d) => !keys.has(d.key)))
      } else setDrafts((all) => all.map((d) => (keys.has(d.key) ? { ...d, sending: false } : d)))
    }
  }, [chat])

  /** An image the server already holds (e.g. "Discuss in chat" from the gallery), for the message `to`. */
  const adopt = useCallback((image: ChatImage, to: string) => {
    if (ref.current.some((d) => d.image?.id === image.id)) return
    setDrafts((all) => [...all, { key: `i${++seq}`, chat: to, name: image.name, state: 'ready', image }])
  }, [])

  /** Another chat goes on with the message (see `moveDraft`). */
  const move = useCallback((from: string, to: string) => setDrafts((all) => all.map((d) => (d.chat === from ? { ...d, chat: to } : d))), [])

  const shown = drafts.filter((d) => d.chat === chat && !d.sending)
  return {
    drafts: shown,
    add,
    adopt,
    remove,
    take,
    move,
    ready: shown.filter((d) => d.state === 'ready' && d.image).map((d) => d.image as ChatImage),
    uploading: shown.some((d) => d.state === 'uploading'),
  }
}

/** Attached images above the composer input: square thumbnails with ×. */
export function ComposerImages({ drafts, onRemove }: { drafts: ImageDraft[]; onRemove: (key: string) => void }) {
  const t = useT()
  if (drafts.length === 0) return null
  return (
    <ul className="composer__images" aria-label={t('chat.images.attached')}>
      {drafts.map((d) => {
        const src = d.image ? chatImageUrl(d.image.id) : d.preview
        return (
          <li key={d.key} className={cx('img-chip', d.state === 'error' && 'is-error')} title={d.state === 'error' ? undefined : d.name}>
            {d.state === 'error' ? (
              <span className="img-chip__error" role="alert">
                <CircleAlert width={14} height={14} strokeWidth={1.75} aria-hidden />
                <span>
                  <span className="img-chip__name">{d.name}</span>
                  {d.error}
                </span>
              </span>
            ) : (
              <span className="img-chip__thumb">
                {src ? <img src={src} alt={d.name} decoding="async" draggable={false} /> : null}
                {d.state === 'uploading' && (
                  <span className="img-chip__veil">
                    <Spinner size={16} label={t('chat.images.preparing', { name: d.name })} />
                  </span>
                )}
              </span>
            )}
            <IconButton label={t('chat.images.remove', { name: d.name })} size="sm" className="img-chip__remove" onClick={() => onRemove(d.key)}>
              <X width={12} height={12} aria-hidden />
            </IconButton>
          </li>
        )
      })}
    </ul>
  )
}

/** Images of an own message: thumbnails above the bubble; a click shows the image larger. */
export function MessageImages({ images, onOpen }: { images: ChatImage[]; onOpen: (image: ChatImage) => void }) {
  const t = useT()
  return (
    <div className="msg-images">
      {images.map((im) => (
        <button
          key={im.id}
          type="button"
          className="msg-image"
          onClick={() => onOpen(im)}
          aria-label={t('chat.images.enlarge', { name: im.name })}
          title={im.name}
          style={{ aspectRatio: `${im.width} / ${im.height}` }}
        >
          <img src={chatImageUrl(im.id)} alt="" loading="lazy" decoding="async" draggable={false} />
        </button>
      ))}
    </div>
  )
}

/** The image as Qwen saw it (the cleaned copy), in a dialog. */
export function ChatImageViewer({ image, onClose }: { image: ChatImage | null; onClose: () => void }) {
  const t = useT()
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  useToastHost(ref, !!image)
  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (image && !d.open) d.showModal()
    if (!image && d.open) d.close()
  }, [image])
  return (
    <dialog
      ref={ref}
      className="confirm ci-dialog"
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault()
        e.stopPropagation()
        onClose()
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') e.stopPropagation()
      }}
      onClick={(e) => {
        if (e.target === ref.current) onClose()
      }}
    >
      {image && (
        <div className="ci-dialog__box">
          <header className="ci-dialog__head">
            <h2 id={titleId} className="ci-dialog__title" title={image.name}>
              {image.name}
            </h2>
            <IconButton label={t('common.action.close')} onClick={onClose} autoFocus>
              <X width={18} height={18} aria-hidden />
            </IconButton>
          </header>
          <div className="ci-dialog__stage">
            <img src={chatImageUrl(image.id)} alt={image.name} width={image.width} height={image.height} />
          </div>
          <p className="ci-dialog__note">{t('chat.images.note', { px: String(Math.max(image.width, image.height)) })}</p>
        </div>
      )}
    </dialog>
  )
}
