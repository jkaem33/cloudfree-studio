import { KeepVideo } from './KeepVideo'
import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { useDraft } from '../lib/drafts'
import { compareNative, resetNative, timeRender } from '../lib/imageTiming'
import { FileField } from './FileField'
import { ModelsButton } from './ModelsButton'
import { LayerEditor } from './LayerEditor'
import { Go, More } from './ToolPane'
import { WorkText } from './WorkText'
import { api, imageUrl, request } from '../api/client'
import { errorText, useStatus, useStudio } from '../state/studio'
import { newVideo } from '../state/videos'
import { SIZES } from '../lib/format'
import { formatNumber, useT } from '../i18n'
import { fileKind, textOf } from '../lib/readFiles'
import { pace, receiveRender, type RenderProgress } from '../lib/renderStream'
import { ask, useUnsaved } from '../lib/unsaved'
import { isMacUI } from '../lib/platform'
import { toolBlocked } from '../lib/policy'
import { VIDEO_SIZE, VIDEO_SIZES, videoSizeLabel } from '../lib/videoSizes'

type Perform = (fn: (signal: AbortSignal) => Promise<void>) => Promise<void>
type Option = { profile?: string; text_only?: boolean; label?: string; edit?: boolean; steps?: number; name: string; kind: 'lora' | 'video' | 'image'; file: string; license: string; sha256: string }
type Output = { saved: boolean; /** The description it was made from. */ words: string; /** Its image editor holds layers that are not saved. */ layers?: boolean; blob: Blob; label: string; sheet: string | null; url: string; type: string; seconds: string | null }
const endpoint = '/api/workspace/render'
const PICTURES = 'image/png,image/jpeg,image/webp'
const MAX_SEED = 4294967295
const sizeOf = (key: string) => { const { w: width, h: height } = SIZES.find(s => s.key === key) || SIZES[0]; return { width, height } }
const wholeSeed = (seed: number, extra = 0) => Number.isInteger(seed) && seed >= 0 && seed + extra <= MAX_SEED

/** What the picture or clip shows. All tools of the picture area share it. */
export function Prompt({ busy, label }: { busy: boolean; label: string }) {
  const t = useT()
  const [text, put] = useDraft('work.prompt')
  const [wrong, setWrong] = useState('')
  /** The text of a dropped file goes on where the prompt ends. Pictures belong into their own fields. */
  async function take(files: File[]) {
    setWrong('')
    try {
      for (const file of files) {
        if (fileKind(file) !== 'text') throw Error(t('creative.drop.prompt'))
        const more = await textOf(file, null)
        put(now => now ? now + '\n\n' + more : more)
      }
    } catch (e) { setWrong(errorText(e)) }
  }
  return <>
    <WorkText label={label} placeholder={t('work.input.promptExample')} rows={3} value={text} put={change => { setWrong(''); put(change) }} take={files => void take(files)} dropOnly disabled={busy} listen />
    {wrong && <p role="alert">{wrong}</p>}
  </>
}

const PROFILE = 'studio.imageProfile'
interface Tuning { size: string; seed: number; count: number; when: string; detail: number; denoise: number; steps: number; guidance: number }
function storedTuning(): { now: Tuning; raw: string } {
  const now: Tuning = { size: 'quer', seed: 42, count: 1, when: '', detail: 0, denoise: 0, steps: 0, guidance: 0 }
  try {
    const raw = localStorage.getItem(PROFILE)
    const p = JSON.parse(raw || 'null')
    if (raw && SIZES.some(s => s.key === p.size) && Number.isInteger(p.seed) && [1, 2, 3, 4].includes(p.count) && ['', 'netzteil', 'nacht'].includes(p.when)) {
      const safe = (v: number, min: number, max: number) => Number.isInteger(v) && v >= min && v <= max ? v : 0
      // A profile with `quality` was tuned for the former, slower model: its steps and guidance do not fit
      const fits = !('quality' in p)
      return { raw, now: { size: p.size, seed: p.seed, count: p.count, when: p.when, detail: safe(p.detail, 0, 100), denoise: safe(p.denoise, 0, 100),
        steps: fits ? safe(p.steps, 4, 64) : 0, guidance: fits ? safe(p.guidance * 10, 10, 70) / 10 : 0 } }
    }
  } catch { /* damaged: start with what the model recommends */ }
  return { now, raw: '' }
}

