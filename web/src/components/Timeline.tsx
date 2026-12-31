import {ArrowUpRight,ChevronDown,ChevronUp,Film} from 'lucide-react'
import {useCallback,useEffect,useMemo,useRef,useState, useEffectEvent} from 'react'
import {videosApi,type Video} from '../api/videos'
import {formatNumber,useT} from '../i18n'
import {downloadText} from '../lib/chatExport'
import {encodeWav,recordClock,toMono16k} from '../lib/dictation'
import {transcribe} from '../lib/audioTools'
import {EDGES,filmOrder,looks,MAX_CLIPS,MAX_CUES,MAX_FILE,MAX_SECONDS,readCut,saveCut} from '../lib/cutProject'
import {plain,interpolate,type Motion,mix,stereo,sampleRate,span,filmLength,filmSize,closeGap,neighbour,swapClips,splitClip,subtitles,subRip,readSubtitles,followCues,shownCues,speechParts,type Clip,type Cue} from '../lib/timeline'
import {refuseLong} from '../lib/mediaLength'
import {readText} from '../lib/textFile'
import {openStage,videoFacts,type Scene,type Stage} from '../lib/timelineStage'
import {keepPage,undoKeys,useHistory,useUndoAnywhere} from '../lib/history'
import {ask,useUnsaved} from '../lib/unsaved'
import {followed,isWorking,putVideo,useVideos} from '../state/videos'
import {sizeLabel} from '../lib/format'
import {nameWith} from '../lib/videoDraft'
import {CutMade} from './CutMade'
import {FileField} from './FileField'
import {ModelsButton} from './ModelsButton'
import {More} from './ToolPane'
import {NumberField} from './NumberField'
import {TimelineTrack} from './TimelineTrack'
import {IconButton} from './ui'
import {videoFile} from './videoActions'
import {VideoPick} from './VideoPick'
import './creative.css'

function Wave({clip}:{clip:Clip}) {
  const view=useRef<HTMLCanvasElement>(null)
  useEffect(()=>{
    const canvas=view.current!,ctx=canvas.getContext('2d')!
    ctx.clearRect(0,0,canvas.width,canvas.height)
    const data=clip.audio?.getChannelData(0)
    if(!data) return
    ctx.fillStyle=getComputedStyle(canvas).color
    const step=(clip.end-clip.start)*sampleRate/canvas.width
    for(let i=0;i<canvas.width;i++){
      const start=Math.floor(clip.start*sampleRate+step*i)
      let peak=0
      for(let j=start;j<start+step && j<data.length;j+=Math.max(1,Math.floor(step/100))) peak=Math.max(peak,Math.abs(data[j]))
      const h=Math.min(30,peak*30*clip.gain)
      ctx.fillRect(i,30-h,1,2*h+1)
    }
  },[clip])
  return <canvas className="timeline-wave" ref={view} width={1000} height={60}/>
}

/** What Undo brings back and what the project file holds. */
type Cut={clips:Clip[]; cues:Cue[]; filter:string;
  /** Long side of the film, 0: as its videos. */ edge:number;
  /** Goes on until the last sound is over, not only to the last picture. */ whole:boolean;
  /** Of the film; empty: after its first clip. */ name:string; burn:boolean}
const empty:Cut={clips:[],cues:[],filter:'none',edge:0,whole:false,name:'',burn:true}
/** Bounds the history by its sound: ten decoded minutes take 115 MB. */
function trimSound(past:Cut[]) {
  const seen=new Set<AudioBuffer>()
  const kept:Cut[]=[]
  let bytes=0
  for(const cut of past.slice(-50).reverse()){
    for(const {audio} of cut.clips)if(audio && !seen.has(audio)){
      seen.add(audio)
      bytes+=audio.length*audio.numberOfChannels*4
    }
    if(bytes>512*1024**2)break
    kept.unshift(cut)
  }
  return kept
}

type Props={/** The way to a first clip, for somebody who has none yet. */ newClip?:()=>void; noCaptions?:string|null; canInstall?:boolean; active:boolean; busy:boolean; cpu:string; progress?:(text:string)=>void
  /** Why no film can be made here. */ noFilm?:string
  /** Leaves the workspace for the video area. */ onShow?:(id:string)=>void
  /** 'goes on': what was begun is not over when the task ends. */
  perform:(task:(signal:AbortSignal)=>Promise<void>,result?:'goes on')=>Promise<void>}
