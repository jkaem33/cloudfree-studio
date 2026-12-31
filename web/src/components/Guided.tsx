import { KeepVideo } from './KeepVideo'
import {Film} from 'lucide-react'
import {useEffect, useEffectEvent, useRef, useState} from 'react'
import {request} from '../api/client'
import type {Model} from '../api/models'
import {formatDate, formatNumber, useT} from '../i18n'
import { blobAddress } from '../lib/blobAddress'
import {toMono16k} from '../lib/dictation'
import {bestEdge, canvasSize, edges, exactSize, largerEdge, stillSize, type Size} from '../lib/guidedSize'
import {refuseLong} from '../lib/mediaLength'
import {editModel, formatBytes} from '../lib/models'
import {pace, receiveRender, type RenderProgress, type RenderResult} from '../lib/renderStream'
import {ask, useUnsaved} from '../lib/unsaved'
import type {useModelList} from '../state/models'
import {useVideos} from '../state/videos'
import {FileField} from './FileField'
import {GetModel} from './GetModel'
import {ModelsButton} from './ModelsButton'
import {Prompt, ToTimeline} from './Creative'
import {Go, More} from './ToolPane'
import {VideoPick} from './VideoPick'
import {videoFile} from './videoActions'
import {useDraft} from '../lib/drafts'
import {LayerEditor} from './LayerEditor'
import {LipTargets, Passages, type Target} from './LipTargets'

type Props = {
  busy:boolean; models:Model[]; selected:string; /** What could be downloaded. */ catalog:Pick<ReturnType<typeof useModelList>,'list'|'reload'>; progress?:(text:string)=>void
  perform:(task:(signal:AbortSignal)=>Promise<void>)=>Promise<void>
}
type Kind = 'image'|'video'|'preview'|'faces'|'track'
type Output = RenderResult & {url:string; /** The file it was made from. */ from:string; kind:Kind; saved:boolean; /** Its image editor holds layers that are not saved. */ layers?:boolean}
type Kept = {jobs:number;bytes:number;oldest:number|null;folder:string}

const LIMIT = 250_000_000
/** These mix their finished result over the original: anything below 100 % shows both pictures. */
const WHOLE = ['wav2lip-96','wan-2.2-ti2v-5b','minimax-h3-ref2va']
const START: Target[] = [{at:0,point:[.5,.5],rights:false}]
/** What a person wants to do; each purpose has its own models. */
const PURPOSES = ['enlarge','change','follow','lips'] as const
type Purpose = (typeof PURPOSES)[number]
const wanModel = (m:Model) => m.id==='wan-2.2-ti2v-5b'||m.compatibility?.architecture==='wan22-ti2v'
const kindOf = (m:Model) => m.compatibility?.architecture||m.id
const purposeOf = (m:Model):Purpose => m.id==='wav2lip-96'?'lips':m.role==='control'?'follow'
  :m.id==='realesrgan'||m.role==='upscale'||kindOf(m)==='seedvr2-3b'?'enlarge':'change'

/** What stays the same with `follow`: each has a model of its own, and on a PC a second one that finds the poses or the depth. */
const KEEPS = ['openpose','canny','depth'] as const
type Keep = (typeof KEEPS)[number]
const FINDERS: Record<Keep,string> = {openpose:'dwpose-384',canny:'',depth:'depth-anything-v2-small'}
const keepOf = (m:Model) => KEEPS.find(keep=>m.role==='control'&&(kindOf(m).endsWith('-'+keep)||m.id.includes('controlnet-'+keep)))
/** The models to get for a purpose on this computer, all that work together. */
function modelsFor(purpose:Purpose,keep:Keep|undefined,all:Model[]){
  const offer=all.filter(m=>m.supported&&!m.retired)
  const first=purpose==='follow'?offer.find(m=>keep&&keepOf(m)===keep):purpose==='lips'?offer.find(m=>m.id==='wav2lip-96')
    :purpose==='change'?editModel(offer):offer.filter(m=>m.id==='realesrgan'||m.role==='upscale').sort((a,b)=>a.size_bytes-b.size_bytes)[0]
  const second=purpose==='lips'?'yunet-face':purpose==='follow'&&keep&&FINDERS[keep]
  return first?[first,...offer.filter(m=>m.id===second)]:[]
}