/** The same picture with the settings of the model and with your own, side by side. Both go through the image queue. */
export function CompareSettings({ busy, perform, onOpen }: { busy: boolean; perform: Perform; onOpen?: (id: string, from: HTMLElement) => void }) {
  const t = useT()
  const { jobs } = useStudio()
  const [source] = useDraft('work.prompt')
  const [stored] = useState(storedTuning)
  const [now, set] = useState(stored.now)
  const [saved, setSaved] = useState(stored.raw)
  const [pair, setPair] = useState<string[]>([])
  const [compared, setCompared] = useState(false)
  const edit = (part: Partial<Tuning>) => set(old => ({ ...old, ...part }))
  const { size, seed, count, when, detail, denoise, steps, guidance } = now
  const { width, height } = sizeOf(size)
  const changed = !!(detail || denoise || steps || guidance)
  const tuning = { detail, denoise, ...(steps ? { steps } : {}), ...(guidance ? { guidance } : {}) }
  const config = JSON.stringify({ size, seed, count, when, detail, denoise, steps, guidance })
  const text = !source.trim() ? t('work.look.needPrompt') : source.length > 3000 ? t('creative.guided.needShorter') : !wholeSeed(seed, count - 1) && t('creative.music.needSeed')
  const base = { preset: 'entwurf' as const, seed, prompt: source, width, height }
  const auto = t('models.workspace.automatic')
  return <fieldset className="tool-form" disabled={busy}>
    <Prompt busy={busy} label={t('work.look.prompt')} />
    <label className="field-short">{t('models.workspace.imageSize')} <select value={size} onChange={e => edit({ size: e.target.value })}>
      {SIZES.map(s => <option value={s.key} key={s.key}>{s.label} · {s.w} × {s.h}</option>)}
    </select></label>
    <fieldset className="tool-group">
      <legend>{t('work.look.own')}</legend>
      <div className="library-tools">
        <button type="button" className="chip" onClick={() => edit({ detail: 35, denoise: 20 })}>{t('models.workspace.fine')}</button>
        <button type="button" className="chip" onClick={() => edit({ detail: 10, denoise: 55 })}>{t('models.workspace.smooth')}</button>
        <button type="button" className="chip" disabled={!changed} onClick={() => edit({ detail: 0, denoise: 0, steps: 0, guidance: 0 })}>{t('work.look.recommended')}</button>
      </div>
      <div className="form-row">
        <label>{t('models.workspace.detailBoost')} · {detail}%
          <input type="range" value={detail} onChange={e => edit({ detail: +e.target.value })} /></label>
        <label>{t('models.workspace.noiseFilter')} · {denoise}%
          <input type="range" value={denoise} onChange={e => edit({ denoise: +e.target.value })} /></label>
        <label>{t('models.workspace.guidance')} · {guidance ? formatNumber(guidance) : auto}
          <input type="range" min={9} max={70} value={guidance ? guidance * 10 : 9} onChange={e => edit({ guidance: +e.target.value === 9 ? 0 : +e.target.value / 10 })} /></label>
        <label>{t('models.workspace.renderSteps')} · {steps || auto}
          <input type="range" min={3} max={64} value={steps || 3} onChange={e => edit({ steps: +e.target.value === 3 ? 0 : +e.target.value })} /></label>
      </div>
      <p>{t('models.workspace.tuningHint')}</p>
    </fieldset>
    <Go label={t('models.workspace.compareTuning')} disabled={busy} why={text || !changed && t('work.look.needChange')} onClick={() => void perform(async signal => {
      setPair([])
      setCompared(true)
      for (const own of [false, true]) {
        signal.throwIfAborted()
        const job = await api.createJob({ ...base, ...(own ? { tuning } : {}) })
        setPair(prev => [...prev, job.id])
      }
    })}>
      <button type="button" className="btn btn--secondary" disabled={!!text} onClick={() => void perform(async signal => {
        signal.throwIfAborted()
        setCompared(false)
        const job = { ...base, ...(changed ? { tuning } : {}), ...(when === 'netzteil' || when === 'nacht' ? { spaeter: when as 'netzteil' | 'nacht' } : {}) }
        const result = count > 1 ? (await api.createVariants(job, count)).jobs : [await api.createJob(job)]
        setPair(result.map(j => j.id))
      })}>{t('work.look.only', { count })}</button>
    </Go>
    <More>
      <div className="form-row">
        <label>{t('models.workspace.series')} <select value={count} onChange={e => edit({ count: +e.target.value })}>{[1, 2, 3, 4].map(n => <option key={n}>{n}</option>)}</select></label>
        <label>{t('models.workspace.when')} <select value={when} onChange={e => edit({ when: e.target.value })}>
          <option value="">{t('models.workspace.now')}</option>
          <option value="netzteil">{t('models.workspace.plug')}</option>
          <option value="nacht">{t('models.workspace.night')}</option>
        </select></label>
        <label>{t('creative.words.seed')} <input type="number" min={0} max={MAX_SEED} value={seed} onChange={e => edit({ seed: Number(e.target.value) })} /></label>
      </div>
      <p>{t('work.look.seed')}</p>
      <button type="button" className="btn btn--secondary btn--sm" disabled={saved === config || !wholeSeed(seed, count - 1)}
        onClick={() => void perform(async () => { localStorage.setItem(PROFILE, config); setSaved(config) })}>
        {t(saved === config ? 'models.workspace.stored' : 'models.workspace.storeProfile')}</button>
    </More>
    {!!pair.length && <section className="tool-result" aria-label={t('work.look.pictures')}>
      <div className="render-pair">{pair.map((id, index) => {
        const job = jobs.find(item => item.job.id === id)?.job
        const name = compared ? t(index ? 'work.look.own' : 'work.look.recommended') : job?.sheet
        return job && <div key={id}>
          <h4>{name}</h4>
          {job.image_id ? <PairImage id={job.image_id} label={t('work.look.enlarge', { name: name! })} onOpen={onOpen} /> : <p className="is-working">{job.error || job.note || t('work.look.queued')}</p>}
          {job.finished_at && job.started_at && <p>{formatNumber((Date.parse(job.finished_at) - Date.parse(job.started_at)) / 1000, { maximumFractionDigits: 1 })} s</p>}
        </div>
      })}</div>
      {pair.length === 2 && <ImageComparison ids={pair.map(id => jobs.find(item => item.job.id === id)?.job.image_id)} />}
    </section>}
  </fieldset>
}

