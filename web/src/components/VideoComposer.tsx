import { useCallback, useEffect, useEffectEvent, useRef, useState } from 'react'
import { ArrowUp, ChevronDown, Dices, ImagePlus, Images, Monitor, Music, RectangleHorizontal, RectangleVertical, RotateCcw, Square, Timer, Upload, WandSparkles, X } from 'lucide-react'
import { videosApi, type VideoModel } from '../api/videos'
import { imageThumbUrl } from '../api/client'
import type { StudioImage } from '../api/types'
import { formatNumber, t, useT } from '../i18n'
import { approx, randomSeed, roughly, strengthText } from '../lib/format'
import { useFoldingBar } from '../lib/foldingBar'
import { englishFieldProps, promptLang } from '../lib/promptTools'
import { useDock } from '../lib/underlap'
import { useUnsaved } from '../lib/unsaved'
import { CLIP_SIZES, EACH, FILM_PICTURES, FILM_SECONDS, FILM_SIZES, LONG_CLIP, filmSeconds, firstWords, guessClip, loadVideoDraft, nameFor, nextPart, ownName, roughClip, saveVideoDraft, sizeFor, type VideoDraft } from '../lib/videoDraft'
import { errorText } from '../state/studio'
import { putVideo, useVideos, type VideoStart } from '../state/videos'
import { DictateChip } from './Dictation'
import { ChipMenu, type MenuEntry } from './ChatExtras'
import { FilePicker } from './FileField'
import { FilmStrip, type FilmPicture } from './FilmStrip'
import { PHOTO_ACCEPT } from './ImageExtras'
import { PicturePick } from './PicturePick'
import { VideoMissing } from './VideoMissing'
import { ErrorNote, IconButton, Kbd, Segmented, Spinner, cx, modKey, useAnnounce, useToast, useToastClearance } from './ui'

const CHIP = { width: 15, height: 15, strokeWidth: 1.75, 'aria-hidden': true } as const
const SONGS = 'audio/*,.mp3,.m4a,.wav,.ogg,.flac'
const isPicture = (f: File) => f.type.startsWith('image/') || /\.(heic|heif)$/i.test(f.name)
const isSong = (f: File) => f.type.startsWith('audio/') || /\.(mp3|m4a|wav|ogg|flac)$/i.test(f.name)

/** What a clip begins with: how it is ordered, and what the person sees of it. */
interface First {
  send: { image_id: string } | { picture: string } | { from_video: string } | { start_of: string }
  url: string | null
  /** Where it comes from, if it is not simply a picture. */
  text?: string
  /** What the clip is called that goes on from a video. */
  name?: string
}
interface Song {
  send: { music: string } | { music_of: string }
  name: string
}

/** The start number, as typed or `taken` from an earlier clip to change it: that one is shown, and counts once. */
interface Seed {
  value: string
  taken?: boolean
}

/** The middle of a file: what its name says without the ending. */
const nameOf = (file: File) => file.name.replace(/\.[^.]+$/, '')

export interface VideoComposerProps {
  active: boolean
  compact: boolean
  firstRun: boolean
  focus: number
  start: { seq: number; start: VideoStart } | null
  onWay: (way: VideoDraft['way']) => void
  onOrdered: () => void
}

