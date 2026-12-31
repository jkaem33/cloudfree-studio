import {geometry,wrapText,type Clip,type Cue} from './timeline'
import {lookPainter} from './looks'
import {wholeLength} from './mediaLength'

/** `size`: of the film that is made of it. */
export type Scene={clips:Clip[]; filter:string; size:[number,number]; cues:Cue[]}
/** The preview is never larger than this: a film in 4K would only keep the computer busy. */
const PREVIEW=1280

/**
 * How much earlier a video starts than its clip, in seconds. Browsers need 40 to 150 ms from play()
 * to the first moving picture, a different time each time. So its pictures wait here until the sound
 * is there, instead of being shown when they happen to come.
 */
const AHEAD=.2
/** Waiting pictures of one video at most: 60 a second for that time. */
const WAITING=12
/** Pixels of the waiting pictures of all videos together: 16 pictures in 4K, about 530 MB. */
const WAITING_PIXELS=16*3840*2160
type Picture={canvas:HTMLCanvasElement;time:number}
type Item={url:string;video:HTMLVideoElement;waiting:Picture[]}

function loadVideo(url:string,signal?:AbortSignal) {
  return new Promise<HTMLVideoElement>((resolve,reject)=>{
    const video=document.createElement('video')
    video.playsInline=true
    video.muted=true
    video.preload='auto'
    video.onloadeddata=()=>resolve(video)
    video.onerror=()=>reject(Error('Video'))
    signal?.addEventListener('abort',()=>reject(signal.reason),{once:true})
    video.src=url
  })
}
export async function videoFacts(url:string) {
  const video=await loadVideo(url)
  const duration=await wholeLength(video)
  const {videoWidth:width,videoHeight:height}=video
  video.removeAttribute('src')
  video.load()
  return {duration,width,height}
}

/** A caption as it stands in a film of this size, and how far below the upper edge. The preview shows this very picture smaller. */
export function captionPicture([w,h]:[number,number],text:string) {
  const canvas=document.createElement('canvas'),size=Math.max(14,Math.round(Math.min(w,h)/18)),line=size*1.3
  const measure=canvas.getContext('2d')!
  measure.font=size+'px sans-serif'
  const lines=wrapText(text,w*.88,part=>measure.measureText(part).width)
  // Of a text that does not fit, the film shows the end
  const height=Math.min(h,Math.ceil(lines.length*line+size*.4)), top=Math.max(0,Math.round(h-h*.05-height))
  Object.assign(canvas,{width:w,height})
  // A new size empties the canvas and its settings
  const ctx=canvas.getContext('2d')!
  ctx.fillStyle='#000b';ctx.fillRect(0,0,w,height)
  ctx.font=size+'px sans-serif'
  ctx.fillStyle='white';ctx.textAlign='center';ctx.textBaseline='middle'
  lines.forEach((part,i)=>ctx.fillText(part,w/2,height-size*.2-line*(lines.length-i-.5),w*.96))
  return {canvas,top}
}