/** Pictures and clips with one of the installed models, and with own styles. The Image and Video areas use the usual model. */
export function RenderModels({ busy, perform, shown, progress = () => {} }: {
  progress?: (text: string) => void
  /** On screen: the first time it looks for the installed models by itself. */
  shown: boolean
  busy: boolean
  perform: Perform
}) {
  const { status } = useStudio()
  const t = useT()
  const mac = isMacUI(status)
  const [source] = useDraft('work.prompt')
  const [options, setOptions] = useState<Option[]>()
  const [scanError, setScanError] = useState('')
  const [name, setName] = useState('')
  const [consent, setConsent] = useState(false)
  const [adapter, setAdapter] = useState<File>()
  const [styleName, setStyleName] = useDraft('style.name')
  const [license, setLicense] = useDraft('style.license')
  const [hash, setHash] = useDraft('style.hash')
  const [accept, setAccept] = useState(false)
  const [size, setSize] = useState('quer')
  const [info, inform] = useState('')
  const { width, height } = sizeOf(size)
  const [strength, setStrength] = useState(0.65)
  const panel = useRef<HTMLDivElement>(null)
  const [videoSize, setVideoSize] = useState<string>(VIDEO_SIZE)
  const [frames, setFrames] = useState(17)
  const [styles, setStyles] = useState<Record<string, number>>({})
  const [weight, setWeight] = useState(0.7)
  const [seed, setSeed] = useState(42)
  const [detail, setDetail] = useState(0)
  const [denoise, setDenoise] = useState(0)
  const [gallery, setGallery] = useState(false)
  const [references, setReferences] = useState<File[]>([])
  const [image, setImage] = useState<File>()
  const [outputs, setOutputs] = useState<Output[]>([])
  const [second, setSecond] = useState('')
  const [batch, setBatch] = useState(1)
  const urls = useRef<string[]>([])
  const [step, setStep] = useState<RenderProgress & { minutes: number }>()
  useUnsaved(outputs.some(o => !o.saved))
  const keep = (url: string) => setOutputs(rows => rows.map(o => o.url === url ? { ...o, saved: true } : o))
  const models = options ?? []
  const selected = models.find(o => o.name === name)
  const fromPicture = selected?.kind === 'video' && !selected.text_only && selected.name !== 'wan-2.1-t2v-1.3b'

  const [, refresh] = useState(0)
  const mode = JSON.stringify([width, height, status?.betrieb?.power.source, detail, denoise, gallery])
  const measured = !references.length && !image && !busy ? compareNative(models, selected, mode) : []
  const alternatives = models.filter(o => o.kind === 'image' && o.name !== name && (!(image || references.length) || o.edit))
  const other = selected?.kind === 'image' && alternatives.find(o => o.name === second)
  const total = other ? 2 : selected?.kind === 'image' ? batch : 1
  const why = !selected ? t('work.look.needModel') : !source.trim() ? t('work.look.needPrompt') : source.length > 3000 ? t('creative.guided.needShorter')
    : !wholeSeed(seed, other ? 0 : total - 1) ? t('creative.music.needSeed') : !consent && t('creative.guided.needLicense')
  useEffect(() => {
    const owned = urls.current
    return () => { for (const url of owned) URL.revokeObjectURL(url) }
  }, [])

  function pick(next: string) {
    setName(next); setReferences([]); setStyles({}); setConsent(false); setImage(undefined); setSecond(''); setBatch(1)
  }
  const pending = useRef<AbortController>(undefined)
  /** Reads the installed models. `target`: the one the Models page has asked for. */
  function find(target?: string) {
    pending.current?.abort()
    const { signal } = pending.current = new AbortController()
    setScanError('')
    if (target) { pick(''); setGallery(false); setOptions(undefined) }
    request(endpoint, { signal }).then(res => res.json()).then((rows: Option[]) => {
      if (signal.aborted) return
      setOptions(rows)
      if (target && !rows.some(o => o.name === target)) return setScanError(t('models.library.empty'))
      if (target || rows.length === 1) pick(target ?? rows[0].name)
      if (target) requestAnimationFrame(() => panel.current?.querySelector<HTMLSelectElement>('select[data-render]')?.focus())
    }).catch(e => { if (!signal.aborted) { setOptions(old => old ?? []); setScanError(errorText(e)) } })
  }
  const load = useEffectEvent(find)
  useEffect(() => {
    const launch = (event: Event) => load((event as CustomEvent<string>).detail)
    window.addEventListener('studio:render', launch)
    return () => { pending.current?.abort(); window.removeEventListener('studio:render', launch) }
  }, [])
  const started = useRef(false)
  useEffect(() => {
    if (!shown || started.current) return
    started.current = true
    // a model asked for from the Models page is on its way already
    if (!pending.current) load()
  }, [shown])

  async function render(signal: AbortSignal) {
    if (!selected || !consent) return
    const layers = outputs.some(o => o.layers)
    if ((layers || outputs.some(o => !o.saved)) && !ask(panel.current, t(layers ? 'creative.layers.replace' : 'creative.guided.replace'))) return
    const inputs = selected.edit ? references : []
    if (inputs.length > 3 || inputs.reduce((sum, f) => sum + f.size, image?.size || 0) > 8000000) throw Error(t('models.workspace.refLimit'))
    function encode(file: File) {
      return new Promise<string>((resolve, reject) => {
        const reader = new FileReader()
        reader.onload = () => resolve(String(reader.result).split(',')[1])
        reader.onerror = () => reject(reader.error)
        reader.readAsDataURL(file)
      })
    }
    const encoded = image && (selected.kind === 'video' || selected.edit) ? await encode(image) : undefined
    const refs = await Promise.all(inputs.map(encode))
    let replaced = false
    inform('')
    for (let i = 0; i < total; i++) {
      signal.throwIfAborted()
      const current = i && other ? other : selected
      const nextSeed = other ? seed : seed + i
      const response = await request(endpoint, { method: 'POST', signal, headers: { Accept: 'application/x-studio-render' }, body: JSON.stringify({
        ...(current.kind !== 'video' && { gallery }),
        ...(current.kind === 'image' ? { width, height, ...((detail || denoise) && { detail, denoise }) } : {}),
        ...(current.kind === 'video' ? { video_size: videoSize } : {}),
        ...(current.kind === 'lora' && { styles: models.filter(o => o.kind === 'lora' && o.name !== current.name && Object.hasOwn(styles, o.name))
          .map(o => ({ name: o.name, license: o.license, sha256: o.sha256, weight: styles[o.name] })) }),
        name: current.name, sha256: current.sha256, license: current.license, consent, weight, frames,
        ...(refs.length && { references: refs }), strength, seed: nextSeed, prompt: source, image: encoded,
      }) })
      const minutes = pace(percent => progress(t('creative.guided.percent', { percent })))
      const { blob, seconds, sheet } = await receiveRender(response, p => setStep({ ...p, minutes: minutes(p) }), t('models.workspace.renderFailed'))
      signal.throwIfAborted()
      // The old results stay until there is a new one
      if (!replaced) {
        for (const url of urls.current.splice(0)) URL.revokeObjectURL(url)
        setOutputs([])
        replaced = true
      }
      const url = URL.createObjectURL(blob)
      urls.current.push(url)
      const row = { blob, label: (current.label || current.name) + ' · ' + t('creative.words.seed') + ' ' + nextSeed,
        words: source, sheet: sheet ?? null, saved: !!sheet, url, type: blob.type, seconds: seconds == null ? null : String(seconds) }
      if (!image && !references.length) timeRender(current, mode, Number(row.seconds))
      setOutputs(previous => [...previous, row])
    }
    inform(t('creative.guided.done'))
  }
  const again = (file: File) => {
    setImage(file); setSecond(''); setConsent(false)
    panel.current?.querySelector<HTMLSelectElement>('select[data-render]')?.focus()
  }

  return <div ref={panel}>
    <fieldset className="tool-form" disabled={busy}>
      {options && !options.length && !scanError ? <p className="tool-need">{t(mac ? 'models.workspace.manifest' : 'models.workspace.manifestHere')} <ModelsButton purpose="image" primary /></p> : <>
        <div className="form-row">
          <label>{t('work.look.model')} <select data-render value={name} disabled={!options} onChange={e => pick(e.target.value)}>
            <option value="">{t(options ? 'work.look.pick' : 'work.look.looking')}</option>
            {models.map(o => <option key={o.name} value={o.name}>{o.label || o.name}</option>)}
          </select></label>
          {selected?.kind === 'image' && <label>{t('models.workspace.imageSize')} <select value={size} onChange={e => setSize(e.target.value)}>
            {SIZES.map(s => <option value={s.key} key={s.key}>{s.label} · {s.w} × {s.h}</option>)}
          </select></label>}
          {selected?.kind === 'video' && <>
            <label>{t('models.workspace.videoSize')} <select value={videoSize} onChange={e => setVideoSize(e.target.value)}>
              {VIDEO_SIZES.map(size => <option key={size} value={size}>{videoSizeLabel(size)}</option>)}
            </select></label>
            <label>{t('models.workspace.frames')} <select value={frames} onChange={e => setFrames(Number(e.target.value))}>
              {[17, 33, 49].map(n => <option key={n}>{n}</option>)}
            </select></label>
          </>}
        </div>
        {scanError && <p role="alert">{scanError} <button type="button" className="btn btn--secondary btn--sm" onClick={() => find()}>{t('work.look.again')}</button></p>}
        <Prompt busy={busy} label={t('work.input.prompt')} />
        {selected?.edit && <div className="form-row">
          <FileField label={t('models.workspace.editSource')} accept={PICTURES} files={image ? [image] : []}
            onFiles={([file]) => { setImage(file); setSecond(''); setConsent(false) }} onClear={() => setImage(undefined)} />
          <FileField label={t('models.workspace.refLimit')} multiple accept={PICTURES} files={references}
            onFiles={chosen => { setReferences(chosen); setSecond(''); setConsent(false) }} onClear={() => { setReferences([]); setConsent(false) }} />
        </div>}
        {fromPicture && <FileField label={t('models.workspace.startFrame')} accept={PICTURES} files={image ? [image] : []} onFiles={([file]) => setImage(file)} onClear={() => setImage(undefined)} />}
        {selected && image && (selected.edit || fromPicture && mac) && <label className="field-short">{t(selected.kind === 'video' ? 'models.workspace.videoStrength' : 'models.workspace.editStrength')} · {Math.round(strength * 100)}%
          <input type="range" min="0.1" max="0.9" step="0.05" value={strength} onChange={e => setStrength(Number(e.target.value))} /></label>}
        {selected?.kind === 'lora' && <>
          <p>{t('creative.guided.styleFixed')}</p>
          <label className="field-short">{t('work.look.styleStrength')} · {Math.round(weight * 100)}%<input type="range" min="0" max="1" step=".05" value={weight} onChange={e => setWeight(Number(e.target.value))} /></label>
          {models.some(o => o.kind === 'lora' && o.name !== name) && <fieldset className="tool-group">
            <legend>{t('work.look.moreStyles')}</legend>
            {models.filter(o => o.kind === 'lora' && o.name !== name).map(o => <div key={o.name}>
              <label><input type="checkbox" checked={Object.hasOwn(styles, o.name)} disabled={!Object.hasOwn(styles, o.name) && Object.keys(styles).length >= 3}
                onChange={e => {
                  const next = { ...styles }
                  if (e.target.checked) next[o.name] = .5
                  else delete next[o.name]
                  setConsent(false); setStyles(next)
                }} /> {o.name} · {o.license}</label>
              {Object.hasOwn(styles, o.name) && <label>{o.name} · {Math.round(styles[o.name] * 100)}%<input type="range" min="0" max="1" step=".05"
                value={styles[o.name]} onChange={e => setStyles({ ...styles, [o.name]: +e.target.value })} /></label>}
            </div>)}
          </fieldset>}
        </>}
        {selected && selected.kind !== 'video' && <label><input type="checkbox" checked={gallery} onChange={e => setGallery(e.target.checked)} /> {t('models.workspace.saveGallery')}</label>}
        {selected && <label><input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)} /> <span>{t('models.workspace.agree')} · {[selected.license, other && other.license !== selected.license && other.license].filter(Boolean).join(' · ')}</span></label>}
        <Go label={selected?.kind === 'video' ? t('work.look.makeClip', { size: videoSize.replace('x', ' × ') })
          : t('work.look.makePicture', { count: total, size: selected?.kind === 'lora' ? '1024 × 1024' : `${width} × ${height}` })}
          disabled={busy} why={why} onClick={() => void perform(signal => render(signal).finally(() => setStep(undefined)))} />
        {selected && <More>
          {selected.kind === 'image' && <div className="form-row">
            {!!alternatives.length && <label>{t('models.workspace.compareNative')}
              <select value={second} onChange={e => { setSecond(e.target.value); setConsent(false); setBatch(1) }}>
                <option value="">{t('work.look.noSecond')}</option>
                {alternatives.map(o => <option key={o.name} value={o.name}>{o.label || o.name}</option>)}
              </select></label>}
            {!other && <label>{t('models.workspace.nativeCount')} <select value={batch} onChange={e => setBatch(+e.target.value)}>{[1, 2, 3, 4].map(n => <option key={n}>{n}</option>)}</select></label>}
            <label>{t('models.workspace.detailBoost')} · {detail}%<input type="range" value={detail} onChange={e => setDetail(+e.target.value)} /></label>
            <label>{t('models.workspace.noiseFilter')} · {denoise}%<input type="range" value={denoise} onChange={e => setDenoise(+e.target.value)} /></label>
          </div>}
          <label className="field-short">{t('creative.words.seed')} <input type="number" min={0} max={MAX_SEED} value={seed} onChange={e => setSeed(Number(e.target.value))} /></label>
          <p>{t('work.look.seed')}</p>
          <p className="tool-note">{selected.file}{selected.kind === 'image' && ` · ${t('models.workspace.renderSteps')}: ${selected.steps}`}</p>
          {!!measured.length && <details>
            <summary>{t('models.workspace.measuredImage')} · {formatNumber(measured[0].seconds, { maximumFractionDigits: 1 })} s</summary>
            {measured.map(({ model, n, seconds }) => <p key={model.sha256}>{model.label || model.name} · {formatNumber(seconds, { maximumFractionDigits: 1 })} s ({n}×)</p>)}
            <div className="library-tools">
              {measured.length > 1 && <button type="button" className="btn btn--secondary btn--sm" disabled={selected.sha256 === measured[0].model.sha256}
                onClick={() => { setName(measured[0].model.name); setSecond(''); setConsent(false) }}>{t('models.workspace.useMeasured')}</button>}
              <button type="button" className="btn btn--ghost btn--sm" onClick={() => { resetNative(); refresh(n => n + 1) }}>{t('models.workspace.clearMeasured')}</button>
            </div>
          </details>}
          {selected.file.startsWith('style-' + selected.sha256 + '.') && <button type="button" className="btn btn--ghost btn--sm" onClick={() => {
            if (window.confirm(t('models.workspace.styleRemove'))) void perform(async () => {
              await request('/api/workspace/adapter/' + selected.sha256, { method: 'DELETE' })
              setOptions(models.filter(o => o.name !== name)); setName(''); setConsent(false)
            })
          }}>{t('work.look.removeStyle')}</button>}
        </More>}
      </>}
      <More title="work.look.importTitle">
        <p>{t(mac ? 'models.workspace.adapterHint' : 'models.workspace.adapterHintHere')}</p>
        <FileField label={t(mac ? 'creative.guided.styleFile' : 'creative.guided.styleFileHere')} accept={mac ? '.ckpt' : '.safetensors'} files={adapter ? [adapter] : []}
          onFiles={([file]) => { setAdapter(file); setAccept(false) }} onClear={() => { setAdapter(undefined); setAccept(false) }} />
        <div className="form-row">
          <label>{t('models.workspace.styleName')}<input value={styleName} maxLength={61} onChange={e => setStyleName(e.target.value)} /></label>
          <label>{t('models.workspace.styleLicense')}<input value={license} maxLength={240} onChange={e => { setLicense(e.target.value); setAccept(false) }} /></label>
          <label>{t('models.workspace.styleHash')}<input value={hash} maxLength={64} onChange={e => setHash(e.target.value.trim().toLowerCase())} /></label>
        </div>
        <label><input type="checkbox" checked={accept} onChange={e => setAccept(e.target.checked)} /> {t('models.workspace.adapterAgreement')}</label>
        <button type="button" className="btn btn--secondary btn--sm" disabled={!adapter || adapter.size > 2 ** 30 || !accept || !license.trim() ||
          !/^[a-zA-Z0-9][a-zA-Z0-9_+-]*$/.test(styleName) || !/^[a-f0-9]{64}$/.test(hash)}
          onClick={() => void perform(async signal => {
            if (!adapter) return
            const params = new URLSearchParams({ name: styleName, license, sha256: hash, consent: 'true' })
            const res = await request('/api/workspace/adapter?' + params, { method: 'POST', signal, body: adapter, headers: { 'Content-Type': 'application/octet-stream' } })
            const item = await res.json()
            setOptions([...models, item]); pick(item.name); setAccept(false)
            setStyleName(''); setLicense(''); setHash(''); setAdapter(undefined)
          })}>{t('models.workspace.importStyle')}</button>
      </More>
    </fieldset>
    {step && <p className="is-working">{step.total ? <>{t('creative.guided.step', { n: formatNumber(Math.min(step.done + 1, step.total)), total: formatNumber(step.total) })}
      {step.minutes > 0 && ' · ' + t('models.workspace.eta') + ' ≈ ' + formatNumber(step.minutes) + ' min'}</> : t('creative.guided.loading')}</p>}
    <p role="status">{info}</p>
    {outputs.length === 2 && outputs.every(o => o.type === 'image/png') && <CompareViewport urls={outputs.map(o => o.url)} />}
    <div className={outputs.length > 1 ? 'render-pair' : undefined}>
      {outputs.map((output, index) => <div key={output.url} className="render-result">
        <h4>{output.label}</h4>
        {output.type === 'video/mp4' ? <video controls src={output.url} aria-label={output.label} /> : <img alt={output.label} src={output.url} />}
        <div className="library-tools">
          <a className="btn btn--secondary btn--sm" href={output.url} onClick={() => keep(output.url)} download={output.type === 'video/mp4' ? 'Studio.mp4' : 'Studio-' + (index + 1) + '.png'}>{t('models.workspace.download')}</a>
          {output.type === 'video/mp4' && <KeepVideo film={output.blob} title={output.words.slice(0, 200)} onKept={() => keep(output.url)} />}
          {output.type === 'video/mp4' && <ToTimeline blob={output.blob} disabled={busy} onAdd={() => keep(output.url)} />}
          {output.type === 'video/mp4' && fromPicture && <button type="button" className="btn btn--secondary btn--sm" disabled={busy} onClick={e => {
            const v = e.currentTarget.parentElement!.previousElementSibling as HTMLVideoElement
            if (!v.videoWidth) return
            const c = document.createElement('canvas')
            c.width = v.videoWidth; c.height = v.videoHeight
            c.getContext('2d')!.drawImage(v, 0, 0)
            c.toBlob(blob => { if (blob) again(new File([blob], 'Frame.png', { type: 'image/png' })) })
          }}>{t('models.workspace.continueFrame')}</button>}
          {output.type === 'image/png' && <LayerEditor blob={output.blob} disabled={busy}
            onDirty={layers => setOutputs(rows => rows.map(o => o.url === output.url ? { ...o, layers } : o))} onApply={selected?.edit || fromPicture ? again : undefined} />}
          <span className="tool-note">{[output.seconds && formatNumber(+output.seconds, { maximumFractionDigits: 1 }) + ' s', output.sheet].filter(Boolean).join(' · ')}</span>
        </div>
      </div>)}
    </div>
  </div>
}