export function Timeline({busy,cpu,perform,active,noCaptions,canInstall,newClip,noFilm,onShow,progress=()=>{}}:Props) {
  const t=useT()
  const {now:cut,past,future,change,replace,undo,redo,events}=useHistory<Cut>(empty,trimSound)
  const {clips,filter,edge,burn,whole}=cut
  const [saved,setSaved]=useState<Cut>(empty)
  const [cursor,seek]=useState(0)
  const [out,setOut]=useState<{url:string;cut:Cut;kept?:boolean}>()
  /** The film the server makes or has made of this cut. */
  const [made,setMade]=useState<{id:string;cut:Cut}>()
  const film=useVideos(s=>made && s.videos.find(v=>v.id===made.id))
  const ownVideos=useVideos(s=>s.videos.some(v=>v.state==='done' && !!v.url))
  const [picking,pick]=useState(false)
  const [problem,setProblem]=useState('')
  const [playing,setPlaying]=useState(false)
  const counter=useRef(0)
  const box=useRef<HTMLElement>(null)
  const canvas=useRef<HTMLCanvasElement>(null)
  const owned=useRef(new Set<string>())
  const duration=filmLength(clips,whole)
  const size=useMemo(()=>filmSize(clips,edge),[clips,edge])
  const at=Math.min(cursor,duration)
  const cues=useMemo(()=>shownCues(cut.cues,duration),[cut.cues,duration])
  const written=useMemo(()=>cues.filter(c=>c.text.trim()),[cues])
  const playable=duration>0 && duration<=MAX_SECONDS
  const visual=clips.some(c=>c.video)
  const result=out?.cut===cut?out:undefined
  // Sound that is heard after the last picture: only then there is something to decide
  const beyond=visual && span(clips)>filmLength(clips)+.05
  const first=(clips.find(c=>c.video)??clips[0])?.file.name.replace(/\.[^.]+$/,'')??''
  // A film that was cut before is not cut twice in its name
  const title=cut.name.trim() || (first.endsWith(t('creative.timeline.nameOf',{name:''}).trim())?first.slice(0,120):nameWith(name=>t('creative.timeline.nameOf',{name}),first))
  const working=!!film && isWorking(film) && made?.cut===cut
  const finished=film?.state==='done' && !!film.url && made?.cut===cut
  useUndoAnywhere(box,active && !busy,undo,redo)
  useUnsaved(clips.length>0 && cut!==saved || !!result && !result.kept)
  // Undo can bring back every clip, so their addresses stay until the end
  useEffect(()=>{const urls=owned.current;return ()=>urls.forEach(url=>URL.revokeObjectURL(url))},[])
  useEffect(()=>()=>{if(out)URL.revokeObjectURL(out.url)},[out?.url]) // eslint-disable-line react-hooks/exhaustive-deps
  // It is seen here: no message about it is needed
  useEffect(()=>{
    if(!active || !made)return
    followed.add(made.id)
    return ()=>{followed.delete(made.id)}
  },[active,made])

  const scene=useMemo<Scene>(()=>({clips,filter,size,cues:burn?written:[]}),[clips,filter,size,burn,written])
  const stage=useRef<Stage>(undefined)
  const player=useRef<()=>void>(undefined)
  const wanted=useRef<{scene:Scene;at:number}>(undefined)
  const showing=useRef<Promise<void>>(undefined)
  /** Shows the newest wish only: a dragged playhead asks far more often than a video can seek. */
  const show=useCallback((next:Scene,time:number)=>{
    wanted.current={scene:next,at:time}
    showing.current??=(async()=>{
      try{
        while(wanted.current && canvas.current){
          const {scene:s,at:moment}:{scene:Scene;at:number}=wanted.current
          wanted.current=undefined
          stage.current??=openStage(canvas.current)
          await stage.current.setup(s)
          // The last moment already lies behind the last picture
          const last=Math.max(0,Math.min(moment,filmLength(s.clips)-.05))
          await stage.current.seek(last)
          if(!wanted.current)stage.current.draw(last,false)
        }
      }catch{ /* Making the film and saving name a file that cannot be read any more */ }
      finally{showing.current=undefined}
    })()
  },[])
  useEffect(()=>{if(active && visual && !playing && !busy && !finished)show(scene,at)},[active,visual,playing,busy,finished,scene,at,show])
  const halt=useCallback(()=>player.current?.(),[])
  useEffect(()=>halt,[halt,cut,active,busy])
  useEffect(()=>()=>{stage.current?.close();stage.current=undefined},[])

  async function play() {
    if(playing)return halt()
    const from=at>=duration-.05?0:at
    const context=new AudioContext()
    let stopped=false
    const stop=()=>{
      if(stopped)return
      stopped=true
      player.current=undefined
      document.removeEventListener('visibilitychange',stop)
      stage.current?.pause()
      void context.close().catch(()=>{})
      setPlaying(false)
    }
    player.current=stop
    document.addEventListener('visibilitychange',stop)
    setPlaying(true)
    try{
      await context.resume()
      await showing.current
      if(visual && canvas.current){
        stage.current??=openStage(canvas.current)
        await stage.current.setup(scene)
        await stage.current.seek(from)
        if(!stopped)await stage.current.start(from)
      }
      if(stopped)return
      const [left,right]=stereo(clips,duration),buffer=context.createBuffer(2,left.length,sampleRate)
      buffer.getChannelData(0).set(left)
      buffer.getChannelData(1).set(right)
      const source=context.createBufferSource()
      source.buffer=buffer
      source.connect(context.destination)
      source.start(0,from)
      const begin=context.currentTime
      let shown=0
      const step=()=>{
        if(stopped)return
        const time=from+context.currentTime-begin
        if(time>=duration){seek(duration);return stop()}
        if(visual)stage.current?.draw(time,true)
        // The slider moves ten times a second; every picture would render the whole tool
        if(Math.abs(time-shown)>.1){shown=time;seek(time)}
        ;(canvas.current?.ownerDocument.defaultView??window).requestAnimationFrame(step)
      }
      step()
    }catch{stop()}
  }

  const edit=(next:Clip[],gesture?:string)=>{
    setProblem('')
    change(now=>({...now,clips:next,cues:followCues(now.cues,now.clips,next)}),gesture)
  }
  const setCues=(next:(all:Cue[])=>Cue[],gesture?:string)=>change(now=>({...now,cues:next(now.cues)}),gesture)

  async function decode(file:File):Promise<Clip> {
    const {name}=file
    if(file.size>MAX_FILE) throw Error(t('creative.timeline.size',{name,limit:formatNumber(MAX_FILE/1e6)}))
    const unreadable=t('creative.timeline.unreadable',{name}), long=t('creative.timeline.length',{name,minutes:MAX_SECONDS/60})
    const url=URL.createObjectURL(file)
    try{
      const video=file.type.startsWith('video/')
      const {duration:seconds,...pixels}=video?await videoFacts(url):{duration:undefined}
      if(!video) await refuseLong(file,MAX_SECONDS,long,unreadable)
      const context=new OfflineAudioContext(2,1,sampleRate)
      const audio=(seconds??0)<=MAX_SECONDS ? await context.decodeAudioData(await file.arrayBuffer()).catch(()=>undefined) : undefined
      const length=seconds ?? audio?.duration
      if(!length || !Number.isFinite(length)) throw Error(unreadable)
      if(length>MAX_SECONDS) throw Error(long)
      return {id:0,file,url,video,audio,...pixels,duration:length,start:0,end:length,at:0,gain:1,fade:0,pan:0}
    } catch(error) {
      URL.revokeObjectURL(url)
      throw error instanceof Error && error.message!=='Video' ? error : Error(unreadable)
    }
  }
  /** Several files are taken in order: videos join the end, each sound begins at the playhead. */
  async function add(files:File[],signal:AbortSignal) {
    let list=clips
    for(const file of files){
      if(list.length>=MAX_CLIPS) throw Error(t('creative.timeline.count',{count:MAX_CLIPS}))
      const clip=await decode(file)
      const start=clip.video?span(list.filter(c=>c.video)):at
      const sources=new Map(list.map(c=>[c.file,c.duration]))
      const reason=clip.duration+start>MAX_SECONDS ? t('creative.timeline.length',{name:file.name,minutes:MAX_SECONDS/60}) :
        [...sources.values()].reduce((s,d)=>s+d,0)+clip.duration>2*MAX_SECONDS ? t('creative.timeline.sources',{minutes:2*MAX_SECONDS/60}) : ''
      if(signal.aborted || reason) {
        URL.revokeObjectURL(clip.url)
        signal.throwIfAborted()
        throw Error(reason)
      }
      owned.current.add(clip.url)
      list=[...list,{...clip,id:++counter.current,at:start}]
      edit(list)
    }
  }
  async function collect(videos:Video[],signal:AbortSignal) {
    const files:File[]=[]
    for(const video of videos)files.push(await videoFile(video,signal).catch(()=>{signal.throwIfAborted();throw Error(t('video.act.cutFailed'))}))
    await add(files,signal)
  }
  async function restore(file:File,signal:AbortSignal){
    let project
    try { project=await readCut(file,decode,signal) }
    catch {
      signal.throwIfAborted()
      throw Error(t('models.workspace.badCut'))
    }
    counter.current=Math.max(counter.current,project.clips.length)
    for(const c of project.clips)owned.current.add(c.url)
    replace(()=>project,true)
    setSaved(project)
    setProblem('')
    seek(0)
  }
  /** The browser reads the source files only now. One that was moved would end the download without a word. */
  async function readable(files:File[]) {
    for(const file of files){
      try { await file.slice(0,1).arrayBuffer() }
      catch { throw Error(t('creative.timeline.moved',{name:file.name})) }
    }
  }
  async function save() {
    await readable(clips.map(c=>c.file))
    const link=document.createElement('a')
    link.href=URL.createObjectURL(saveCut(cut))
    link.download='Studio.cfcut'
    document.body.appendChild(link)
    link.click()
    link.remove()
    setSaved(cut)
    window.setTimeout(()=>URL.revokeObjectURL(link.href),60000)
  }
  async function wav() {
    const [left,right]=stereo(clips,duration)
    setOut({url:URL.createObjectURL(encodeWav(left,sampleRate,right)),cut})
  }
  const takeClip=useEffectEvent(({file,files=[file!],onAdd}:{file?:File;files?:File[];onAdd?:()=>void})=>{
    if(!busy)void perform(async signal=>{await add(files,signal);onAdd?.()})
  })
  useEffect(()=>{
    const receive=(e:Event)=>takeClip((e as CustomEvent<Parameters<typeof takeClip>[0]>).detail)
    window.addEventListener('studio:clip',receive)
    return ()=>window.removeEventListener('studio:clip',receive)
  },[])
  async function caption(signal:AbortSignal) {
    const samples=mix(clips,duration),buf=new AudioBuffer({length:samples.length,numberOfChannels:1,sampleRate})
    buf.getChannelData(0).set(samples)
    const rate=16000, mono=await toMono16k(buf,MAX_SECONDS)
    const parts=speechParts(mono,rate)
    const found:Cue[]=[]
    for(const [i,{from,to}] of parts.entries()) {
      signal.throwIfAborted()
      progress(t('creative.timeline.listening',{percent:Math.round(i/parts.length*100)}))
      // The recognition needs at least a third of a second
      const part=new Float32Array(Math.max(to-from,5200))
      part.set(mono.subarray(from,to))
      const res=await transcribe(encodeWav(part),cpu,signal)
      if(res.text.trim())found.push({from:from/rate,to:Math.min(to/rate,duration),text:res.text.trim().slice(0,4000)})
    }
    if(!found.length)throw Error(t('creative.timeline.noSpeech'))
    setCues(()=>found.slice(0,MAX_CUES))
  }
  async function openCues(file:File) {
    const found=file.size<4_000_000?readSubtitles(readText(await file.arrayBuffer()).text):[]
    if(!found.length)throw Error(t('creative.timeline.badCues'))
    setCues(()=>found.slice(0,MAX_CUES))
    if(found.length>MAX_CUES)setProblem(t('creative.timeline.tooManyCues',{count:MAX_CUES}))
  }
  /** The order goes to the server with all its files. After that the film no longer needs this window. */
  async function movie(signal:AbortSignal) {
    if(film && made?.cut===cut && film.state!=='done')return putVideo(await videosApi.again(film.id))
    await readable(clips.map(c=>c.file))
    progress(t('creative.timeline.handing'))
    const order=await filmOrder(title,clips,{size,seconds:duration,filter,cues:scene.cues})
    const video=await videosApi.cut(order,signal)
    putVideo(video)
    setMade({id:video.id,cut})
  }
  /** Another length of a clip: the ones behind it move along, no black gap is left. */
  const shorten=(c:Clip,changes:Partial<Clip>,gesture?:string)=>edit(closeGap(clips,clips.map(x=>x===c?{...x,...changes}:x),c.id),gesture)
  const dragged=useRef<Clip[]>(undefined)
  function drag(c:Clip,edge:'start'|'end',value:number) {
    dragged.current??=clips
    const old=dragged.current.find(x=>x.id===c.id)
    if(!old)return
    // The rest of the clip stays where it is while its beginning is held
    const start=Math.max(0,Math.min(value,old.end-.05)), end=Math.min(old.duration,Math.max(value,old.start+.05))
    const next=edge==='start'?{start,at:Math.max(0,old.at+start-old.start),cutIn:false}:{end,cutOut:false}
    edit(clips.map(x=>x===c?{...x,...next}:x),'trim'+c.id)
    halt()
    seek(edge==='start'?next.at??0:old.at+end-old.start-.05)
  }
  function drop(id:number) {
    const before=dragged.current, old=before?.find(c=>c.id===id)
    dragged.current=undefined
    if(!before || !old?.video)return
    change(now=>{
      const next=closeGap(before,now.clips.map(c=>c.id===id?{...c,at:old.at}:c),id)
      return {...now,clips:next,cues:followCues(now.cues,now.clips,next)}
    },'trim'+id)
    // The first picture that is left stands where the clip begins
    if(clips.find(c=>c.id===id)?.at!==old.at)seek(old.at)
  }
  const lookNames:Record<string,string>=Object.fromEntries(looks.map((look,i)=>[look,[t('models.workspace.normal'),t('models.workspace.mono'),
    t('creative.timeline.sepia'),t('models.workspace.contrast'),t('models.workspace.cinemaLook'),t('models.workspace.warmLook')][i]]))

  const project=<>
    <FileField label={t('models.workspace.loadCut')} accept=".cfcut" onFiles={([file])=>{
      if(!clips.length || cut===saved || ask(box.current,t('models.workspace.replaceCut')))void perform(signal=>restore(file,signal))
    }}/>
    {!!clips.length && <button type="button" className="btn btn--secondary btn--sm" disabled={!playable} onClick={()=>void perform(save)}>{t('models.workspace.saveCut')}</button>}
    {(!!past.length||!!future.length) && <>
      <button type="button" className="btn btn--ghost btn--sm" disabled={!past.length} onClick={undo}>{t('models.workspace.back')}</button>
      <button type="button" className="btn btn--ghost btn--sm" disabled={!future.length} onClick={redo}>{t('models.workspace.forward')}</button>
    </>}
  </>

  return <section ref={box} className="timeline" data-empty={!clips.length||undefined} {...events} onKeyDown={e=>{keepPage(e);if(!busy)undoKeys(e,undo,redo)}}>
    {/* what the film looks like, and the way to the finished one: in sight while the clips beside it are changed */}
    <div className="timeline-side" hidden={!clips.length}>
      {active && finished && <CutMade video={film} finished onShow={onShow} onBack={()=>setMade(undefined)}/>}
      <canvas hidden={!visual || finished} className="timeline-view" ref={canvas} role="img" aria-label={t('creative.timeline.preview')}/>
      <fieldset className="tool-form" disabled={busy} hidden={finished}>
        {!!clips.length && <div className="timeline-transport">
          <button type="button" className="btn btn--secondary" disabled={!playable} aria-pressed={playing} onClick={()=>void play()}>
            {playing?t('creative.timeline.pause'):t('creative.timeline.play')}</button>
          <label>{t('models.workspace.playhead')} · {recordClock(at)} / {recordClock(duration)} · {formatNumber(at,{minimumFractionDigits:2,maximumFractionDigits:2})} s
            <input type="range" min={0} step={.01} max={duration} value={at} onChange={e=>{halt();seek(+e.target.value)}}/></label>
        </div>}
        {duration>MAX_SECONDS && <p role="alert">{t('creative.timeline.tooLong',{length:recordClock(duration),minutes:MAX_SECONDS/60})}</p>}
        {beyond && <label><input type="checkbox" checked={whole} onChange={e=>{const on=e.target.checked;change(now=>({...now,whole:on}))}}/> <span>{t('creative.timeline.whole')} <small>{t(whole?'creative.timeline.wholeOn':'creative.timeline.wholeOff')}</small></span></label>}
        {playable && <>
          {visual && !!written.length && <label><input type="checkbox" checked={burn} onChange={e=>{const on=e.target.checked;change(now=>({...now,burn:on}))}}/> {t('creative.timeline.burn')}</label>}
          {visual && <label>{t('video.field.name')}
            <input type="text" maxLength={120} value={cut.name} placeholder={title} onChange={e=>{const name=e.target.value;change(now=>({...now,name}),'name')}}/></label>}
          <div className="tool-go">
            {visual && <button type="button" className="btn btn--primary" disabled={!!noFilm} aria-disabled={working || undefined}
              onClick={()=>{if(working)return;halt();void perform(movie,'goes on')}}>{t('models.workspace.movie')}</button>}
            <button type="button" className={visual?'btn btn--secondary':'btn btn--primary'} onClick={()=>void perform(wav)}>{t('creative.timeline.sound')}</button>
          </div>
          {visual && <p>{noFilm ?? t('creative.timeline.becomes',{length:recordClock(duration),size:sizeLabel(...size)})}</p>}
        </>}
        {active && film && !finished && <CutMade video={film} onShow={onShow} onBack={()=>setMade(undefined)}/>}
        {active && result && <div className="tool-result">
          <audio controls src={result.url}/>
          <div className="library-tools">
            <a className="btn btn--secondary btn--sm" href={result.url} download="Studio.wav" onClick={()=>setOut(old=>old && {...old,kept:true})}>{t('models.workspace.download')} · WAV</a>
          </div></div>}
        {playable && visual && <More state={[edge&&sizeLabel(...size),filter!=='none'&&lookNames[filter]].filter(Boolean).join(' · ')}>
          <div className="form-row">
            <label>{t('models.workspace.look')}
              <select value={filter} onChange={e=>{const look=e.target.value;change(now=>({...now,filter:look}))}}>
                {looks.slice(0,4).map(look=><option key={look} value={look}>{lookNames[look]}</option>)}
              </select>
            </label>
            <label>{t('models.workspace.edgeSize')}
              <select value={edge} onChange={e=>{const long=+e.target.value;change(now=>({...now,edge:long}))}}>
                <option value={0}>{t('creative.timeline.asVideos',{size:sizeLabel(...filmSize(clips))})}</option>
                {EDGES.filter(n=>n<Math.max(...filmSize(clips)) || n===edge).map(n=><option key={n} value={n}>{sizeLabel(...filmSize(clips,n))}</option>)}
              </select>
            </label>
          </div>
        </More>}
      </fieldset>
    </div>

    <fieldset className="tool-form" disabled={busy}>
      <FileField label={t('creative.timeline.drop')} files={[]} multiple accept="video/*,audio/*" disabled={clips.length>=MAX_CLIPS}
        onFiles={files=>void perform(signal=>add(files,signal))}
        beside={ownVideos && <button type="button" className="btn btn--secondary btn--sm" disabled={clips.length>=MAX_CLIPS} onClick={()=>pick(true)}><Film size={14} aria-hidden/> {t('creative.timeline.fromVideos')}</button>}/>
      {problem && <p role="alert">{problem}</p>}
      {!clips.length && <p>{t('creative.timeline.begin')}</p>}
      <div className="library-tools">
        {!clips.length && newClip && <button type="button" className="btn btn--secondary btn--sm" onClick={newClip}>{t('creative.timeline.newClip')} <ArrowUpRight size={14} aria-hidden/></button>}
        {project}
      </div>
      {clips.map(c=>{
        const patch=(changes:Partial<Clip>,gesture?:string)=>edit(clips.map(x=>x===c?{...x,...changes}:x),gesture)
        const motion=c.motion??plain
        const update=(changes:Partial<Motion>,gesture?:string)=>patch({motion:{...motion,...changes}},gesture && c.id+gesture)
        const inside=at>=c.at && at<=c.at+c.end-c.start
        const pos=Math.max(c.start,Math.min(c.end,Math.round((at-c.at+c.start)*100)/100))
        const point=interpolate(motion.keys,pos)
        const others=motion.keys.filter(k=>Math.abs(k.time-pos)>.001)
        const mark=(key?:string,value?:number)=>update({keys:[...others,key?{...point,[key]:value}:point].sort((a,b)=>a.time-b.time)},key)
        const pieces=splitClip(c,at,counter.current+1)
        const range={start:[0,c.end-.05],end:[c.start+.05,c.duration],at:[0,MAX_SECONDS],gain:[0,3],pan:[-1,1],fade:[0,30]} as const
        const numbers=(keys:readonly (keyof typeof range)[])=>keys.map(k=><label key={k}>{t(`models.workspace.clip_${k}`)}
          <NumberField step={.01} min={range[k][0]} max={range[k][1]} value={+c[k].toFixed(3)}
            onValue={value=>{
              const changes={[k]:value,...(k==='fade'||k==='start') && {cutIn:false},...(k==='fade'||k==='end') && {cutOut:false}}
              if(k==='start'||k==='end')shorten(c,changes)
              else patch(changes)
            }}/></label>)
        return <article className="media-track" key={c.id}>
          <div className="tool-row">
            <span className="media-track__name"><strong>{c.file.name}</strong> · {formatNumber(c.duration,{maximumFractionDigits:2})} s</span>
            <button type="button" className="btn btn--secondary btn--sm" disabled={!pieces || clips.length>=MAX_CLIPS} title={t('creative.timeline.splitHere')} onClick={()=>{
              if(pieces){counter.current++;edit(clips.flatMap(x=>x===c?pieces:x))}
            }}>{t('models.workspace.splitClip')}</button>
            {c.video && clips.filter(x=>x.video).length>1 && ([-1,1] as const).map(by=>{
              const Icon=by<0?ChevronUp:ChevronDown, end=!neighbour(clips,c,by)
              return <IconButton key={by} size="sm" label={t(by<0?'creative.timeline.earlier':'creative.timeline.later',{name:c.file.name})} aria-disabled={end||undefined}
                onClick={()=>{if(!end)edit(swapClips(clips,c,by))}}><Icon size={16} aria-hidden/></IconButton>
            })}
            <button type="button" className="btn btn--ghost btn--sm" onClick={()=>edit(closeGap(clips,clips.filter(x=>x!==c),c.id))}>{t('models.library.remove')}</button>
          </div>
          {!c.audio && <p>{t('models.workspace.silent')}</p>}
          <TimelineTrack clip={c} length={Math.max(duration,span([c]))} onTrim={(edge,value)=>drag(c,edge,value)} onDone={()=>drop(c.id)}/>
          {c.audio && <Wave clip={c}/>}
          <div className="form-row form-row--numbers">{numbers(['start','end','at','gain'])}</div>
          <More title="creative.timeline.more" state={motion.keys.length?`${t('models.workspace.motionKeys')} (${motion.keys.length})`:undefined}>
            <div className="form-row form-row--numbers">{numbers(['fade','pan'])}
              {c.video && <>
                <label>{t('creative.timeline.transition')} <select value={motion.transition} onChange={e=>update({transition:e.target.value as Motion['transition']})}>
                  <option value="fade">{t('models.workspace.fadeVideo')}</option><option value="wipe">{t('models.workspace.wipeVideo')}</option>
                </select></label>
                <label>{t('models.workspace.crossLength')}<NumberField min={0} step={.1} max={30} value={motion.seconds} onValue={seconds=>update({seconds})}/></label>
                <label>{t('models.workspace.videoEffect')} <select value={motion.effect} onChange={e=>update({effect:e.target.value})}>
                  {looks.map(look=><option key={look} value={look}>{lookNames[look]}</option>)}
                </select></label>
              </>}
            </div>
            {c.video && <fieldset className="tool-group" disabled={!inside||others.length>=100}>
              <legend>{t('models.workspace.motionKeys')}</legend>
              <p>{t('models.workspace.keyHelp')}</p>
              {!!motion.keys.length && <div className="library-tools">
                {motion.keys.filter(k=>k.time>=c.start&&k.time<=c.end).map(k=><button type="button" key={k.time} className="btn btn--secondary btn--sm"
                  title={t('models.workspace.seekKey')} onClick={()=>seek(c.at+k.time-c.start)}>{formatNumber(k.time)} s</button>)}
              </div>}
              <div className="form-row">
                {(['x','y','zoom','opacity'] as const).map(key=><label key={key}>
                  {key==='x'||key==='y'?key.toUpperCase():t(`models.workspace.${key}`)} · {formatNumber(point[key])}
                  <input type="range" min={key==='zoom'?.1:key==='opacity'?0:-100} max={key==='zoom'?5:key==='opacity'?1:100}
                    step={.01} value={point[key]} onChange={e=>mark(key,+e.target.value)}/>
                </label>)}
              </div>
              <div className="library-tools">
                <button type="button" className="btn btn--secondary btn--sm" onClick={()=>mark()}>{t('models.workspace.addKey')}</button>
                <button type="button" className="btn btn--ghost btn--sm" disabled={others.length===motion.keys.length} onClick={()=>update({keys:others})}>{t('creative.timeline.dropKey')}</button>
              </div>
            </fieldset>}
          </More>
        </article>
      })}
      {playable && <section className="tool-part timeline-captions" aria-label={t('creative.timeline.captions')}>
        <h4>{t('creative.timeline.captions')}</h4>
        <div className="library-tools">
          <button type="button" className="btn btn--secondary btn--sm" disabled={!!noCaptions} onClick={()=>{
            if(!cues.length || ask(box.current,t('creative.timeline.replaceCues')))void perform(caption)
          }}>{t('models.workspace.subtitles')}</button>
          <button type="button" className="btn btn--secondary btn--sm" disabled={cut.cues.length>=MAX_CUES || at>=duration-.1}
            onClick={()=>setCues(all=>[...all,{from:at,to:Math.min(duration,at+3),text:''}])}>{t('creative.timeline.addCue')}</button>
          <FileField label={t('creative.timeline.openCues')} accept=".srt,.vtt" onFiles={([file])=>{
            if(!cues.length || ask(box.current,t('creative.timeline.replaceCues')))void perform(()=>openCues(file))
          }}/>
        </div>
        {noCaptions && <p>{noCaptions} {canInstall && <ModelsButton purpose="voice"/>}</p>}
        {cues.map((c,i)=>{
          const {row}=c
          const patch=(changes:Partial<Cue>,gesture?:string)=>setCues(all=>all.map((v,j)=>j===row?{...v,...changes}:v),gesture)
          return <div key={row} role="group" aria-label={t('creative.timeline.caption',{n:i+1})} className="timeline-cue">
            <label>{t('creative.timeline.from')}<NumberField step={.1} min={0} max={+Math.max(0,c.to-.1).toFixed(2)} value={+c.from.toFixed(2)} onValue={from=>patch({from})}/></label>
            <label>{t('creative.timeline.to')}<NumberField step={.1} min={+(c.from+.1).toFixed(2)} max={+duration.toFixed(2)} value={+c.to.toFixed(2)} onValue={to=>patch({to})}/></label>
            <textarea rows={2} aria-label={t('creative.timeline.caption',{n:i+1})} maxLength={4000} value={c.text} onChange={e=>patch({text:e.target.value},'cue'+row)}/>
            <button type="button" className="btn btn--ghost btn--sm" aria-label={t('creative.timeline.removeCue',{n:i+1})}
              onClick={()=>setCues(all=>all.filter((_,j)=>j!==row))}>{t('models.library.remove')}</button>
          </div>
        })}
        {!!written.length && <div className="library-tools">
          <button type="button" className="btn btn--secondary btn--sm" onClick={()=>downloadText('Studio.srt',subRip(written),'application/x-subrip')}>{t('creative.timeline.saveCues',{kind:'SRT'})}</button>
          <button type="button" className="btn btn--secondary btn--sm" onClick={()=>downloadText('Studio.vtt',subtitles(written),'text/vtt')}>{t('creative.timeline.saveCues',{kind:'WebVTT'})}</button>
        </div>}
      </section>}
    </fieldset>
    {picking && <VideoPick most={MAX_CLIPS-clips.length} onClose={()=>pick(false)} onTake={videos=>{pick(false);void perform(signal=>collect(videos,signal))}}/>}
  </section>
}
