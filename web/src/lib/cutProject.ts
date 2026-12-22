import {span, type Clip, type Cue, type Motion} from './timeline'

export const looks = ['none','grayscale(1)','sepia(.6)','contrast(1.15) saturate(1.25)','hue-rotate(15deg) saturate(.8)','sepia(.25) saturate(1.1)']
function validMotion(m:Motion,duration:number){
  if(!m || !Array.isArray(m.keys)||m.keys.length>100||!looks.includes(m.effect)||
    !Number.isFinite(m.seconds)||m.seconds<0||m.seconds>30||!['fade','wipe'].includes(m.transition))throw RangeError()
  let prev=-1
  for(const k of m.keys){
    if(!k || ![k.x,k.y,k.zoom,k.opacity,k.time].every(Number.isFinite) || k.time<0 || k.time<=prev ||
      k.time>duration+.001||Math.abs(k.x)>100||Math.abs(k.y)>100||k.zoom<.1||k.zoom>5||k.opacity<0||k.opacity>1)throw RangeError()
    prev=k.time
  }
  return m
}
type Edit = Pick<Clip,'start'|'end'|'at'|'gain'|'fade'|'pan'|'motion'|'cutIn'|'cutOut'> & {source:number}
type Asset = {name:string; type:string; size:number}
type Header = {format:'StudioCut1'; sources:Asset[]; edits:Edit[]; cues:Cue[]; filter:string; edge?:number; burn?:boolean}
export const MAX_CLIPS=12, MAX_CUES=100, MAX_SECONDS=600, MAX_FILE=250_000_000
// The same file can have another length in another browser: a compressed end is padded differently
const SLACK=.25

// One length-prefixed UTF-8 header followed by each original file once, including split clips.
export function saveCut(clips:Clip[], cues:Cue[], filter:string, edge=1280, burn=true) {
  const sources = [...new Set(clips.map(c=>c.file))]
  const header:Header = {
    format:'StudioCut1', sources:sources.map(({name,type,size})=>({name,type,size})),
    edits:clips.map(({file,start,end,at,gain,fade,pan,motion,cutIn,cutOut})=>({source:sources.indexOf(file),start,end,at,gain,fade,pan,motion,cutIn,cutOut})),
    // Also those that no clip shows at the moment: a longer clip brings them back. `clip` is the place in `edits`
    cues:cues.map(({from,to,text,clip,off})=>{
      const place=clips.findIndex(c=>c.id===clip)
      return {from,to,text,...(place>=0 && {clip:place+1}),...(off && {off})}
    }),filter,edge,burn,
  }
  const bytes=new TextEncoder().encode(JSON.stringify(header))
  if(bytes.length>4_000_000) throw RangeError()
  const size=new DataView(new ArrayBuffer(4))
  size.setUint32(0,bytes.length,true)
  return new Blob([size,bytes,...sources],{type:'application/octet-stream'})
}

export async function readCut(file:Blob,decode:(file:File)=>Promise<Clip>,signal:AbortSignal) {
  const size=new DataView(await file.slice(0,4).arrayBuffer()).getUint32(0,true)
  if(!size || size>4_000_000 || size+4>file.size) throw RangeError()
  let offset=4+size
  const {format,sources,edits,cues,filter,edge=1280,burn=true}:Header=JSON.parse(await file.slice(4,offset).text())
  if(![1280,1920,2560,3840].includes(edge)||format!=='StudioCut1'||!Array.isArray(sources)||!sources.length||sources.length>MAX_CLIPS||
    !Array.isArray(edits)||!edits.length||edits.length>MAX_CLIPS||!Array.isArray(cues)||cues.length>MAX_CUES||
    !looks.includes(filter)||new Set(edits.map(e=>e.source)).size!==sources.length) throw RangeError()
  const files=sources.map(({name,type,size})=>{
    if(typeof name!=='string'||name.length>512||typeof type!=='string'||type.length>128||
      (type!=='' && !/^(audio|video)\/[\w.+-]+$/.test(type))||
      !Number.isSafeInteger(size)||size<=0||size>MAX_FILE||offset+size>file.size) throw RangeError()
    const source=new File([file.slice(offset,offset+size)],name,{type})
    offset+=size
    return source
  })
  if(offset!==file.size) throw RangeError()
  const assets:Clip[]=[]
  try {
    let total=0
    for(const f of files){
      signal.throwIfAborted()
      const asset=await decode(f)
      assets.push(asset)
      if((total+=asset.duration)>1200) throw RangeError()
    }
    signal.throwIfAborted()
    const clips=edits.map(({source,start,end,at,gain,fade,pan,motion,cutIn,cutOut},i)=>{
      const asset=assets[source]
      if(!Number.isInteger(source)||!asset||![start,end,at,gain,fade,pan].every(Number.isFinite)||
        start<0||end<=start||end>asset.duration+SLACK||start>=asset.duration||at<0||gain<0||gain>3||fade<0||fade>30||Math.abs(pan)>1)
        throw RangeError()
      return {...asset,id:i+1,cutIn:!!cutIn,cutOut:!!cutOut,start,end:Math.min(end,asset.duration),at,gain,fade,pan,motion:motion===undefined?undefined:validMotion(motion,asset.duration+SLACK)}
    })
    const duration=span(clips)
    if(duration>MAX_SECONDS+SLACK||cues.some(c=>!Number.isFinite(c.from)||!Number.isFinite(c.to)||Math.abs(c.from)>2*MAX_SECONDS||
      c.to<=c.from||c.to>3*MAX_SECONDS||typeof c.text!=='string'||c.text.length>4000||
      c.clip!==undefined&&!clips.some(v=>v.id===c.clip))) throw RangeError()
    return {clips,cues:cues.map(({from,to,text,clip,off})=>({from,to,text,...(clip && {clip}),...(off && {off:true})})),filter,edge,burn:burn!==false}
  } catch(error) {
    for(const a of assets) URL.revokeObjectURL(a.url)
    throw error
  }
}