/** `onAdd` comes only when the clip is in the timeline: it can refuse one that is too long or one too many. */
export function ToTimeline({blob,disabled,onAdd}:{blob:Blob;disabled:boolean;onAdd?:()=>void}) {
  const t=useT()
  const noFilm=toolBlocked(useStatus(),'video')
  return <>
    <button className="btn btn--secondary btn--sm" disabled={disabled} onClick={()=>{
      const file=new File([blob],blob.type==='video/webm'?'Studio.webm':blob.type.startsWith('video/')?'Studio.mp4':'Studio.wav',{type:blob.type})
      window.dispatchEvent(new CustomEvent('studio:clip',{detail:{file,onAdd}}))
    }}>{t('models.workspace.addTimeline')}</button>
    {blob.type.startsWith('audio/') && !noFilm && <button className="btn btn--secondary btn--sm" disabled={disabled} onClick={()=>{
      // the video area lies below the workspace
      document.querySelectorAll<HTMLDialogElement>('dialog.workspace[open]').forEach(dialog=>dialog.close())
      newVideo({way:'film',song:new File([blob],t('models.workspace.yourSound'),{type:blob.type})})
    }}>{t('models.workspace.addFilm')}</button>}
  </>
}

function PairImage({ id, label, onOpen }: { id: string; label: string; onOpen?: (id: string, from: HTMLElement) => void }) {
  const [url, setUrl] = useState('')
  useEffect(() => {
    let live = true
    api.image(id).then(img => { if (live) setUrl(imageUrl(img)) }).catch(() => {})
    return () => { live = false }
  }, [id])
  return url ? <button type="button" className="render-pair__open" aria-label={label} onClick={event => onOpen?.(id, event.currentTarget)}><img src={url} alt="" draggable={false} /></button> : null
}

