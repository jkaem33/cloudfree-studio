import {useEffect,useState} from 'react'
import {request} from '../api/client'
import type {Model} from '../api/models'
import {SPEECH_CHARS,speechBlob} from '../lib/audioTools'
import {pace,receiveRender} from '../lib/renderStream'
import {VIDEO_SIZE,VIDEO_SIZES,videoSizeLabel} from '../lib/videoSizes'
import {errorText} from '../state/studio'
import {formatNumber,useT} from '../i18n'

type Target={name:string;label?:string;license:string;sha256:string;kind:string}
type Props={
  text:string;video:boolean;busy:boolean;voices:Model[];deliver:(blob:Blob)=>void
  perform:(task:(signal:AbortSignal)=>Promise<void>)=>Promise<void>
  progress:(text:string)=>void
}

export function ApprovedOutput({video,text,busy,voices,perform,progress,deliver}:Props){
  const t=useT()
  const [videos,list]=useState<Target[]>([])
  const [failed,fail]=useState('')
  const [id,pick]=useState('')
  const [consent,agree]=useState('')
  const [frames,length]=useState(17)
  const [size,resize]=useState<string>(VIDEO_SIZE)
  useEffect(()=>{
    if(!video)return
    const controller=new AbortController()
    request('/api/workspace/render',{signal:controller.signal}).then(response=>response.json())
      .then((items:Target[])=>list(items.filter(m=>m.kind==='video'))).catch(e=>{if(!controller.signal.aborted)fail(errorText(e))})
    return ()=>controller.abort()
  },[video])
  const choices=video?videos:voices.map(v=>({name:v.id,label:v.name,license:v.license.name,sha256:v.id}))
  const choice=choices.find(v=>v.name===id)||choices[0]
  if(failed)return <p className="result-error">{t('work.error.videos',{detail:failed})}</p>
  if(!choice)return null
  const key=JSON.stringify([choice.name,choice.license,choice.sha256])
  const max=video?3000:SPEECH_CHARS
  const ready=text.trim() && text.length<=max && consent===key
  return <fieldset className="layer-tools" disabled={busy}>
    <label>{t('models.workspace.directOutput')}
      <select value={choice.name} onChange={e=>{pick(e.target.value);agree('')}}>
        {choices.map(v=><option key={v.name} value={v.name}>{v.label||v.name}</option>)}
      </select>
    </label>
    {video && <>
      <label>{t('models.workspace.videoSize')}
        <select value={size} onChange={e=>resize(e.target.value)}>
          {VIDEO_SIZES.map(v=><option key={v} value={v}>{videoSizeLabel(v)}</option>)}
        </select>
      </label>
      <label>{t('models.workspace.frames')}
        <select value={frames} onChange={e=>length(+e.target.value)}>{[17,33,49].map(v=><option key={v}>{v}</option>)}</select>
      </label>
    </>}
    <label><input type="checkbox" checked={key===consent} onChange={e=>agree(e.target.checked?key:'')}/>
      {t('models.workspace.agree')} · {choice.license}</label>
    <button className="btn btn--primary" disabled={!ready} onClick={()=>void perform(async signal=>{
      const clip=video?(await receiveRender(await request('/api/workspace/render',{method:'POST',signal,
        headers:{Accept:'application/x-studio-render'},body:JSON.stringify({
          name:choice.name,license:choice.license,sha256:choice.sha256,prompt:text,consent:true,video_size:size,frames
        })}),pace(percent=>progress(t('creative.guided.percent',{percent}))),t('models.workspace.renderFailed'))).blob:await speechBlob(text,choice.name,1,signal)
      signal.throwIfAborted()
      if(!clip.size||!clip.type.startsWith(video?'video/':'audio/'))throw Error(t('models.workspace.renderFailed'))
      deliver(clip)
    })}>{t('models.workspace.confirmRender')} · {video?'MP4':'WAV'}</button>
    {text.length>max && <p className="tool-note">{t('work.sound.tooLong',{count:formatNumber(text.length),max:formatNumber(max)})}</p>}
  </fieldset>
}