/** Below the list: what the next video is made from. Two ways, a clip from a model and a film from pictures. */
export function VideoComposer({ active, compact, firstRun, focus, start, onWay, onOrdered }: VideoComposerProps) {
  const tr = useT()
  const [draft, setDraft] = useState(loadVideoDraft)
  const [first, setFirst] = useState<First | null>(null)
  const [seed, setSeed] = useState<Seed>({ value: '' })
  const [pictures, setPictures] = useState<FilmPicture[]>([])
  const [song, setSong] = useState<Song | null>(null)
  const [hearing, setHearing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const loaded = useVideos((s) => s.loaded)
  const models = useVideos((s) => s.models)
  const videos = useVideos((s) => s.videos)
  const blocked = useVideos((s) => s.blocked)
  const wrap = useRef<HTMLDivElement>(null)
  useDock(wrap)
  useToastClearance(wrap, active, firstRun)
  const patch = useCallback((change: Partial<VideoDraft>) => setDraft((d) => ({ ...d, ...change })), [])
  const toast = useToast()
  // only the words are kept (videoDraft.ts)
  useUnsaved(pictures.length > 0 || !!song)

  useEffect(() => {
    const later = window.setTimeout(() => saveVideoDraft(draft), 300)
    return () => window.clearTimeout(later)
  }, [draft])
  useEffect(() => onWay(draft.way), [draft.way, onWay])

  const addSong = async (file: File | undefined) => {
    if (!file) return
    setError(null)
    setHearing(true)
    try {
      const { music } = await videosApi.music(file)
      setSong({ send: { music }, name: nameOf(file) })
    } catch (err) {
      setError(errorText(err))
    } finally {
      setHearing(false)
    }
  }

  // "Video from this picture" in the gallery, "Continue" and "Change" at a video
  const take = useEffectEvent((s: VideoStart) => {
    setError(null)
    // what stood there and was not sent can come back, as in the image area
    const film = s.like?.kind === 'film'
    const words = s.prompt ?? s.like?.prompt
    if (film ? pictures.length > 0 || !!song || !!draft.title.trim() : words !== undefined && (!!draft.prompt.trim() && draft.prompt !== words || !!s.like && !!first)) {
      toast(tr(film ? 'video.film.replaced' : 'shell.app.promptReplaced'), 'neutral', {
        label: tr('common.action.undo'),
        onClick: () => { setDraft(draft); setFirst(first); setSeed(seed); setPictures(pictures.filter((p) => p.id)); setSong(song) },
      })
    }
    if (seed.taken) setSeed({ value: '' })
    if ((s.image || s.video) && models.find((m) => m.id === draft.model)?.text_only) patch({ model: models.find((m) => !m.text_only)?.id ?? draft.model })
    if (s.way) patch({ way: s.way })
    if (s.prompt) patch({ way: 'clip', prompt: s.prompt, named: null })
    if (s.film?.length) {
      patch({ way: 'film' })
      if (pictures.length + s.film.length > FILM_PICTURES) toast(tr('video.film.tooMany', { max: FILM_PICTURES }))
      setPictures((all) => [...all, ...s.film!.map((p) => ({ key: crypto.randomUUID(), id: p.id, url: p.url }))].slice(0, FILM_PICTURES))
    }
    if (s.song) {
      patch({ way: 'film' })
      void addSong(s.song)
    }
    if (s.image) {
      patch({ way: 'clip', size: sizeFor(s.image.width, s.image.height) })
      setFirst({ send: { image_id: s.image.id }, url: s.image.url })
    }
    if (s.video) {
      const { id, title, width, height, size, prompt } = s.video
      setDraft((d) => {
        // words that were sent stay in the field, and say what happens in another clip
        const own = d.prompt.trim() && !videos.some((v) => v.prompt === d.prompt.trim())
        return { ...d, way: 'clip', size: (CLIP_SIZES as readonly string[]).includes(size) ? size : sizeFor(width, height), ...(!own && prompt && { prompt, named: null }) }
      })
      setFirst({ send: { from_video: id }, url: `/api/videos/${id}/last`, text: tr('video.start.fromVideo', { title }), name: nextPart(title) })
    }
    if (s.like?.kind === 'film' && s.like.film) {
      const film = s.like.film
      patch({ way: 'film', title: s.like.title, filmSize: (FILM_SIZES as readonly string[]).includes(s.like.size) ? s.like.size : draft.filmSize, each: film.seconds, motion: film.motion, fade: film.fade })
      setPictures(film.images.map((p) => ({ key: crypto.randomUUID(), ...p })))
      setSong(film.music ? { send: { music_of: s.like.id }, name: tr('video.film.sameMusic') } : null)
    } else if (s.like) {
      const v = s.like
      const name = ownName(v)
      patch({ way: 'clip', prompt: v.prompt, named: name ? { of: v.prompt, name } : null, size: v.size, length: v.length ?? draft.length, strength: v.strength ?? draft.strength, model: v.model ?? '' })
      setSeed(v.seed == null ? { value: '' } : { value: String(v.seed), taken: true })
      setFirst(v.start_url ? { send: { start_of: v.id }, url: v.start_url, text: tr('video.start.again', { title: v.title }) } : null)
    }
  })
  const seq = start?.seq
  useEffect(() => { if (start) take(start.start) }, [seq]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (focus && active) requestAnimationFrame(() => document.getElementById(draft.way === 'film' ? 'video-title' : 'video-prompt')?.focus({ preventScroll: true }))
  }, [focus]) // eslint-disable-line react-hooks/exhaustive-deps

  const shared = { draft, patch, compact, error, setError, onOrdered }
  return (
    <div className="composer-wrap composer-wrap--image video-composer" ref={wrap}>
      {blocked ? (
        <p className="composer-warn" role="status">{blocked}</p>
      ) : (
        <>
          <div className="video-way">
            <Segmented
              name="video-way"
              size="sm"
              label={tr('video.way.label')}
              value={draft.way}
              onChange={(way) => { setError(null); patch({ way }) }}
              options={[
                { value: 'clip', label: tr('video.way.clip') },
                { value: 'film', label: tr('video.way.film') },
              ]}
            />
          </div>
          {draft.way === 'film' ? (
            <FilmForm {...shared} pictures={pictures} setPictures={setPictures} song={song} setSong={setSong} addSong={addSong} hearing={hearing} />
          ) : loaded && !models.length ? (
            <VideoMissing active={active} onFilm={() => patch({ way: 'film' })} />
          ) : (
            <ClipForm {...shared} models={models} first={first} setFirst={setFirst} seed={seed} setSeed={setSeed} firstRun={firstRun} />
          )}
        </>
      )}
    </div>
  )
}

