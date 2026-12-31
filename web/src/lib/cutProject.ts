import {filmLength, plain, span, type Clip, type Cue, type Motion} from './timeline'
import {captionPicture} from './timelineStage'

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
export type Project = {clips:Clip[]; cues:Cue[]; filter:string; edge?:number; burn?:boolean; whole?:boolean; name?:string}
/** `auto`, `whole` and `name` are not known to 4.0.1: it reads `edge` and shows a film until its last sound has ended. */
type Header = {format:'StudioCut1'; sources:Asset[]; edits:Edit[]; cues:Cue[]; filter:string; edge?:number; auto?:boolean; whole?:boolean; name?:string; burn?:boolean}
/** Long sides a film can have, besides that of its own videos (0). */
export const EDGES=[1280,1920,2560,3840]
export const MAX_CLIPS=12, MAX_CUES=200, MAX_SECONDS=600, MAX_FILE=250_000_000
// The same file can have another length in another browser: a compressed end is padded differently
const SLACK=.25

/** Header and files in one piece, as the project file and the order of a film have them. */
function pack(header:object,files:Blob[]) {
  const bytes=new TextEncoder().encode(JSON.stringify(header))
  if(bytes.length>4_000_000) throw RangeError()
  const size=new DataView(new ArrayBuffer(4))
  size.setUint32(0,bytes.length,true)
  return new Blob([size,bytes,...files],{type:'application/octet-stream'})
}
/** What the server needs to write this film: its measures, then the clips and the captions as they are drawn here (cut_film.py). */
export async function filmOrder(title:string,clips:Clip[],{size,seconds,filter,cues}:{size:[number,number];seconds:number;filter:string;cues:Cue[]}) {
  const heard=clips.filter(c=>c.at<seconds && (c.video || c.audio && c.gain))
  const sources=[...new Set(heard.map(c=>c.file))]
  const captions=[],drawn:Blob[]=[]
  for(const {from,to,text} of cues){
    const {canvas,top}=captionPicture(size,text)
    drawn.push(await new Promise<Blob>((ok,fail)=>canvas.toBlob(b=>b?ok(b):fail(RangeError()),'image/png')))
    captions.push({start:from,end:to,top})
  }
  return pack({title,sources:sources.map(f=>f.size),drawn:drawn.map(f=>f.size),cut:{
    width:size[0],height:size[1],duration:seconds,filter,captions,
    edits:heard.map(({file,video,audio,start,end,at,gain,fade,pan,motion,cutIn,cutOut})=>(
      {source:sources.indexOf(file),video,sound:!!audio,start,end,at,gain,fade,pan,motion:motion??plain,cutIn:!!cutIn,cutOut:!!cutOut})),
  }},[...sources,...drawn])
}

// One length-prefixed UTF-8 header followed by each original file once, including split clips.
export function saveCut({clips,cues,filter,edge=0,burn=true,whole=false,name=''}:Project) {
  const sources = [...new Set(clips.map(c=>c.file))]
  const header:Header = {
    format:'StudioCut1', sources:sources.map(({name,type,size})=>({name,type,size})),
    edits:clips.map(({file,start,end,at,gain,fade,pan,motion,cutIn,cutOut})=>({source:sources.indexOf(file),start,end,at,gain,fade,pan,motion,cutIn,cutOut})),
    // Also those that no clip shows at the moment: a longer clip brings them back. `clip` is the place in `edits`
    cues:cues.map(({from,to,text,clip,off})=>{
      const place=clips.findIndex(c=>c.id===clip)
      return {from,to,text,...(place>=0 && {clip:place+1}),...(off && {off})}
    }),filter,edge:edge||nearest(clips),...(!edge && {auto:true}),burn,whole,...(name && {name}),
  }
  return pack(header,sources)
}
/** The size 4.0.1 takes for a film that is to be as large as its videos. */
function nearest(clips:Clip[]) {
  const long=Math.max(...clips.map(c=>Math.max(c.width??0,c.height??0)))
  return EDGES.find(e=>e>=long)??EDGES.at(-1)!
}

export async function readCut(file:Blob,decode:(file:File)=>Promise<Clip>,signal:AbortSignal) {
  const size=new DataView(await file.slice(0,4).arrayBuffer()).getUint32(0,true)
  if(!size || size>4_000_000 || size+4>file.size) throw RangeError()
  let offset=4+size
  const {format,sources,edits,cues,filter,edge=1280,auto,whole,name,burn=true}:Header=JSON.parse(await file.slice(4,offset).text())
  if(!EDGES.includes(edge)||format!=='StudioCut1'||!Array.isArray(sources)||!sources.length||sources.length>MAX_CLIPS||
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
    return {clips,cues:cues.map(({from,to,text,clip,off})=>({from,to,text,...(clip && {clip}),...(off && {off:true})})),filter,edge:auto===true?0:edge,burn:burn!==false,
      // Earlier films went on until the last sound was over: such a project opens as it was
      whole:whole===undefined?duration>filmLength(clips)+.05:whole===true,
      name:typeof name==='string'?name.slice(0,120):''}
  } catch(error) {
    for(const a of assets) URL.revokeObjectURL(a.url)
    throw error
  }
}