export function Guided({models,catalog,selected,busy,perform,progress:report=()=>{}}:Props) {
  const t=useT()
  const [source]=useDraft('work.prompt')
  const [container,setContainer]=useState(()=>document.createElement('video').canPlayType('video/mp4; codecs="avc1.42E01E, mp4a.40.2"')?'mp4':'webm')
  const [targets,setTargets]=useState(START)
  const [target,choose]=useState(0)
  const [tracking,setTracking]=useState<RenderResult['tracking']>()
  const [gallery,setGallery]=useState(false)
  const [size,measure]=useState<Size>()
  const [choosing,offer]=useState(false)
  const ownVideos=useVideos(s=>s.videos.some(v=>v.state==='done'&&v.url))
  // WebKit learns the shape of non-square pixels only with the first picture and then corrects the size
  const measured=({currentTarget:v}:{currentTarget:HTMLVideoElement})=>{if(v.videoWidth)measure({width:v.videoWidth,height:v.videoHeight})}
  const [info,inform]=useState('')
  const [kept,setKept]=useState<Kept>()
  const film=useRef<HTMLVideoElement>(null)
  const panel=useRef<HTMLDivElement>(null)
  const [voice,dub]=useState<File>()
  const [zoom,enlarge]=useState(2)
  const [picked,select]=useState(selected)
  const [purpose,aim]=useState<Purpose>()
  const [wish,want]=useState<Keep>()
  const [audioGuide,lip]=useState(false)
  const [resume,keep]=useState(false)
  const [prepared,guide]=useState(false)
  const [extra,combine]=useState<{model:string;weight:number;start:number;end:number}[]>([])
  const [eta,estimate]=useState(0)
  const [running,track]=useState<AbortController>()
  const [input,setInput]=useState<File>()
  const [preview,setPreview]=useState('')
  const [output,setOutput]=useState<Output>()
  const [progress,setProgress]=useState<RenderProgress>()
  const [consent,approve]=useState('')
  const [pixels,setPixels]=useState(512)
  const usualStrength=(id:string)=>WHOLE.includes(id)?1:.6
  const [strength,setStrength]=useState(()=>usualStrength(selected))
  const [stability,setStability]=useState(.65)
  const [weight,setWeight]=useState(1)
  const usualSteps=(id:string)=>models.some(m=>m.id===id&&wanModel(m))?26:id==='minimax-h3-ref2va'||models.some(m=>m.id===id&&m.compatibility?.architecture==='minimax-h3-ref2va')?50:20
  const [steps,setSteps]=useState(usualSteps(selected))
  // The tool stays between two openings of the workspace; the Models page can ask for another model
  const [requested,note]=useState(selected)
  if(requested!==selected){
    note(selected)
    if(selected){select(selected);aim(undefined);setSteps(usualSteps(selected));setStrength(usualStrength(selected));approve('')}
  }
  const [importance,setImportance]=useState('balanced')
  const [start,setStart]=useState(0)
  const [end,setEnd]=useState(1)
  const [seed,setSeed]=useState(42)
  const options=models.filter(m=>m.id==='realesrgan' || (m.requires.every(d=>d.installed) &&
    (['flux2-klein-4b-mlx','flux2-klein-base-4b-mlx','wav2lip-96'].includes(m.id) || m.role==='control' || (m.backend==='sdcpp' && (m.role==='upscale' || m.edits)) || wanModel(m) || ['flux2-klein-4b','seedvr2-3b','minimax-h3-ref2va'].includes(m.compatibility?.architecture||m.id) || m.id.startsWith('flux-2-klein-4b-'))))
  // enlarging comes first: it needs no words and is what most people come for
  const usual=options.find(m=>m.id===picked)||options.find(m=>purposeOf(m)==='enlarge')||options[0]
  const goal:Purpose=purpose??(usual?purposeOf(usual):'enlarge')
  const fitting=options.filter(m=>purposeOf(m)===goal)
  // What was chosen last is not there yet: its model is offered. Once it has arrived, it is used
  const arrived=goal==='follow'&&wish?fitting.find(m=>keepOf(m)===wish):undefined
  if(arrived&&!busy)use(arrived.id)
  const model=goal==='follow'&&wish?arrived:fitting.find(m=>m.id===picked)||fitting[0]
  const same=goal!=='follow'?undefined:wish??(model?keepOf(model):'openpose')
  const all=catalog.list?.models??[]
  const needed=modelsFor(goal,same,all).filter(m=>m.state!=='installed'&&(!model||m.role!=='control'))
  /** Another model: what was set for the last one does not fit it, and its license is another one. */
  function use(id:string){
    select(id);setStrength(usualStrength(id));setSteps(usualSteps(id));setTargets(START);choose(0);setTracking(undefined);dub(undefined)
    enlarge(2);approve('');guide(false);combine([]);lip(false);want(undefined)
  }
  const video=input?.type.startsWith('video/') || /\.(webm|mov|mp4)$/i.test(input?.name||'')
  const lips=model?.id==='wav2lip-96'
  /** stable-diffusion.cpp (Windows, Linux): one guide for the whole run, and every frame is a run of its own */
  const single=model?.backend==='sdcpp'
  const sr=model?.id==='realesrgan' || single && model.role==='upscale'
  const control=model?.role==='control'
  const wan=model && wanModel(model)
  const temporal=model && kindOf(model)==='minimax-h3-ref2va'
  const restoration=model && kindOf(model)==='seedvr2-3b'
  const special=(m:Model)=>/-(lineart|openpose)$/.test(kindOf(m))
  const candidates=control && !single && !special(model)?options.filter(m=>m.role==='control' && kindOf(m)!==kindOf(model) && !special(m)):[]
  const guides=extra.filter(v=>candidates.some(m=>m.id===v.model))
  const licenseKey=[model,...candidates.filter(m=>guides.some(v=>v.model===m.id))].map(m=>m?.id).join('/')
  const depth=control && (kindOf(model).endsWith('-depth')||candidates.some(m=>kindOf(m).endsWith('-depth')&&guides.some(v=>v.model===m.id)))
  useEffect(()=>{
    if(!input)return
    const url=blobAddress(input)
    setPreview(url)
    return ()=>URL.revokeObjectURL(url)
  },[input])
  // Revoked when another result takes its place; `saved` alone keeps the address
  const shown=output?.url
  useEffect(()=>()=>{if(shown)URL.revokeObjectURL(shown)},[shown])
  useUnsaved(!!output&&!output.saved&&output.kind!=='preview')
  const mark=(url:string,change:Partial<Output>)=>setOutput(old=>old?.url===url?{...old,...change}:old)
  const survey=useEffectEvent(()=>{
    request('/api/workspace/transform/cache').then(response=>response.json()).then(setKept).catch(()=>{})
  })
  useEffect(()=>{if(!busy)survey()},[busy])

  // The smallest working size without a loss of pixels; the person can change it afterwards
  const family=wan?'wan':lips?'lips':restoration?'restore':sr?'upscale':'other'
  const sizes=edges(family,zoom)
  const exact=sr||lips
  const fit=[family,zoom,size?.width,size?.height].join()
  const [fitted,setFitted]=useState('')
  const [shaped,setShaped]=useState('')
  if(fit!==fitted){
    setFitted(fit)
    setPixels(restoration&&size?largerEdge(sizes,size,video):exact&&size?bestEdge(sizes,size):wan&&shaped!=='wan'?sizes.at(-1)!:sizes.includes(pixels)?pixels:shaped==='wan'?sizes[0]:sizes.at(-1)!)
    setShaped(family)
  }
  const result=size&&(sr&&!video?stillSize(size,pixels,zoom):exact?exactSize(size,pixels,sr?zoom:1):canvasSize(size,pixels))
  function open(file?:File) {
    setInput(file)
    measure(undefined)
    setTargets(START)
    choose(0)
    setTracking(undefined)
    inform('')
    approve('')
  }
  /** The model works, but the one that finds the poses or the depth for it is missing. A finished drawing needs none. */
  const blind=!!model&&(control||lips)&&!prepared&&needed.length>0
  const whole=control&&(special(model)||single&&prepared) // a drawn guide replaces the picture, there is nothing to mix
  const words=!!model&&!(restoration||lips||sr)
  const missing=!input?'needFile':input.size>LIMIT?'needSmaller':(temporal||wan||lips)&&!video?'needVideo':
    words&&!source.trim()?'needPrompt':words&&source.length>3000?'needShorter':
    blind?'needFinder':
    consent!==licenseKey?'needLicense':
    lips&&!targets.every(item=>item.rights)?'needRights':
    !Number.isInteger(seed)||seed<0||seed>4294967295||!Number.isInteger(steps)||steps<5||steps>50?'needNumbers':undefined

  async function speech(signal:AbortSignal) {
    if(!voice)return new ArrayBuffer(0)
    const long=t('creative.guided.voice')
    if(voice.size>100000000)throw Error(long)
    await refuseLong(voice,600,long,t('creative.guided.voiceRead'))
    const buffer=await new OfflineAudioContext(1,1,16000).decodeAudioData(await voice.arrayBuffer())
      .catch(()=>{throw Error(t('creative.guided.voiceRead'))})
    if(buffer.duration>600)throw Error(long)
    const mono=await toMono16k(buffer,600)
    signal.throwIfAborted()
    const samples=new Int16Array(mono.length)
    for(let i=0;i<mono.length;i++)samples[i]=Math.round(32767*Math.max(-1,Math.min(1,mono[i])))
    if(samples.byteLength+(input?.size??0)>LIMIT)throw Error(t('creative.guided.voiceAndFilm'))
    return samples.buffer
  }

  /** One request. Faces and tracking come back as notes, everything else also as a file. */
  async function transform(signal:AbortSignal,kind:Kind,at=0){
    if(!model||!input)return
    const pcm=lips&&(kind==='video'||kind==='preview')?await speech(signal):new ArrayBuffer(0)
    signal.throwIfAborted()
    const header=new TextEncoder().encode(JSON.stringify({
      model:model.id,container,kind,prompt:restoration||sr||lips?"restore":source,audio_guide:!!temporal&&audioGuide,seed,pixels,weight,start,end,
      zoom,pcm_bytes:pcm.byteLength,importance,strength:whole?1:strength,stability,steps,consent:true,guides,
      prepared:!!whole&&prepared,resume:kind==='video'&&resume,gallery:kind==='image'&&gallery,
      ...(lips&&(kind==='faces'?{at}:{targets}))
    }))
    const length=new DataView(new ArrayBuffer(4))
    length.setUint32(0,header.length,true)
    const minutes=pace((percent,paused)=>report(paused?t('creative.guided.waiting',{reason:paused}):t('creative.guided.percent',{percent})))
    const controller=new AbortController()
    const abort=()=>controller.abort()
    signal.addEventListener('abort',abort)
    track(controller)
    estimate(0)
    setProgress({done:0,total:0})
    try{
      const response=await request('/api/workspace/transform',{method:'POST',signal:controller.signal,body:new Blob([length,header,input,pcm]),
        headers:{'Content-Type':'application/octet-stream','Accept':'application/x-studio-render'}})
      const value=await receiveRender(response,p=>{
        setProgress(p)
        estimate(minutes(p))
      },t('models.workspace.renderFailed'))
      signal.throwIfAborted()
      return value
    }catch(error){
      if(!controller.signal.aborted)throw error
    }finally{
      signal.removeEventListener('abort',abort)
      track(undefined)
      setProgress(undefined)
    }
  }

  async function render(kind:Kind) {
    if(missing)return
    // A preview can be made again at any time, the layers on it cannot
    if(kind!=='track'&&output&&(output.layers||!output.saved&&output.kind!=='preview')
      &&!ask(panel.current,t(output.layers?'creative.layers.replace':'creative.guided.replace')))return
    inform('')
    setTracking(undefined)
    await perform(async signal=>{
      const value=await transform(signal,kind)
      if(!value)return inform(t('creative.guided.stopped'))
      if(kind!=='track')setOutput({...value,from:input!.name.replace(/\.[^.]+$/,''),url:URL.createObjectURL(value.blob),kind,saved:!!value.sheet})
      setTracking(value.tracking)
      inform(t('creative.guided.done'))
    })
  }

  async function findFaces(at:number) {
    let value:RenderResult|undefined
    await perform(async signal=>{value=await transform(signal,'faces',at)})
    return value?.faces&&{faces:value.faces,at:value.at??at}
  }
  const seek=(at:number)=>{
    if(!film.current)return
    film.current.pause()
    film.current.currentTime=at
    film.current.scrollIntoView({block:'center'})
  }

  const settings=[container!=='mp4'&&video&&'WebM',resume&&video&&t('work.convert.keeps')].filter(Boolean).join(' · ')
  return <div className="guided" ref={panel}>
    <div className="choice-row" role="group" aria-label={t('work.convert.what')}>
      {PURPOSES.map(id=><button type="button" key={id} aria-pressed={goal===id} disabled={busy} className="work-choice"
        onClick={()=>{aim(id);const first=options.find(m=>purposeOf(m)===id);if(first&&goal!==id)use(first.id)}}>
        <strong>{t(`work.convert.${id}.name`)}</strong><span>{t(`work.convert.${id}.what`)}</span></button>)}
    </div>
    {goal==='follow' && <h4 id="guided-keep">{t('work.convert.keep.title')}</h4>}
    {goal==='follow' && <div className="choice-row" role="group" aria-labelledby="guided-keep">
      {KEEPS.map(id=>{
        const own=fitting.find(m=>keepOf(m)===id), rest=modelsFor('follow',id,all).filter(m=>m.state!=='installed')
        return <button type="button" key={id} aria-pressed={same===id} disabled={busy} className="work-choice" onClick={()=>own?use(own.id):want(id)}>
          <strong>{t(`work.convert.keep.${id}.name`)}</strong><span>{t(`work.convert.keep.${id}.what`)}</span>
          {rest.length>0 && <span>{t('work.convert.keep.load',{size:formatBytes(rest.reduce((sum,m)=>sum+m.size_bytes,0))})}</span>}
        </button>
      })}
    </div>}
    {needed.length>0 && (!model||blind) && <GetModel ids={needed.map(m=>m.id)} catalog={catalog} purpose={goal==='lips'?'video':'image'}>{t('work.convert.need',{count:needed.length})}</GetModel>}
    {!model ? !needed.length && <p className="tool-need">{t('work.convert.install',{what:t(`work.convert.${goal}.models`)})} <ModelsButton purpose={goal==='lips'?'video':'image'} primary/></p> : <fieldset disabled={busy} className="tool-split">
      <div className="tool-form">
        <FileField label={t(wan||temporal||lips?'work.convert.clip':'models.workspace.guideFile')} files={input?[input]:[]} onFiles={([file])=>open(file)} onClear={()=>open()}
          beside={ownVideos && <button type="button" className="btn btn--secondary btn--sm" onClick={()=>offer(true)}><Film size={14} aria-hidden/> {t('creative.timeline.fromVideos')}</button>}
          accept={(wan||temporal||lips?'':'image/png,image/webp,image/jpeg,')+'video/mp4,video/quicktime,video/webm,.mov,.mp4,.webm'}/>
        {words && <Prompt busy={busy} label={t('work.convert.prompt')}/>}
        {lips && <>
          <FileField label={t('models.workspace.lipFile')} accept="audio/*" files={voice?[voice]:[]} onClear={()=>dub(undefined)}
            onFiles={([file])=>{dub(file);setTargets(targets.map(v=>({...v,rights:false})))}}/>
          <p>{t('models.workspace.lipHelp')}</p>
        </>}
        <div className="form-row">
          {fitting.length>1 && <label>{t('models.workspace.guidedModel')} <select data-model value={model.id} onChange={e=>use(e.target.value)}>
            {fitting.map(m=><option value={m.id} key={m.id}>{m.name}{m.variant&&' · '+m.variant}</option>)}
          </select></label>}
          {sr && <label>{t('models.workspace.srScale')} <select value={zoom} onChange={e=>enlarge(+e.target.value)}>
            <option value={2}>2×</option><option value={4}>4×</option>
          </select></label>}
          <label>{t('models.workspace.longEdge')} <select value={pixels} onChange={e=>setPixels(+e.target.value)}>
            {sizes.map(n=><option key={n} value={n}>{wan&&n<832?t('models.workspace.videoRough',{size:n}):n}</option>)}
          </select></label>
        </div>
        {size && result && <p>{t('creative.guided.size',{from:size.width+' × '+size.height,to:result.width+' × '+result.height})}</p>}
        {size && result && result.width*result.height<size.width*size.height*.98 && <p className="guided-warning">{t('creative.guided.smaller')}</p>}
        {temporal && <label><input type="checkbox" checked={audioGuide} onChange={e=>lip(e.target.checked)}/> {t('models.workspace.referenceAudio')}</label>}
        {(whole || control && single) && <label><input type="checkbox" checked={prepared} onChange={e=>guide(e.target.checked)}/> {t(single?'models.workspace.preparedMap':'models.workspace.prepared')}</label>}
        {!restoration && !sr && !whole && <label>{t(lips?'models.workspace.lipMix':model.backend==='mlx'||single&&!control?'models.workspace.mlxBlend':'models.workspace.redraw')} · {Math.round(strength*100)}%
          <input type="range" min={.1} max={1} step={.05} value={strength} onChange={e=>setStrength(+e.target.value)}/></label>}
        {single && video && <p>{t('models.workspace.frameRuns',{limit:sr?600:240})}</p>}
        {!video && <label><input type="checkbox" checked={gallery} onChange={e=>setGallery(e.target.checked)}/> {t('creative.gallery.picture')}</label>}
        <label><input type="checkbox" checked={consent===licenseKey} onChange={e=>approve(e.target.checked?licenseKey:'')}/>
          <span>{t('models.workspace.agree')} · {model.name} · {model.license.name}</span></label>
        <Go label={t(video?resume?'models.workspace.restartRender':'models.workspace.renderFilm':`work.convert.${goal}.go`)} disabled={busy}
          why={missing&&<span id="guided-missing">{t(`creative.guided.${missing}`)}</span>} onClick={()=>void render(video?'video':'image')}>
          {video && <button type="button" className="btn btn--secondary" disabled={!!missing} onClick={()=>void render('preview')}>{t('models.workspace.firstGuide')}</button>}
          {lips && video && <button type="button" className="btn btn--secondary" disabled={!!missing} onClick={()=>void render('track')}>{t('creative.lips.check')}</button>}
        </Go>
        {progress && <p className="is-working">{progress.paused?t('creative.guided.waiting',{reason:progress.paused})
          :progress.total?<>{t('models.workspace.frameCount')} · {formatNumber(progress.done)} / {formatNumber(progress.total)}{eta>0 && ' · '+t('models.workspace.eta')+' ≈ '+formatNumber(eta)+' min'}</>
          :t('creative.guided.loading')}</p>}
        {(video||words) && <More state={settings}>
          <div className="form-row">
            {video && <label>{t('creative.guided.container')} <select value={container} onChange={e=>setContainer(e.target.value)}>
              <option value="mp4">MP4 · H.264</option><option value="webm">WebM · VP8</option>
            </select></label>}
            {(wan||temporal||control) && <label>{t('models.workspace.guideSteps')} <input type="number" min={5} max={50} value={steps} onChange={e=>setSteps(+e.target.value)}/></label>}
            {!sr && !lips && <label>{t('creative.words.seed')} <input type="number" value={seed} min={0} max={4294967295} onChange={e=>setSeed(+e.target.value)}/></label>}
            {control && !single && <label>{t('models.workspace.priority')} <select value={importance} onChange={e=>setImportance(e.target.value)}>
              <option value="balanced">{t('models.workspace.balanceGuide')}</option>
              <option value="control">ControlNet</option><option value="prompt">{t('creative.words.prompt')}</option>
            </select></label>}
            {control && <label>{t('models.workspace.edgeWeight')} · {formatNumber(weight)}
              <input type="range" min={.05} max={2} step={.05} value={weight} onChange={e=>setWeight(+e.target.value)}/></label>}
            {control && !single && <>
              <label>{t('models.workspace.guideStart')} · {Math.round(start*100)}%
                <input type="range" min={0} max={end-.05} step={.05} value={start} onChange={e=>setStart(+e.target.value)}/></label>
              <label>{t('models.workspace.guideEnd')} · {Math.round(end*100)}%
                <input type="range" min={start+.05} max={1} step={.05} value={end} onChange={e=>setEnd(+e.target.value)}/></label>
            </>}
            {video && !sr && !lips && <label>{t('models.workspace.motion')} · {Math.round(stability*100)}%
              <input type="range" min={0} max={1} step={.05} value={stability} onChange={e=>setStability(+e.target.value)}/></label>}
          </div>
          {!!candidates.length && <details>
            <summary>{t('models.workspace.additional')} · {guides.length}</summary>
            {candidates.map(m=>{
              const row=guides.find(v=>v.model===m.id)
              return <div key={m.id} className="control-track">
                <label><input type="checkbox" checked={!!row}
                  disabled={!row && (guides.length>=3 || candidates.some(other=>kindOf(other)===kindOf(m)&&guides.some(v=>v.model===other.id)))}
                  onChange={()=>{approve('');combine(row?guides.filter(v=>v!==row):[...guides,{model:m.id,weight:.5,start:0,end:1}])}}/>
                  {m.name} · {m.license.name}</label>
                {row && (['weight','start','end'] as const).map(key=><label key={key}>
                  {t(key==='weight'?'models.workspace.edgeWeight':key==='start'?'models.workspace.guideStart':'models.workspace.guideEnd')} · {formatNumber(row[key])}
                  <input type="range" min={key==='weight'?.05:key==='end'?row.start+.05:0} max={key==='weight'?2:key==='start'?row.end-.05:1}
                    step={.05} value={row[key]} onChange={e=>combine(guides.map(v=>v===row?{...row,[key]:+e.target.value}:v))}/>
                </label>)}
              </div>
            })}
          </details>}
          {depth && !single && <a target="_blank" rel="noreferrer" href="https://huggingface.co/depth-anything/Depth-Anything-V2-Large">{t('models.workspace.depthTerms')}</a>}
          {video && <label><input type="checkbox" checked={resume} onChange={e=>keep(e.target.checked)}/> {t('models.workspace.recovery')}</label>}
          {(wan||temporal||restoration||model.backend==='mlx'||sr&&!single) &&
            <p>{t(wan?'models.workspace.wanClips':temporal?'models.workspace.temporalHint':restoration?'models.workspace.restoreHint':sr?'models.workspace.srHelp':'models.workspace.mlxFilm')}</p>}
        </More>}
      </div>
      {input && preview && <div className="tool-side">
        {video?<div className="sync-preview">
          <video ref={film} controls className="timeline-view" src={preview} aria-label={t('creative.guided.source')}
            onResize={measured} onLoadedMetadata={measured}/>
          {lips && targets[target] && <span aria-hidden="true" style={{left:targets[target].point[0]*100+'%',top:targets[target].point[1]*100+'%'}}/>}
        </div>:<img className="timeline-view" src={preview} alt={input.name}
          onLoad={e=>measure({width:e.currentTarget.naturalWidth,height:e.currentTarget.naturalHeight})}/>}
        {lips && video && <LipTargets video={film} targets={targets} setTargets={setTargets} chosen={target} choose={choose} find={findFaces} busy={busy||consent!==licenseKey}/>}
      </div>}
    </fieldset>}
    <p role="status">{info}</p>
    {running && resume && video && <button className="btn btn--secondary" onClick={()=>running.abort()}>{t('models.workspace.pauseRender')}</button>}
    {!!kept?.jobs && <div>
      <p>{t('creative.guided.kept',{size:formatBytes(kept.bytes),count:formatNumber(kept.jobs),
        date:kept.oldest?formatDate(kept.oldest*1000):'?',folder:kept.folder})}</p>
      <button className="btn btn--ghost btn--sm" disabled={busy} onClick={()=>{
        if(ask(panel.current,t('models.workspace.discardCache')))void perform(async()=>{await request('/api/workspace/transform/cache',{method:'DELETE'})})
      }}>{t('models.workspace.clearCache')}</button>
    </div>}
    {choosing && <VideoPick most={1} onClose={()=>offer(false)} onTake={([video])=>{
      offer(false)
      void perform(async signal=>open(await videoFile(video,signal).catch(()=>{signal.throwIfAborted();throw Error(t('creative.guided.videoGone'))})))
    }}/>}
    {tracking && <Passages tracking={tracking} onlyFound={output?.tracking!==tracking} busy={busy}
      pick={lips&&video?seek:undefined}/>}
    {output && <div className="tool-result">
      {output.blob.type.startsWith('video/') ? <>
        <video controls className="timeline-view" src={output.url} aria-label={t('creative.guided.video')}/>
        <p>{t('models.workspace.frameCount')} · {formatNumber(output.frames)}</p>
        {output.hdr && <p>{t('creative.guided.hdr')}</p>}
        {!!output.unposed && <p>{t('creative.guided.unposed',{count:formatNumber(output.unposed)})}</p>}
      </> : <img className="timeline-view" src={output.url} alt={t('creative.guided.image')}/>}
      {output.sheet && <p>{t('creative.gallery.saved',{sheet:output.sheet})}</p>}
      <div className="library-tools">
        <a className="btn btn--secondary btn--sm" href={output.url} onClick={()=>mark(output.url,{saved:true})} download={'Studio.'+output.blob.type.split('/')[1]}>{t('models.workspace.download')} · {output.blob.type.split('/')[1].toUpperCase()}</a>
        {output.blob.type.startsWith('video/') && <KeepVideo key={output.url} film={output.blob} title={t('creative.guided.nameOf',{name:output.from})} onKept={()=>mark(output.url,{saved:true})}/>}
        {output.blob.type.startsWith('video/')?<ToTimeline blob={output.blob} disabled={busy} onAdd={()=>mark(output.url,{saved:true})}/>
          :<LayerEditor key={output.url} blob={output.blob} applyLimit={LIMIT} onApply={open} disabled={busy} onDirty={layers=>mark(output.url,{layers})}/>}
      </div>
    </div>}
  </div>
}