function ImageComparison({ ids: [first, second] }: { ids: (string | null | undefined)[] }) {
  const [images, setImages] = useState<{key: string; urls: string[]}>()
  const key = first + ':' + second
  useEffect(() => {
    if (!first || !second) return
    let live = true
    Promise.all([api.image(first), api.image(second)]).then(rows => {
      if (live) setImages({key, urls:rows.map(row => imageUrl(row))})
    }).catch(() => {})
    return () => { live = false }
  }, [first, second, key])
  if (!images || images.key !== key) return null
  return <CompareViewport urls={images.urls} />
}

function CompareViewport({urls}: {urls: string[]}) {
  const t = useT()
  const [divider, setDivider] = useState(50)
  const [actual, setActual] = useState(false)
  return <section>
    <label>{t('models.workspace.divider')} · {divider}%
      <input type="range" value={divider} onChange={e => setDivider(+e.target.value)}/>
    </label>
    <label><input type="checkbox" checked={actual} onChange={e => setActual(e.target.checked)}/> {t('models.workspace.actualSize')}</label>
    <div className="compare-viewport">
      <div style={{ position:'relative', width:actual ? 'max-content' : '100%' }}>
        <img src={urls[1]} alt="B" />
        <img src={urls[0]} alt="A" style={{position:'absolute', inset:0, clipPath:'inset(0 ' + (100-divider) + '% 0 0)'}} />
        <span aria-hidden style={{position:'absolute', top:0, bottom:0, left:divider+'%', borderLeft:'2px solid white', boxShadow:'0 0 3px black'}}/>
      </div>
    </div>
  </section>
}
