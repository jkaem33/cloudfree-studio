import { useEffect, useRef, useState } from 'react'
import { useDraft } from '../lib/drafts'
import { compareNative, resetNative, timeRender } from '../lib/imageTiming'
import { FileField } from './FileField'
import {ModelsButton} from './ModelsButton'
import { LayerEditor } from './LayerEditor'
import { api, imageUrl, request } from '../api/client'
import { useStudio } from '../state/studio'
import { SIZES } from '../lib/format'
import { formatNumber, useT } from '../i18n'
import { pace, receiveRender, type RenderProgress } from '../lib/renderStream'
import { ask, useUnsaved } from '../lib/unsaved'
import { canRender, featureReason, isMacUI } from '../lib/platform'
import { VIDEO_SIZE, VIDEO_SIZES, videoSizeLabel } from '../lib/videoSizes'

type Option = { profile?:string; text_only?:boolean; label?: string; edit?: boolean; steps?: number; name: string; kind: 'lora' | 'video' | 'image'; file: string; license: string; sha256: string }
type Output = { saved: boolean; /** Its image editor holds layers that are not saved. */ layers?: boolean; blob:Blob; label: string; sheet: string | null; url: string; type: string; seconds: string | null }
const endpoint = '/api/workspace/render'

export function Creative({ source, busy, perform, expanded, progress = () => {} }: {
  progress?: (text: string) => void;
  expanded?: boolean;
  source: string; busy: boolean; perform: (fn: (signal: AbortSignal) => Promise<void>) => Promise<void>
}) {
  const { status, jobs } = useStudio()
  const t = useT()
  const mac = isMacUI(status)
  const [options, setOptions] = useState<Option[]>([])
  const [name, setName] = useState('')
  const [consent, setConsent] = useState(false)
  const [adapter, setAdapter] = useState<File>()
  const [styleName, setStyleName] = useDraft('style.name')
  const [license, setLicense] = useDraft('style.license')
  const [hash, setHash] = useDraft('style.hash')
  const [accept, setAccept] = useState(false)
  const [size, setSize] = useState('quer')
  const [info, inform] = useState('')
  const { w: width, h: height } = SIZES.find(s => s.key === size) || SIZES[0]
  const [profile, setProfile] = useState('normal')
  const [count, setCount] = useState(1)
  const [when, setWhen] = useState('')
  const [saved, setSaved] = useState('')
  const custom = profile === 'expert'
  const [strength, setStrength] = useState(0.65)
  const panel = useRef<HTMLDetailsElement>(null)
  const [scanError, setScanError] = useState(false)
  const [videoSize, setVideoSize] = useState<string>(VIDEO_SIZE)
  const [frames, setFrames] = useState(17)
  const [styles, setStyles] = useState<Record<string,number>>({})
  const [weight, setWeight] = useState(0.7)
  const [seed, setSeed] = useState(42)
  const [detail, setDetail] = useState(0)
  const [denoise, setDenoise] = useState(0)
  const [steps, setSteps] = useState(0)
  const [guidance, setGuidance] = useState(0)
  const [ab, setAB] = useState(false)
  const tuning = { detail, denoise, ...(steps ? {steps} : {}), ...(guidance ? {guidance} : {}) }
  const config = JSON.stringify({size, seed, count, when, detail, denoise, steps, guidance})
  const [gallery, setGallery] = useState(false)
  const [references,setReferences]=useState<File[]>([])
  const [image, setImage] = useState<File>()
  const [outputs, setOutputs] = useState<Output[]>([])
  const [second, setSecond] = useState('')
  const [batch, setBatch] = useState(1)
  const urls = useRef<string[]>([])
  const [step, setStep] = useState<RenderProgress & {minutes:number}>()
  useUnsaved(outputs.some(o => !o.saved))
  const keep = (url: string) => setOutputs(rows => rows.map(o => o.url === url ? {...o, saved: true} : o))
  const [pair, setPair] = useState<string[]>([])
  const selected = options.find(o => o.name === name)
  const valid = !!source.trim() && source.length <= 3000 && Number.isInteger(seed) && seed >= 0 && seed <= 4294967295

  const [,refresh]=useState(0)
  const mode=JSON.stringify([width,height,status?.betrieb?.power.source,custom?detail:0,custom?denoise:0,gallery])
  const benchmark=!references.length && !image && !busy
  const measured=benchmark ? compareNative(options,selected,mode) : []
  const alternatives = options.filter(o => o.kind === 'image' && o.name !== name && (!(image || references.length) || o.edit))
  const other = selected?.kind === 'image' && alternatives.find(o => o.name === second)
  const total = other ? 2 : selected?.kind === 'image' ? batch : 1
  useEffect(() => {
    const owned = urls.current
    return () => { for (const url of owned) URL.revokeObjectURL(url) }
  }, [])

  useEffect(() => {
    let pending: AbortController | undefined
    function launch(event: Event) {
      const target = (event as CustomEvent<string>).detail
      pending?.abort()
      pending = new AbortController()
      const { signal } = pending
      setConsent(false)
      setReferences([]); setGallery(false); setStyles({})
      setScanError(false)
      setSecond(''); setBatch(1)
      setImage(undefined)
      setName('')
      setOptions([])
      if (panel.current) panel.current.open = true
      request(endpoint, {signal}).then(res => res.json()).then((rows: Option[]) => {
        if (signal.aborted) return
        setOptions(rows)
        if (rows.some(o => o.name === target)) setName(target)
        else setScanError(true)
        requestAnimationFrame(() => panel.current?.querySelector<HTMLSelectElement>('select[data-render]')?.focus())
      }).catch(() => { if (!signal.aborted) setScanError(true) })
    }
    window.addEventListener('studio:render', launch)
    return () => { pending?.abort(); window.removeEventListener('studio:render', launch) }
  }, [])

  async function render(signal: AbortSignal) {
    if (!selected || !consent) return
    const layers = outputs.some(o => o.layers)
    if ((layers || outputs.some(o => !o.saved)) && !ask(panel.current, t(layers ? 'creative.layers.replace' : 'creative.guided.replace'))) return
    const inputs=selected.edit?references:[]
    if(inputs.length>3 || inputs.reduce((sum,f)=>sum+f.size,image?.size || 0)>8000000)throw Error(t('models.workspace.refLimit'))
    function encode(file:File) {
      return new Promise<string>((resolve,reject)=>{
        const reader=new FileReader()
        reader.onload=()=>resolve(String(reader.result).split(',')[1])
        reader.onerror=()=>reject(reader.error)
        reader.readAsDataURL(file)
      })
    }
    const encoded=image && (selected.kind==='video' || selected.edit)?await encode(image):undefined
    const refs=await Promise.all(inputs.map(encode))
    let replaced = false
    inform('')
    for (let i=0; i<total; i++) {
      signal.throwIfAborted()
      const current = i && other ? other : selected
      const nextSeed = other ? seed : seed+i
      const response = await request(endpoint, { method: 'POST', signal, headers: {Accept: 'application/x-studio-render'}, body: JSON.stringify({
        ...(current.kind !== 'video' && { gallery }),
        ...(current.kind === 'image' ? { width, height, ...(custom && {detail, denoise}) } : {}),
        ...(current.kind === 'video' ? { video_size: videoSize } : {}),
        ...(current.kind==='lora' && {styles:options.filter(o=>o.kind==='lora' && o.name!==current.name && Object.hasOwn(styles,o.name))
          .map(o=>({name:o.name,license:o.license,sha256:o.sha256,weight:styles[o.name]}))}),
        name: current.name, sha256: current.sha256, license: current.license, consent, weight, frames,
        ...(refs.length && {references:refs}), strength, seed: nextSeed, prompt: source, image: encoded,
      }) })
      const minutes = pace(percent => progress(t('creative.guided.percent', {percent})))
      const {blob, seconds, sheet} = await receiveRender(response, p => setStep({...p, minutes: minutes(p)}), t('models.workspace.renderFailed'))
      signal.throwIfAborted()
      // The old results stay until there is a new one
      if (!replaced) {
        for (const url of urls.current.splice(0)) URL.revokeObjectURL(url)
        setOutputs([])
        replaced = true
      }
      const url = URL.createObjectURL(blob)
      urls.current.push(url)
      const row = {blob,label: (current.label || current.name) + ' · ' + t('creative.words.seed') + ' ' + nextSeed,
        sheet: sheet ?? null, saved: !!sheet, url, type: blob.type, seconds: seconds == null ? null : String(seconds)}
      if(!image && !references.length)timeRender(current,mode,Number(row.seconds))
      setOutputs(previous => [...previous, row])
    }
    inform(t('creative.guided.done'))
  }

  return <details ref={panel} open={expanded}>
    <summary>{t('models.workspace.creative')}</summary>
    <fieldset className="layer-tools" disabled={busy}>
      <p>{t('models.workspace.renderHint')}</p>
      <label>{t('creative.words.seed')} <input type="number" min={0} max={4294967295} value={seed} onChange={e => setSeed(Number(e.target.value))} /></label>
      <label>{t('models.workspace.imageSize')} <select value={size} onChange={e => setSize(e.target.value)}>
        {SIZES.map(s => <option value={s.key} key={s.key}>{s.label} · {s.w} × {s.h}</option>)}
      </select></label>
      <label>{t('models.workspace.preset')} <select value={profile} onChange={event => {
        setProfile(event.target.value)
        if (event.target.value !== 'expert') return
        try {
          const raw = localStorage.getItem('studio.imageProfile')
          if (!raw) return
          const p = JSON.parse(raw)
          if (SIZES.some(s => s.key === p.size) && Number.isInteger(p.seed) &&
            [1,2,3,4].includes(p.count) && ['', 'netzteil', 'nacht'].includes(p.when)) {
            const safe = (v: number, min: number, max: number) => Number.isInteger(v) && v >= min && v <= max ? v : 0
            setDetail(safe(p.detail, 0, 100)); setDenoise(safe(p.denoise, 0, 100))
            // A profile with `quality` was tuned for the former, slower model: its steps and guidance do not fit
            const fits = !('quality' in p)
            setSteps(fits ? safe(p.steps, 4, 64) : 0); setGuidance(fits ? safe(p.guidance * 10, 10, 70) / 10 : 0)
            setSeed(p.seed); setSize(p.size); setCount(p.count); setWhen(p.when); setSaved(raw)
          }
        } catch { setSaved('') }
      }}>
        <option value="normal">{t('models.workspace.normal')}</option>
        <option value="expert">{t('models.workspace.expert')}</option>
      </select></label>
      {custom && <>
        <p>{t('models.workspace.tuningHint')}</p>
        <label>{t('models.workspace.renderSteps')} · {steps || t('models.workspace.automatic')}
          <input type="range" min={3} max={64} value={steps || 3} onChange={e => setSteps(+e.target.value === 3 ? 0 : +e.target.value)} />
        </label>
        <label>{t('models.workspace.guidance')} · {guidance ? formatNumber(guidance) : t('models.workspace.automatic')}
          <input type="range" min={9} max={70} value={guidance ? guidance * 10 : 9} onChange={e => setGuidance(+e.target.value === 9 ? 0 : +e.target.value / 10)} />
        </label>
        <label>{t('models.workspace.detailBoost')} · {detail}%
          <input type="range" value={detail} onChange={e => setDetail(+e.target.value)} />
        </label>
        <label>{t('models.workspace.noiseFilter')} · {denoise}%
          <input type="range" value={denoise} onChange={e => setDenoise(+e.target.value)} />
        </label>
        <div className="library-tools">
          <button className="btn btn--secondary btn--sm" onClick={() => { setDetail(35); setDenoise(20) }}>{t('models.workspace.fine')}</button>
          <button className="btn btn--secondary btn--sm" onClick={() => { setDetail(10); setDenoise(55) }}>{t('models.workspace.smooth')}</button>
          <button className="btn btn--ghost btn--sm" onClick={() => { setDetail(0); setDenoise(0); setSteps(0); setGuidance(0) }}>{t('models.workspace.normal')}</button>
        </div>
        <label>{t('models.workspace.series')} <select value={count} onChange={e => setCount(+e.target.value)}>
          {[1,2,3,4].map(n => <option key={n}>{n}</option>)}
        </select></label>
        <label>{t('models.workspace.when')} <select value={when} onChange={e => setWhen(e.target.value)}>
          <option value="">{t('models.workspace.now')}</option>
          <option value="netzteil">{t('models.workspace.plug')}</option>
          <option value="nacht">{t('models.workspace.night')}</option>
        </select></label>
        <button className="btn btn--secondary" disabled={saved === config || seed+count-1 > 4294967295}
          onClick={() => void perform(async () => { localStorage.setItem('studio.imageProfile', config); setSaved(config) })}>
          {t(saved === config ? 'models.workspace.stored' : 'models.workspace.storeProfile')}
        </button>
      </>}
      <div className="library-tools">
      <button className="btn btn--primary" disabled={!valid || (custom && seed+count-1 > 4294967295)} onClick={() => void perform(async signal => {
        signal.throwIfAborted()
        setAB(false)
        const job = { preset: 'entwurf' as const, seed, prompt: source, width, height, ...(custom ? {tuning} : {}),
          ...(custom && (when === 'netzteil' || when === 'nacht') ? { spaeter: when as 'netzteil' | 'nacht' } : {}) }
        const result = custom && count > 1 ? (await api.createVariants(job, count)).jobs : [await api.createJob(job)]
        setPair(result.map(j => j.id))
      })}>{t('models.workspace.queueImages')} · {custom ? count : 1} × {width} × {height}</button>
      {custom && <button className="btn btn--secondary" disabled={!valid} onClick={() => void perform(async signal => {
        setPair([])
        setAB(true)
        for (const index of [0,1]) {
          signal.throwIfAborted()
          const job = await api.createJob({ preset: 'entwurf', seed, prompt: source, width, height, ...(index ? {tuning} : {}) })
          setPair(prev => [...prev, job.id])
        }
      })}>{t('models.workspace.compareTuning')} · {width} × {height}</button>}
      </div>
      {!!pair.length && <div className="render-pair">{pair.map((id,index) => {
        const job = jobs.find(item => item.job.id === id)?.job
        return job && <div key={id}>
          {ab && <p>{t(index ? 'models.workspace.expert' : 'models.workspace.normal')}</p>}
          {[job.sheet, job.error || job.note ||
            (job.finished_at && job.started_at ? formatNumber((Date.parse(job.finished_at) - Date.parse(job.started_at)) / 1000, {maximumFractionDigits: 1}) + ' s' : '')].filter(Boolean).join(' · ')}
          {job.image_id && <PairImage id={job.image_id} prompt={job.prompt} />}
        </div>
      })}</div>}
      {pair.length === 2 && <ImageComparison ids={pair.map(id => jobs.find(item => item.job.id === id)?.job.image_id)} />}
      {!canRender(status) && <p>{featureReason(status?.features, 'images')}</p>}
      {canRender(status) && <>
        <p>{t(mac ? 'models.workspace.manifest' : 'models.workspace.manifestHere')} <ModelsButton/></p>
        <details>
          <summary>{t('models.workspace.importStyle')}</summary>
          <div className="layer-tools">
            <p>{t(mac ? 'models.workspace.adapterHint' : 'models.workspace.adapterHintHere')}</p>
            <FileField label={t(mac ? 'creative.guided.styleFile' : 'creative.guided.styleFileHere')} accept={mac ? '.ckpt' : '.safetensors'} files={adapter ? [adapter] : []}
              onFiles={([file]) => { setAdapter(file); setAccept(false) }} onClear={() => { setAdapter(undefined); setAccept(false) }} />
            <label>{t('models.workspace.styleName')}<input value={styleName} maxLength={61} onChange={e => setStyleName(e.target.value)} /></label>
            <label>{t('models.workspace.styleLicense')}<input value={license} maxLength={240}
              onChange={e => { setLicense(e.target.value); setAccept(false) }} /></label>
            <label>{t('models.workspace.styleHash')}<input value={hash} maxLength={64}
              onChange={e => setHash(e.target.value.trim().toLowerCase())} /></label>
            <label><input type="checkbox" checked={accept} onChange={e => setAccept(e.target.checked)} /> {t('models.workspace.adapterAgreement')}</label>
            <button className="btn btn--secondary" disabled={!adapter || adapter.size > 2**30 || !accept || !license.trim() ||
              !/^[a-zA-Z0-9][a-zA-Z0-9_+-]*$/.test(styleName) || !/^[a-f0-9]{64}$/.test(hash)}
              onClick={() => void perform(async signal => {
                if (!adapter) return
                const params = new URLSearchParams({ name: styleName, license, sha256: hash, consent: 'true' })
                const res = await request('/api/workspace/adapter?' + params, { method: 'POST', signal, body: adapter,
                  headers: {'Content-Type':'application/octet-stream'} })
                const item = await res.json()
                setOptions(previous => [...previous,item]); setName(item.name); setReferences([]);setImage(undefined);setStyles({}); setConsent(false); setAccept(false)
                setStyleName(''); setLicense(''); setHash(''); setAdapter(undefined)
              })}>{t('models.workspace.importStyle')}</button>
          </div>
        </details>
        <button className="btn btn--secondary" onClick={() => void perform(async signal => {
          setName(''); setConsent(false); setImage(undefined)
          const res = await request(endpoint, { signal })
          const list: Option[] = await res.json()
          setScanError(false); setConsent(false); setOptions(list)
          if (!list.length) throw Error(t('models.library.empty'))
        })}>{t('models.workspace.scan')}</button>
        {scanError && <p role="alert">{t('models.library.empty')}</p>}
        {!!options.length && <select data-render value={name} aria-label={t('models.workspace.scan')} onChange={e => {
          setName(e.target.value); setReferences([]); setStyles({}); setConsent(false); setImage(undefined); setSecond(''); setBatch(1)
        }}>
          <option value="">—</option>
          {options.map(o => <option key={o.name} value={o.name}>{o.label || o.name}</option>)}
        </select>}
        {selected && <>
          <p>{selected.file} · {selected.license}</p>
          {!!measured.length && <details>
            <summary>{t('models.workspace.measuredImage')} · {formatNumber(measured[0].seconds, {maximumFractionDigits: 1})} s</summary>
            {measured.map(({model,n,seconds})=><p key={model.sha256}>{model.label||model.name} · {formatNumber(seconds, {maximumFractionDigits: 1})} s ({n}×)</p>)}
            {measured.length>1 && <button className="btn btn--secondary btn--sm" disabled={selected.sha256===measured[0].model.sha256}
              onClick={()=>{setName(measured[0].model.name);setSecond('');setConsent(false)}}>{t('models.workspace.useMeasured')}</button>}
            <button className="btn btn--ghost btn--sm" onClick={()=>{resetNative();refresh(n=>n+1)}}>{t('models.workspace.clearMeasured')}</button>
          </details>}
          {selected.file.startsWith('style-' + selected.sha256 + '.') && <button className="btn btn--ghost" onClick={() => {
            if (window.confirm(t('models.workspace.styleRemove'))) void perform(async () => {
              await request('/api/workspace/adapter/' + selected.sha256, { method: 'DELETE' })
              setOptions(options.filter(o => o.name !== name)); setName(''); setConsent(false)
            })
          }}>{t('models.library.remove')}</button>}
          {selected.kind === 'image' && <p>{t('models.workspace.renderSteps')} · {selected.steps} · {t('models.workspace.nativeSettings')}
            {custom && <><br/>{t('models.workspace.detailBoost')} · {detail}% · {t('models.workspace.noiseFilter')} · {denoise}%</>}
          </p>}
          {selected.kind === 'lora' && <p>{t('creative.guided.styleFixed')}</p>}
          {selected.kind !== 'video' && <label><input type="checkbox" checked={gallery}
            onChange={e => setGallery(e.target.checked)} /> {t('models.workspace.saveGallery')}</label>}
          {selected.edit && <>
            <FileField label={t('models.workspace.refLimit')} multiple accept="image/png,image/jpeg,image/webp" files={references}
              onFiles={chosen => { setReferences(chosen); setSecond(''); setConsent(false) }} onClear={() => { setReferences([]); setConsent(false) }} />
            <FileField label={t('models.workspace.editSource')} accept="image/png,image/jpeg,image/webp" files={image ? [image] : []}
              onFiles={([file]) => { setImage(file); setSecond(''); setConsent(false) }} onClear={() => setImage(undefined)} />
            {image && <label>{t('models.workspace.editStrength')} · {Math.round(strength * 100)}%
              <input type="range" min="0.1" max="0.9" step="0.05" value={strength}
                onChange={e => setStrength(Number(e.target.value))} />
            </label>}
          </>}
          {selected.kind === 'video' ? <>
            <label>{t('models.workspace.videoSize')} <select value={videoSize} onChange={e => setVideoSize(e.target.value)}>
              {VIDEO_SIZES.map(size =>
                <option key={size} value={size}>{videoSizeLabel(size)}</option>)}
            </select></label>
            <label>{t('models.workspace.frames')} <select value={frames} onChange={e => setFrames(Number(e.target.value))}>
              {[17,33,49].map(n => <option key={n}>{n}</option>)}
            </select></label>
            {!selected.text_only && selected.name !== "wan-2.1-t2v-1.3b" && <FileField label={t('models.workspace.startFrame')}
              accept="image/png,image/jpeg,image/webp" files={image ? [image] : []} onFiles={([file]) => setImage(file)} onClear={() => setImage(undefined)} />}
            {mac && image && <label>{t('models.workspace.videoStrength')} · {Math.round(strength * 100)}%
              <input type="range" min="0.1" max="0.9" step="0.05" value={strength}
                onChange={e => setStrength(Number(e.target.value))} />
            </label>}
          </> : selected.kind === "lora" && <label>LoRA · {weight}<input type="range" min="0" max="1" step=".05" value={weight}
            onChange={e => setWeight(Number(e.target.value))} /></label>}
          {selected.kind === 'image' && <>
            {!!alternatives.length && <label>{t('models.workspace.compareNative')}
              <select value={second} onChange={e => { setSecond(e.target.value); setConsent(false); setBatch(1) }}>
                <option value="">—</option>
                {alternatives.map(o => <option key={o.name} value={o.name}>{o.label || o.name}</option>)}
              </select>
            </label>}
            {other ? <p>{other.file} · {other.license}</p> :
              <label>{t('models.workspace.nativeCount')} <select value={batch} onChange={e => setBatch(+e.target.value)}>
                {[1,2,3,4].map(n => <option key={n}>{n}</option>)}
              </select></label>}
          </>}
          {selected.kind==='lora' && options.filter(o=>o.kind==='lora' && o.name!==name).map(o=>
            <div key={o.name}>
              <label><input type="checkbox" checked={Object.hasOwn(styles,o.name)} disabled={!Object.hasOwn(styles,o.name) && Object.keys(styles).length>=3}
                onChange={e=>{
                  const next={...styles}
                  if(e.target.checked)next[o.name]=.5
                  else delete next[o.name]
                  setConsent(false);setStyles(next)
                }}/> {o.name} · {o.license}</label>
              {Object.hasOwn(styles,o.name) && <label>{o.name} · {styles[o.name]}<input type="range" min="0" max="1" step=".05"
                value={styles[o.name]} onChange={e=>setStyles({...styles,[o.name]:+e.target.value})}/></label>}
            </div>)}
          <label><input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)} /> {t('models.workspace.agree')}</label>
          <button className="btn btn--primary" disabled={!valid || !consent || (!other && seed + total - 1 > 4294967295)} onClick={() => void perform(signal => render(signal).finally(() => setStep(undefined)))}>
            {selected.kind === 'video' ? 'MP4 · ' + videoSize.replace('x', ' × ') : selected.kind === 'image' ? `PNG · ${width} × ${height}` : 'PNG · 1024 × 1024'} · {other ? t('models.workspace.runPair') : (total > 1 ? total + ' × ' : '') + t('models.workspace.render')}
          </button>
        </>}
      </>}
    </fieldset>
    {step && <p className="is-working">{step.total ? <>{t('creative.guided.step', {n: formatNumber(Math.min(step.done + 1, step.total)), total: formatNumber(step.total)})}
      {step.minutes > 0 && ' · ' + t('models.workspace.eta') + ' ≈ ' + formatNumber(step.minutes) + ' min'}</> : t('creative.guided.loading')}</p>}
    <p role="status">{info}</p>
    {outputs.length === 2 && outputs.every(o => o.type === 'image/png') &&
      <CompareViewport urls={outputs.map(o => o.url)} />}
    {outputs.map((output,index) => <div key={output.url} className="render-result">
      <strong>{output.label}</strong>
      {output.type === 'video/mp4' ? <video controls src={output.url} aria-label={output.label} /> : <img alt={output.label} src={output.url} />}
      {output.type==='video/mp4' && <div className="library-tools">
        <ToTimeline blob={output.blob} disabled={busy} onAdd={() => keep(output.url)}/>
        {selected?.kind==='video' && !selected.text_only && selected.name!=='wan-2.1-t2v-1.3b' &&
          <button className="btn btn--secondary" disabled={busy} onClick={e=>{
            const v=e.currentTarget.parentElement!.previousElementSibling as HTMLVideoElement
            if(!v.videoWidth)return
            const c=document.createElement('canvas')
            c.width=v.videoWidth;c.height=v.videoHeight
            c.getContext('2d')!.drawImage(v,0,0)
            c.toBlob(blob=>{
              if(!blob)return
              setImage(new File([blob],'Frame.png',{type:'image/png'}));setConsent(false)
              panel.current?.querySelector<HTMLSelectElement>('select[data-render]')?.focus()
            })
          }}>{t('models.workspace.continueFrame')}</button>}
      </div>}
      {output.type === 'image/png' && <LayerEditor blob={output.blob} disabled={busy}
        onDirty={layers => setOutputs(rows => rows.map(o => o.url === output.url ? {...o, layers} : o))} onApply={selected?.edit || selected?.kind==='video' && !selected.text_only && selected.name!=='wan-2.1-t2v-1.3b' ?
        file=>{setImage(file);setSecond('');setConsent(false);panel.current?.querySelector<HTMLSelectElement>('select[data-render]')?.focus()}:undefined} />}
      <a className="btn btn--secondary" href={output.url} onClick={() => keep(output.url)} download={output.type === 'video/mp4' ? 'Studio.mp4' : 'Studio-' + (index+1) + '.png'}>
        {t('models.workspace.download')} · {output.seconds && formatNumber(+output.seconds, {maximumFractionDigits: 1}) + ' s'} {output.sheet && ' · ' + output.sheet}
      </a>
    </div>)}
  </details>
}

/** `onAdd` comes only when the clip is in the timeline: it can refuse one that is too long or one too many. */
export function ToTimeline({blob,disabled,onAdd}:{blob:Blob;disabled:boolean;onAdd?:()=>void}) {
  const t=useT()
  return <button className="btn btn--secondary btn--sm" disabled={disabled} onClick={()=>{
    const file=new File([blob],blob.type==='video/webm'?'Studio.webm':blob.type.startsWith('video/')?'Studio.mp4':'Studio.wav',{type:blob.type})
    window.dispatchEvent(new CustomEvent('studio:clip',{detail:{file,onAdd}}))
  }}>{t('models.workspace.addTimeline')}</button>
}

function PairImage({ id, prompt }: { id: string; prompt: string }) {
  const [url, setUrl] = useState('')
  useEffect(() => {
    let live = true
    api.image(id).then(img => { if (live) setUrl(imageUrl(img)) }).catch(() => {})
    return () => { live = false }
  }, [id])
  return url ? <a href={url} target="_blank" rel="noreferrer"><img src={url} alt={prompt} /></a> : null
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
