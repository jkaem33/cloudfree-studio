// @vitest-environment jsdom
import {expect,it,vi} from 'vitest'
import {openStage} from './timelineStage'
import type {Clip} from './timeline'

it('keeps the last picture of a video that ends a moment before its clip',async()=>{
  const video=Object.assign(document.createElement('video'),{load:()=>{},pause:vi.fn(),play:vi.fn(async()=>{})})
  const state={paused:false,ended:false,currentTime:1.9,duration:2,seeking:false,videoWidth:64,videoHeight:36}
  for(const key of Object.keys(state) as (keyof typeof state)[])
    Object.defineProperty(video,key,{get:()=>state[key],set:v=>{Object.assign(state,{[key]:v})}})
  Object.defineProperty(video,'src',{set:()=>queueMicrotask(()=>video.onloadeddata!(new Event('loadeddata')))})
  const make=document.createElement.bind(document)
  vi.spyOn(document,'createElement').mockImplementation(((tag:string)=>tag==='video'?video:make(tag)) as never)
  const pictures=vi.fn()
  const context=new Proxy({drawImage:pictures} as Record<string,unknown>,{get:(own,key:string)=>own[key]??(()=>{}),set:()=>true})
  vi.spyOn(HTMLCanvasElement.prototype,'getContext').mockReturnValue(context as never)
  const stage=openStage(make('canvas') as HTMLCanvasElement)
  const clip={id:1,url:'blob:a',video:true,start:0,end:2.3,at:0,duration:2.3,gain:1,fade:0,pan:0} as Clip
  await stage.setup({clips:[clip],filter:'none',edge:1280,cues:[]})
  stage.draw(1.9,true)
  Object.assign(state,{paused:true,currentTime:1.95})
  stage.draw(1.97,true)
  state.ended=true
  stage.draw(2.25,true)
  expect(video.play).not.toHaveBeenCalled()
  expect(state.currentTime).toBe(1.95)
  expect(pictures).toHaveBeenCalledTimes(3)
  // Back in the film it runs again
  stage.draw(.5,true)
  expect(state.currentTime).toBe(.5)
  expect(video.play).toHaveBeenCalledTimes(1)
  vi.restoreAllMocks()
})

it('shows the picture that belongs to the sound, not the one that came last',async()=>{
  const video=Object.assign(document.createElement('video'),{load:()=>{},pause:vi.fn(),play:vi.fn(async()=>{})})
  const state={paused:false,ended:false,currentTime:0,duration:9,seeking:false,videoWidth:64,videoHeight:36}
  for(const key of Object.keys(state) as (keyof typeof state)[])
    Object.defineProperty(video,key,{get:()=>state[key],set:v=>{Object.assign(state,{[key]:v})}})
  Object.defineProperty(video,'src',{set:()=>queueMicrotask(()=>video.onloadeddata!(new Event('loadeddata')))})
  let arrive:VideoFrameRequestCallback=()=>{}
  video.requestVideoFrameCallback=callback=>{arrive=callback;return 1}
  const make=document.createElement.bind(document)
  vi.spyOn(document,'createElement').mockImplementation(((tag:string)=>tag==='video'?video:make(tag)) as never)
  const surface=make('canvas') as HTMLCanvasElement, copies=new Map<unknown,number>(), shown:unknown[]=[]
  let time=0
  vi.spyOn(HTMLCanvasElement.prototype,'getContext').mockImplementation(function(this:HTMLCanvasElement){
    return new Proxy({drawImage:(source:unknown)=>{
      if(this===surface)shown.push(copies.get(source)??'video')
      else if(source===video)copies.set(this,time)
    }} as Record<string,unknown>,{get:(own,key:string)=>own[key]??(()=>{}),set:()=>true}) as never
  })
  const stage=openStage(surface)
  const clip=(id:number,at:number)=>({id,url:'blob:a',video:true,start:0,end:4,at,duration:9,gain:1,fade:0,pan:0}) as Clip
  await stage.setup({clips:[clip(1,2)],filter:'none',edge:1280,cues:[]})
  // Started before its clip begins, so its pictures are early
  state.paused=true
  stage.draw(1.7,true)
  expect(video.play).not.toHaveBeenCalled()
  stage.draw(1.85,true)
  expect(video.play).toHaveBeenCalledTimes(1)
  state.paused=false
  for(time of [0,.04,.08,.12,.16])arrive(0,{mediaTime:time} as VideoFrameCallbackMetadata)
  expect(shown).toEqual([])
  for(const at of [2,2.03,2.05,2.13])stage.draw(at,true)
  expect(shown).toEqual([0,0,.04,.12])
  // No newer picture yet: the last one stays
  stage.draw(2.3,true)
  expect(shown.at(-1)).toBe(.16)
  vi.restoreAllMocks()
})