interface FormProps {
  draft: VideoDraft
  patch: (change: Partial<VideoDraft>) => void
  compact: boolean
  error: string | null
  setError: (error: string | null) => void
  onOrdered: () => void
}

/** Takes files dropped anywhere on the form. */
function useDrop(onFiles: (files: File[]) => void) {
  const [over, setOver] = useState(false)
  return {
    over,
    drop: {
      onDragOver: (e: React.DragEvent) => {
        if (![...e.dataTransfer.items].some((i) => i.kind === 'file')) return
        e.preventDefault()
        e.dataTransfer.dropEffect = 'copy'
        setOver(true)
      },
      onDragLeave: (e: React.DragEvent) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver(false) },
      onDrop: (e: React.DragEvent) => {
        setOver(false)
        if (!e.dataTransfer.types.includes('Files')) return
        // always: otherwise the browser opens the file and Studio leaves the tab
        e.preventDefault()
        onFiles([...e.dataTransfer.files])
      },
    },
  }
}

/** For pictures that are gone: the browser holds what `createObjectURL` named until then. */
const free = (...urls: (string | null | undefined)[]) => urls.forEach((url) => { if (url?.startsWith('blob:')) URL.revokeObjectURL(url) })

const withKeys = (go: () => void) => (e: React.KeyboardEvent) => {
  if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && !e.nativeEvent.isComposing) {
    e.preventDefault()
    go()
  }
}

function GoButton({ compact, busy, disabled, label }: { compact: boolean; busy: boolean; disabled: boolean; label: string }) {
  return compact ? (
    <button type="submit" className="send" aria-label={label} title={label} disabled={disabled}>
      {busy ? <Spinner size={16} /> : <ArrowUp width={18} height={18} aria-hidden strokeWidth={2.25} />}
    </button>
  ) : (
    <button type="submit" className="btn btn--primary composer__go" disabled={disabled}>
      <span className="composer__go-label">
        {busy && <Spinner size={15} />}
        {label}
      </span>
      <span className="btn__kbd" aria-hidden>
        <Kbd>{modKey()}</Kbd>
        <Kbd>↵</Kbd>
      </span>
    </button>
  )
}

const shapeIcon = (size: string) => {
  const [w, h] = size.split('x').map(Number)
  return w === h ? <Square {...CHIP} /> : w > h ? <RectangleHorizontal {...CHIP} /> : <RectangleVertical {...CHIP} />
}
const SIZE_NAMES: Record<string, () => string> = {
  '832x512': () => t('video.size.wide'), '512x832': () => t('video.size.tall'), '512x512': () => t('video.size.square'),
  '640x384': () => t('video.size.wideFast'), '384x640': () => t('video.size.tallFast'),
  '1920x1080': () => t('video.size.wide'), '1080x1920': () => t('video.size.tall'), '1080x1080': () => t('video.size.square'),
}

