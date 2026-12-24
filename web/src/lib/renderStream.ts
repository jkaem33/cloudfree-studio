import {request} from '../api/client'
import {t} from '../i18n'

/** Passages of a film with and without lip sync, in seconds. */
export type Segment = {from:number;to:number;state:'synced'|'missing'|'stopped'|'cut'|'ambiguous'|'before_target'|'silent'}
export type Tracking = {synced:number;skipped:number;stopped_at:number|null;segments:Segment[]}
/** A face in the picture: left, top, width and height as parts of it. */
export type Face = [number,number,number,number]
export type RenderNotes = {phase?:string|null; paused?:string|null; unposed?:number; tracking?:Tracking; faces?:Face[]; at?:number; /** The clip was HDR and became an ordinary film. */ hdr?:boolean}
export type RenderProgress = RenderNotes & {done:number;total:number; /** Seconds the whole job may take, from the catalog's guide values. */ estimate?:number}
export type RenderResult = RenderNotes & {blob:Blob;frames:number;seconds?:number;sheet?:string}

/**
 * Follows a long job. Screen readers hear every quarter of the way (`say`), not a new number every
 * two seconds. Returns the minutes left: measured, before that from the server's estimate, else 0.
 */
export function pace(say:(percent:number,paused?:string|null)=>void) {
  let told:string|undefined
  let first:{done:number;time:number}|undefined
  let minutes=0
  return ({done,total,paused,estimate}:RenderProgress)=>{
    const percent=total?Math.floor(done/total*4)*25:0
    const text=paused||String(percent)
    if(text!==told)say(percent,paused)
    told=text
    // Frames kept from an earlier run come at once and say nothing about the speed
    if(paused||!done)first=undefined
    else if(!first)first={done,time:performance.now()}
    else if(done>first.done&&total>done)minutes=Math.ceil((performance.now()-first.time)*(total-done)/(done-first.done)/60000)
    return minutes||(estimate&&total>done?Math.ceil(estimate*(total-done)/total/60):0)
  }
}

/** Finished films that did not arrive (films.py). `FILMS_CHANGED` asks the list to look again. */
export const FILMS='/api/workspace/films'
export const FILMS_CHANGED='studio:films'
const TRIES=3

/** The film is finished and waits on the server: only the handover is repeated, never the rendering. */
async function fetchFilm(id:string,size:number,media:string):Promise<Blob> {
  for(let i=1;;i++){
    try{
      const blob=await (await request(FILMS+'/'+id)).blob()
      if(blob.size!==size)throw Error()
      return blob.slice(0,size,media)
    }catch{
      if(i===TRIES)throw Error(t('creative.films.missed'))
      await new Promise(ok=>setTimeout(ok,300*i))
    }
  }
}

/** The Mac app crashes when loose pieces of 2 GB are joined, so they become file-backed parts before. */
const PART = 64*1024**2

/**
 * Lines of text about the progress, a last line about the result, then exactly its bytes. The last
 * line may share a chunk with the data. Without `media` there are only notes (faces, tracking).
 */
export async function receiveRender(response:Response, progress:(value:RenderProgress)=>void, failure:string):Promise<RenderResult> {
  const reader=response.body?.getReader()
  if(!reader) throw Error(failure)
  const decoder=new TextDecoder()
  let line='',total=0,loose=0
  let header:RenderNotes&{frames:number;size:number;media?:string;seconds?:number;sheet?:string;kept?:string}|undefined
  let chunks:BlobPart[]=[]
  const parts:Blob[]=[]
  const pack=()=>{parts.push(new Blob(chunks));chunks=[];loose=0}
  try {
    for(;;) {
      const {done,value}=await reader.read()
      if(done)break
      let chunk=value
      while(chunk.length && !header) {
        const next=chunk.indexOf(10)
        line+=decoder.decode(next<0?chunk:chunk.subarray(0,next),{stream:next<0})
        if(line.length>32768)throw Error(failure)
        if(next<0)break
        chunk=chunk.subarray(next+1)
        const entry=JSON.parse(line)
        line=''
        if(entry.error)throw Error(String(entry.error))
        if('size' in entry){
          const media=['image/png','video/mp4','video/webm'].includes(entry.media)
          if(!Number.isSafeInteger(entry.frames)||entry.frames<1||!Number.isSafeInteger(entry.size)||
             (media?entry.size<1:entry.media!==undefined||entry.size!==0))throw Error(failure)
          header=entry
        }else if(Number.isFinite(entry.done)&&Number.isFinite(entry.total))progress(entry)
        else throw Error(failure)
      }
      if(header && chunk.length){
        total+=chunk.length
        if(total>header.size)throw Error(failure)
        chunks.push(chunk.slice())
        loose+=chunk.length
        if(loose>=PART)pack()
      }
    }
    if(!header||total!==header.size)throw Error(failure)
    if(loose)pack()
    const {media,size:_,kept,...notes}=header
    // Only now the server may let go of it
    if(kept)void request(FILMS+'/'+kept,{method:'DELETE'}).catch(()=>window.dispatchEvent(new Event(FILMS_CHANGED)))
    return {...notes,blob:new Blob(parts,{type:media})}
  }catch(error){
    if(!header?.kept || !header.media)throw error
    const {media,size,kept,...notes}=header
    try{
      // Stopped by the person: the film stays in the list
      if(error instanceof DOMException && error.name==='AbortError')throw error
      const blob=await fetchFilm(kept,size,media)
      void request(FILMS+'/'+kept,{method:'DELETE'}).catch(()=>{})
      return {...notes,blob}
    }finally{window.dispatchEvent(new Event(FILMS_CHANGED))}
  }finally{
    await reader.cancel().catch(()=>{})
    reader.releaseLock()
  }
}