/** Draws the timeline on a canvas: the preview. The server writes the film with the same places, looks and transitions (cut_film.py). */
export function openStage(surface:HTMLCanvasElement) {
  const videos=new Map<number,Item>()
  // Used canvases, for the next picture of any video. `held`: the pixels of these and of all that wait
  const spare:HTMLCanvasElement[]=[]
  let held=0
  const forget=(item:Item,count=item.waiting.length)=>{for(const p of item.waiting.splice(0,count))spare.push(p.canvas)}
  const resize=(canvas:HTMLCanvasElement,width:number,height:number)=>{
    held+=width*height-canvas.width*canvas.height
    Object.assign(canvas,{width,height})
  }
  /** A canvas of this size, undefined when too much waits already. */
  function canvasFor(width:number,height:number) {
    let canvas=spare.pop()
    if(canvas?.width===width && canvas.height===height)return canvas
    if(canvas)resize(canvas,0,0)
    while(spare.length && held+width*height>WAITING_PIXELS)resize(spare.pop()!,0,0)
    if(held+width*height>WAITING_PIXELS)return
    canvas??=Object.assign(document.createElement('canvas'),{width:0,height:0})
    resize(canvas,width,height)
    return canvas
  }
  /** Keeps every picture together with its time in the film. `currentTime` does not say which one is shown. */
  function watch(id:number,video:HTMLVideoElement) {
    video.requestVideoFrameCallback?.((_,{mediaTime})=>{
      const item=videos.get(id)
      if(item?.video!==video)return
      watch(id,video)
      if(video.paused || video.seeking || item.waiting.length>=WAITING)return
      const last=item.waiting.at(-1)
      if(last && mediaTime<=last.time)return
      // Never larger than the film
      const scale=Math.min(1,Math.max(surface.width/video.videoWidth,surface.height/video.videoHeight)*(zoomed?4:1))
      const width=Math.max(1,Math.round(video.videoWidth*scale)),height=Math.max(1,Math.round(video.videoHeight*scale))
      const canvas=canvasFor(width,height)
      if(!canvas)return
      canvas.getContext('2d',{alpha:true})!.drawImage(video,0,0,width,height)
      item.waiting.push({canvas,time:mediaTime})
    })
  }
  const painter=lookPainter()
  const ctx=surface.getContext('2d',{alpha:false})!
  let scene:Scene={clips:[],filter:'none',size:[1280,720],cues:[]}
  let caption:{key:string;canvas:HTMLCanvasElement;top:number}|undefined
  // A clip that is enlarged needs the full detail of its video
  let zoomed=false
  const release=(id:number)=>{
    const item=videos.get(id)
    if(!item)return
    videos.delete(id)
    const {video}=item
    video.pause()
    video.removeAttribute('src')
    video.load()
    forget(item)
    for(const canvas of spare.splice(0))resize(canvas,0,0)
  }
  return {
    async setup(next:Scene,signal?:AbortSignal) {
      const film=next.clips.filter(c=>c.video)
      for(const [id,{url}] of videos)if(!film.some(c=>c.id===id && c.url===url))release(id)
      for(const c of film){
        if(!videos.has(c.id)){
          const video=await loadVideo(c.url,signal)
          videos.set(c.id,{url:c.url,video,waiting:[]})
          watch(c.id,video)
        }
        signal?.throwIfAborted()
      }
      scene=next
      zoomed=film.some(c=>c.motion?.keys.some(k=>k.zoom>1))
      if(!film.length)return
      const scale=Math.min(1,PREVIEW/Math.max(...next.size))
      const [width,height]=next.size.map(side=>Math.max(2,Math.round(side*scale/2)*2))
      if(surface.width!==width || surface.height!==height)Object.assign(surface,{width,height})
    },
    /** One picture. While playing, the videos run by themselves. */
    draw(at:number,playing:boolean,failed:()=>void=()=>{}) {
      const w=surface.width,h=surface.height
      ctx.fillStyle='#111';ctx.fillRect(0,0,w,h)
      for(const c of scene.clips) {
        const item=videos.get(c.id), v=item?.video
        if(!v)continue
        const pos=at-c.at+c.start
        if(pos<c.start || pos>=c.end){
          if(playing && pos>=c.start-AHEAD && pos<c.start){if(v.paused)void v.play().catch(failed)}
          else if(!v.paused){v.pause();forget(item)}
          continue
        }
        let picture:HTMLVideoElement|HTMLCanvasElement=v
        if(playing){
          // The newest picture whose time has come; the next ones wait for the sound
          const due=item.waiting.filter(p=>p.time<=pos+.005).length
          if(due>1)forget(item,due-1)
          if(item.waiting.length)picture=item.waiting[0].canvas
          // Only a real jump: in WebKit every seek and every other speed makes the picture stand still
          // A video that has ended keeps its last picture; play() would start it again at the beginning.
          // WebKit pauses it a moment before it says `ended`
          let over=v.ended || v.paused && v.currentTime>=v.duration-.1
          const now=v.currentTime
          if((now<pos-.25 || now>pos+AHEAD+.25) && !v.seeking && !(over && pos>=now)){forget(item);v.currentTime=pos;over=false}
          if(v.paused && !over)void v.play().catch(failed)
        }
        const g=geometry(w,h,v.videoWidth,v.videoHeight,c,pos)
        const look=[scene.filter,c.motion?.effect].filter(f=>f && f!=='none').join(' ')
        ctx.save()
        ctx.beginPath();ctx.rect(0,0,w*g.wipe,h);ctx.clip()
        ctx.globalAlpha=g.alpha
        // Coloured at the size at which it is shown, never larger than the video itself
        ctx.drawImage(look?painter.paint(picture,Math.min(g.width,v.videoWidth),Math.min(g.height,v.videoHeight),look):picture,g.x,g.y,g.width,g.height)
        ctx.restore()
      }
      const cue=scene.cues.find(c=>c.from<=at && at<c.to)
      if(!cue)return
      const key=[...scene.size,cue.text].join()
      if(caption?.key!==key)caption={key,...captionPicture(scene.size,cue.text)}
      const scale=h/scene.size[1]
      ctx.drawImage(caption.canvas,0,caption.top*scale,w,caption.canvas.height*scale)
    },
    /** Starts the videos visible at this moment and waits until their pictures move. */
    async start(at:number) {
      const items=scene.clips.filter(c=>c.video && at>=c.at && at<c.at+c.end-c.start).map(c=>videos.get(c.id)!)
      if(!items.length)return
      const from=items.map(i=>i.video.currentTime)
      this.draw(at,true)
      const moving=()=>items.every((item,i)=>item.waiting.length>1 || item.video.ended || item.video.currentTime>from[i]+AHEAD)
      for(let i=0;i<60 && !moving();i++)await new Promise(ok=>setTimeout(ok,5))
    },
    pause() {for(const item of videos.values()){item.video.pause();forget(item)}},
    /** Moves every visible video to this moment and waits until its picture is there. */
    async seek(at:number,signal?:AbortSignal) {
      await Promise.all(scene.clips.map(c=>{
        // A later clip waits at its beginning
        const item=videos.get(c.id), v=item?.video, pos=Math.max(c.start,at-c.at+c.start)
        if(item)forget(item)
        if(!v || pos>=c.end || Math.abs(v.currentTime-pos)<.01 && !v.seeking)return
        return new Promise<void>((ok,fail)=>{
          v.onseeked=()=>ok()
          v.onerror=()=>fail(Error('Video'))
          signal?.addEventListener('abort',()=>fail(signal.reason),{once:true})
          v.currentTime=pos
        })
      }))
    },
    close() {
      for(const id of [...videos.keys()])release(id)
      painter.close()
    },
  }
}
export type Stage=ReturnType<typeof openStage>