function SizeChip({ sizes, value, onChange }: { sizes: readonly string[]; value: string; onChange: (size: string) => void }) {
  const tr = useT()
  const items: MenuEntry[] = sizes.map((size) => ({
    key: size, label: SIZE_NAMES[size](), hint: size.replace('x', ' × '), icon: shapeIcon(size), checked: size === value, onSelect: () => onChange(size),
  }))
  return <ChipMenu icon={shapeIcon(value)} text={SIZE_NAMES[value]()} label={`${tr('video.size.label')}: ${SIZE_NAMES[value]()}`} items={items} className="chip--shape" />
}

/* ---------- a clip from a video model ---------- */

function ideas() {
  return [
    { label: t('video.ideas.seaLabel'), text: t('video.ideas.seaText') },
    { label: t('video.ideas.coffeeLabel'), text: t('video.ideas.coffeeText') },
    { label: t('video.ideas.cityLabel'), text: t('video.ideas.cityText') },
    { label: t('video.ideas.catLabel'), text: t('video.ideas.catText') },
  ]
}

function ClipForm({ draft, patch, compact, error, setError, onOrdered, models, first, setFirst, seed, setSeed, firstRun }: FormProps & {
  models: VideoModel[]
  first: First | null
  setFirst: (first: First | null) => void
  seed: Seed
  setSeed: (seed: Seed) => void
  firstRun: boolean
}) {
  const tr = useT()
  const announce = useAnnounce()
  const field = useRef<HTMLTextAreaElement>(null)
  const bar = useRef<HTMLDivElement>(null)
  const files = useRef<HTMLInputElement>(null)
  useFoldingBar(bar)
  const [reading, setReading] = useState(false)
  const [picking, setPicking] = useState(false)
  const [busy, setBusy] = useState(false)
  // a start number taken from a clip opens the settings, also if they were closed before
  const [chosen, setMore] = useState<{ open: boolean; seed: Seed } | null>(null)
  const more = !!seed.taken && chosen?.seed !== seed || !!chosen?.open
  const count = (value: string) => { setSeed({ value }); setMore({ open: true, seed }) }
  const [writing, setWriting] = useState<AbortController | null>(null)
  const [before, setBefore] = useState<Pick<VideoDraft, 'prompt' | 'named'> | null>(null)
  const guide = useVideos((s) => s.guide)

  const model = models.find((m) => m.id === draft.model) ?? models[0]
  const lengths = model?.lengths ?? [2]
  // the nearest length this model can make
  const length = lengths.includes(draft.length) ? draft.length : lengths.reduce((a, b) => (Math.abs(b - draft.length) < Math.abs(a - draft.length) ? b : a))
  const begins = first && !model?.text_only ? first : null
  const guess = model ? guessClip(model, draft.size, length, !!begins) : null
  const rough = guess || !model ? null : roughClip(guide, model.id, draft.size, length)
  const time = guess ? tr('video.hint.takes', { time: approx(guess) }) : rough ? tr('video.hint.rough', { time: roughly(rough) }) : null
  const long = Math.max(guess ?? 0, rough ?? 0) >= LONG_CLIP
  const can = !!model && !!draft.prompt.trim() && !busy && !reading && !writing

  useEffect(() => () => writing?.abort(), [writing])

  const begin = (next: First | null) => {
    free(first?.url)
    setFirst(next)
  }
  const readFile = async (file: File | undefined) => {
    if (!file) return
    setError(null)
    setReading(true)
    try {
      const { picture, width, height } = await videosApi.picture(file)
      patch({ size: sizeFor(width, height) })
      begin({ send: { picture }, url: URL.createObjectURL(file) })
      field.current?.focus({ preventScroll: true })
    } catch (err) {
      setError(errorText(err))
    } finally {
      setReading(false)
    }
  }
  const choose = ([img]: StudioImage[]) => {
    setPicking(false)
    patch({ size: sizeFor(img.width, img.height) })
    begin({ send: { image_id: img.id }, url: imageThumbUrl(img) })
    requestAnimationFrame(() => field.current?.focus({ preventScroll: true }))
  }
  const go = async () => {
    if (!can) return
    setError(null)
    setBusy(true)
    const name = begins?.name ?? nameFor(draft)
    try {
      putVideo(await videosApi.clip({
        prompt: draft.prompt.trim(), model: model.id, size: draft.size, length,
        ...(name && { title: name.slice(0, 200) }),
        ...(seed.value && { seed: Number(seed.value) }),
        ...begins?.send,
        ...(begins && model.template && { strength: draft.strength }),
      }))
      if (seed.taken) setSeed({ value: '' })
      announce(tr('video.act.ordered'))
      onOrdered()
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }
  const improve = async () => {
    const stop = new AbortController()
    setWriting(stop)
    setError(null)
    const words = { prompt: draft.prompt, named: draft.named }
    try {
      const { prompt } = await videosApi.idea(words.prompt, stop.signal)
      patch({ prompt, named: { of: prompt, name: nameFor(draft) || firstWords(words.prompt) } })
      setBefore(words)
    } catch (err) {
      if (!stop.signal.aborted) setError(errorText(err))
    } finally {
      setWriting(null)
      requestAnimationFrame(() => field.current?.focus({ preventScroll: true }))
    }
  }
  const { over, drop } = useDrop((all) => void readFile(all.find(isPicture)))
  const startItems: MenuEntry[] = [
    { key: 'gallery', label: tr('video.start.gallery'), icon: <Images {...CHIP} />, onSelect: () => setPicking(true) },
    { key: 'file', label: tr('video.start.file'), icon: <Upload {...CHIP} />, onSelect: () => files.current?.click() },
    ...(first ? [{ key: 'none', label: tr('video.start.remove'), icon: <X {...CHIP} />, separated: true, onSelect: () => begin(null) }] : []),
  ]
  const parts = (seconds: number) => (model?.text_only ? 1 : Math.ceil(seconds / 2))
  const lengthItems: MenuEntry[] = lengths.map((n) => ({
    key: String(n), label: tr('video.length.seconds', { count: n }), hint: parts(n) > 1 ? tr('video.length.parts', { parts: parts(n) }) : undefined,
    checked: n === length, onSelect: () => patch({ length: n }),
  }))
  const german = !!draft.prompt.trim() && promptLang(draft.prompt) === 'de'

  return (
    <>
      {error && <div className="composer-error"><ErrorNote>{error}</ErrorNote></div>}
      {before != null && !writing && (
        <p className="composer-info">
          <button type="button" className="link-btn link-btn--muted" onClick={() => { patch(before); setBefore(null) }}>
            <RotateCcw width={13} height={13} aria-hidden /> {tr('video.idea.back')}
          </button>
        </p>
      )}
      {model?.template && parts(length) > 1 && <p className="composer-info">{tr('video.hint.scenes')}</p>}
      {long && (
        <div className="composer-warn">
          <span>{tr('video.hint.long', { time: time ?? '' })}</span>
          <button type="button" className="link-btn composer-warn__more" onClick={() => patch({ way: 'film' })}>{tr('video.way.film')}</button>
        </div>
      )}
      <form
        className={cx('composer composer--image', over && 'is-dropping')}
        onSubmit={(e) => { e.preventDefault(); void go() }}
        onKeyDown={withKeys(() => void go())}
        {...drop}
      >
        {(first || reading) && (
          <div className="video-first" role="group" aria-label={tr('video.start.title')}>
            <span className="video-first__pic">
              {reading ? <Spinner size={16} /> : first?.url ? <img src={first.url} alt="" onError={(e) => { e.currentTarget.hidden = true }} /> : <ImagePlus {...CHIP} />}
            </span>
            <span className="video-first__text">
              {reading ? tr('video.start.reading') : model?.text_only ? tr('video.start.textOnly', { name: model.name })
                : model?.template ? [first?.text, tr('video.start.template')].filter(Boolean).join(' ') : first?.text ?? tr('video.start.fromPicture')}
            </span>
            {!reading && (
              <IconButton label={tr('video.start.remove')} size="sm" onClick={() => begin(null)}>
                <X width={15} height={15} strokeWidth={1.75} aria-hidden />
              </IconButton>
            )}
          </div>
        )}
        <label htmlFor="video-prompt" className="sr-only">{tr('video.field.prompt')}</label>
        <textarea
          id="video-prompt"
          ref={field}
          className={cx('composer__input', writing && 'is-streaming')}
          rows={2}
          maxLength={3000}
          value={draft.prompt}
          readOnly={!!writing}
          aria-busy={!!writing}
          {...englishFieldProps(draft.prompt)}
          placeholder={tr(begins ? 'video.field.placeholderStart' : compact ? 'video.field.placeholderShort' : 'video.field.placeholder')}
          onChange={(e) => { patch({ prompt: e.target.value }); setBefore(null) }}
          onPaste={(e) => {
            const file = [...e.clipboardData.files].find(isPicture)
            if (!file) return
            e.preventDefault()
            void readFile(file)
          }}
        />
        {more && (
          <div className="composer__opts image-more" id="video-options" role="group" aria-label={tr('video.more.show')}>
            {models.length > 1 && (
              <div className="image-more__row">
                <label className="image-more__name" htmlFor="video-model">{tr('video.more.model')}</label>
                <select id="video-model" className="input image-more__field" value={model?.id} onChange={(e) => patch({ model: e.target.value })}>
                  {models.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
                </select>
                <p className="image-more__note">{tr('video.more.modelNote')}</p>
              </div>
            )}
            {begins && model.template && (
              <div className="image-more__row">
                <label className="image-more__name" htmlFor="video-strength">{tr('video.more.strength')}: {strengthText(draft.strength)}</label>
                <input id="video-strength" type="range" className="image-more__field" min={0.3} max={0.9} step={0.05} value={draft.strength} onChange={(e) => patch({ strength: Number(e.target.value) })} />
                <p className="image-more__note">{tr('video.more.strengthNote')}</p>
              </div>
            )}
            <div className="image-more__row">
              <label className="image-more__name" htmlFor="video-seed">{tr('video.more.seed')}</label>
              <span className="chip-seed">
                <input id="video-seed" className="chip-seed__input" inputMode="numeric" maxLength={10} value={seed.value} placeholder={tr('video.more.random')} onChange={(e) => count(e.target.value.replace(/\D/g, ''))} />
                <IconButton label={tr('video.more.random')} size="sm" onClick={() => count(String(randomSeed()))}>
                  <Dices width={14} height={14} strokeWidth={1.75} aria-hidden />
                </IconButton>
              </span>
              <p className="image-more__note">{tr('video.more.seedNote')}</p>
            </div>
          </div>
        )}
        <div className="composer__bar composer__bar--image" ref={bar}>
          {!model?.text_only && (
            <ChipMenu icon={<ImagePlus {...CHIP} />} text={tr(first ? 'video.start.change' : 'video.start.button')} label={tr('video.start.button')} items={startItems} on={!!first} className="chip--collapse" />
          )}
          <FilePicker picker={files} accept={PHOTO_ACCEPT} onFiles={([file]) => void readFile(file)} />
          <SizeChip sizes={CLIP_SIZES} value={draft.size} onChange={(size) => patch({ size })} />
          <ChipMenu icon={<Timer {...CHIP} />} text={`${length} s`} label={`${tr('video.length.label')}: ${tr('video.length.seconds', { count: length })}`} items={lengthItems} />
          {writing ? (
            <button type="button" className="chip is-on" onClick={() => writing.abort()}>
              <Square width={11} height={11} fill="currentColor" aria-hidden />
              <span className="chip-label">{tr('video.idea.cancel')}</span>
            </button>
          ) : draft.prompt.trim() ? (
            <button type="button" className="chip" title={tr('video.idea.title')} onClick={() => void improve()}>
              <WandSparkles {...CHIP} />
              <span className="chip-label">{tr('video.idea.button')}</span>
            </button>
          ) : null}
          <span className="composer__gap" />
          <DictateChip inputRef={field} onInsert={(change) => patch({ prompt: change(field.current?.value ?? '') })} disabled={!!writing} label={tr('video.dictate')} />
          <GoButton compact={compact} busy={busy} disabled={!can} label={tr('video.make.clip')} />
        </div>
      </form>
      <p className="composer-hint">
        <span role="status">
          {writing ? tr('video.idea.working')
            : model ? `${model.name} · ${time ?? tr('video.hint.unknown')}` : ''}
          {german && !writing && ` · ${tr('video.hint.german')}`}
        </span>
        <button type="button" className="link-btn link-btn--muted image-more__toggle" aria-expanded={more} aria-controls={more ? 'video-options' : undefined} onClick={() => setMore({ open: !more, seed })}>
          {tr(more ? 'video.more.hide' : 'video.more.show')}
          <ChevronDown width={13} height={13} aria-hidden className={cx('image-more__chev', more && 'is-open')} />
        </button>
      </p>
      {firstRun && !draft.prompt && (
        <div className="suggest-row" role="group" aria-label={tr('video.ideas.label')}>
          {ideas().map((idea) => (
            <button key={idea.label} type="button" className="suggest" title={idea.text} onClick={() => { patch({ prompt: idea.text, named: null }); field.current?.focus({ preventScroll: true }) }}>
              {idea.label}
            </button>
          ))}
        </div>
      )}
      {picking && <PicturePick many={false} onTake={choose} onFiles={([file]) => { setPicking(false); void readFile(file) }} onClose={() => setPicking(false)} />}
    </>
  )
}

/* ---------- a film from pictures, without a model ---------- */

function FilmForm({ draft, patch, compact, error, setError, onOrdered, pictures, setPictures, song, setSong, addSong, hearing }: FormProps & {
  pictures: FilmPicture[]
  setPictures: React.Dispatch<React.SetStateAction<FilmPicture[]>>
  song: Song | null
  setSong: (song: Song | null) => void
  addSong: (file: File | undefined) => Promise<void>
  /** The server reads the song. */
  hearing: boolean
}) {
  const tr = useT()
  const announce = useAnnounce()
  const toast = useToast()
  const bar = useRef<HTMLDivElement>(null)
  const files = useRef<HTMLInputElement>(null)
  const songs = useRef<HTMLInputElement>(null)
  useFoldingBar(bar)
  const [picking, setPicking] = useState(false)
  const [busy, setBusy] = useState(false)
  const seconds = filmSeconds(pictures.length, draft.each, draft.fade)
  const tooLong = seconds > FILM_SECONDS
  const reading = pictures.some((p) => !p.id)
  const can = pictures.length > 0 && !tooLong && !busy && !reading && !hearing

  /** Room for `wanted` more pictures; says so when some of them do not fit. */
  const fitting = <T,>(wanted: T[]): T[] => {
    const room = Math.max(0, FILM_PICTURES - pictures.length)
    if (wanted.length > room) toast(tr('video.film.tooMany', { max: FILM_PICTURES }))
    return wanted.slice(0, room)
  }
  const keep = (next: FilmPicture[]) => {
    free(...pictures.filter((p) => !next.includes(p)).map((p) => p.url))
    setPictures(next)
  }
  const addFiles = async (all: File[]) => {
    setError(null)
    const chosen = fitting(all.filter(isPicture)).map((file) => ({ key: crypto.randomUUID(), file, url: URL.createObjectURL(file) }))
    setPictures((now) => [...now, ...chosen.map(({ key, url }) => ({ key, id: null, url }))])
    // one after the other: a holiday has many pictures, and each one is read completely
    for (const { key, file } of chosen) {
      try {
        const { picture } = await videosApi.picture(file)
        setPictures((now) => now.map((p) => (p.key === key ? { ...p, id: 'upload:' + picture } : p)))
      } catch (err) {
        setPictures((now) => now.filter((p) => p.key !== key))
        setError(`${file.name}: ${errorText(err)}`)
      }
    }
  }
  const go = async () => {
    if (!can) return
    setError(null)
    setBusy(true)
    try {
      putVideo(await videosApi.film({
        images: pictures.map((p) => p.id!), size: draft.filmSize, seconds: draft.each, motion: draft.motion, fade: draft.fade, title: draft.title.trim(), ...song?.send,
      }))
      announce(tr('video.act.orderedFilm'))
      free(...pictures.map((p) => p.url))
      setPictures((now) => now.filter((p) => !pictures.includes(p)))
      setSong(null)
      patch({ title: '' })
      onOrdered()
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }
  const { over, drop } = useDrop((all) => {
    const pics = all.filter(isPicture)
    if (pics.length) void addFiles(pics)
    else void addSong(all.find(isSong))
  })
  const eachItems: MenuEntry[] = EACH.map((n) => ({ key: String(n), label: tr('video.length.seconds', { count: n }), checked: n === draft.each, onSelect: () => patch({ each: n }) }))

  return (
    <>
      {error && <div className="composer-error"><ErrorNote>{error}</ErrorNote></div>}
      <form
        className={cx('composer composer--image', over && 'is-dropping')}
        onSubmit={(e) => { e.preventDefault(); void go() }}
        onKeyDown={withKeys(() => void go())}
        {...drop}
      >
        <FilmStrip pictures={pictures} onChange={keep} onGallery={() => setPicking(true)} onFiles={() => files.current?.click()} />
        <FilePicker picker={files} accept={PHOTO_ACCEPT} multiple onFiles={(all) => void addFiles(all)} />
        <FilePicker picker={songs} accept={SONGS} onFiles={([file]) => void addSong(file)} />
        <label htmlFor="video-title" className="sr-only">{tr('video.field.name')}</label>
        <input id="video-title" className="composer__input video-title-field" maxLength={120} value={draft.title} placeholder={tr('video.field.namePlaceholder')} onChange={(e) => patch({ title: e.target.value })} />
        <div className="composer__bar composer__bar--image" ref={bar}>
          <SizeChip sizes={FILM_SIZES} value={draft.filmSize} onChange={(filmSize) => patch({ filmSize })} />
          <ChipMenu icon={<Timer {...CHIP} />} text={tr('video.film.each', { n: formatNumber(draft.each) })} label={tr('video.film.eachLabel')} items={eachItems} />
          <button type="button" className={cx('chip chip--collapse', draft.motion && 'is-on')} aria-pressed={draft.motion} title={tr('video.film.motionNote')} onClick={() => patch({ motion: !draft.motion })}>
            <Monitor {...CHIP} />
            <span className="chip-label">{tr('video.film.motion')}</span>
          </button>
          <button type="button" className={cx('chip chip--collapse', draft.fade && 'is-on')} aria-pressed={draft.fade} title={tr('video.film.fadeNote')} onClick={() => patch({ fade: !draft.fade })}>
            <Images {...CHIP} />
            <span className="chip-label">{tr('video.film.fade')}</span>
          </button>
          {song ? (
            <button type="button" className="chip is-on video-song" aria-label={tr('video.film.musicRemove', { name: song.name })} title={tr('video.film.musicRemove', { name: song.name })} onClick={() => setSong(null)}>
              <Music {...CHIP} />
              <span className="chip-label">{song.name}</span>
              <X width={13} height={13} aria-hidden />
            </button>
          ) : (
            <button type="button" className="chip chip--collapse" disabled={hearing} title={tr('video.film.musicTitle')} onClick={() => songs.current?.click()}>
              {hearing ? <Spinner size={14} label={tr('video.film.musicReading')} /> : <Music {...CHIP} />}
              <span className="chip-label">{tr('video.film.music')}</span>
            </button>
          )}
          <span className="composer__gap" />
          <GoButton compact={compact} busy={busy} disabled={!can} label={tr('video.make.film')} />
        </div>
      </form>
      <p className="composer-hint" role="status">
        {tooLong ? tr('video.film.tooLong') : pictures.length ? tr('video.film.sum', { count: pictures.length, time: approx(seconds) }) : ''}
      </p>
      {picking && (
        <PicturePick
          many
          onTake={(images) => {
            setPicking(false)
            const taken = fitting(images)
            setPictures((now) => [...now, ...taken.map((img) => ({ key: crypto.randomUUID(), id: img.id, url: imageThumbUrl(img) }))])
            requestAnimationFrame(() => document.getElementById('film-add')?.focus())
          }}
          onFiles={(all) => { setPicking(false); void addFiles(all) }}
          onClose={() => setPicking(false)}
        />
      )}
    </>
  )
}
