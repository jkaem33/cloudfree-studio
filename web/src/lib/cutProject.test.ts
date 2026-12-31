import {it,expect,vi} from 'vitest'
import {filmOrder, saveCut, readCut} from './cutProject'
import {closeGap,filmLength,filmSize,stereo,splitClip,swapClips,type Clip} from './timeline'
import {encodeWav} from './dictation'

const sample=new File(['sound'],'piano.wav',{type:'audio/wav'})
const clip={file:sample,url:'blob:source',video:false,id:1,start:0,end:3,duration:3,at:0,pan:-.5,gain:1,fade:0}
const signal=new AbortController().signal
it('keeps cuts, mix, look and captions without duplicating media',async()=>{
  const decode=vi.fn(async (file:File)=>({...clip,file}))
  const tracks=splitClip(clip,2,2)!
  const cues=[{from:0,to:2,text:'Ä ♪'}]
  const data=saveCut({clips:tracks,cues,filter:'grayscale(1)'})
  const result=await readCut(data,decode,signal)
  expect(decode).toHaveBeenCalledTimes(1)
  expect(result.clips[0].file).toBe(result.clips[1].file)
  expect(await result.clips[0].file.text()).toEqual('sound')
  expect(result.clips[1]).toMatchObject({at:2,start:2,pan:-.5})
  expect(result.filter).toBe('grayscale(1)')
  expect(result.cues).toEqual(cues)
})
it('refuses truncated media, unsupported filters, invalid offsets and cancelled restores',async()=>{
  const data=saveCut({clips:[clip],cues:[],filter:'none'})
  const decode=async()=>clip
  await expect(readCut(data.slice(0,-1),decode,signal)).rejects.toThrow()
  await expect(readCut(saveCut({clips:[clip],cues:[],filter:'url(remote)'}),decode,signal)).rejects.toThrow()
  await expect(readCut(saveCut({clips:[{...clip,at:-1}],cues:[],filter:'none'}),decode,signal)).rejects.toThrow()
  await expect(readCut(data,decode,AbortSignal.abort())).rejects.toThrow()
})
it('preserves left and right with independent balance and PCM interleaving',async()=>{
  const audio={numberOfChannels:2,getChannelData:(i:number)=>Float32Array.of(i?-.5:1)}
  const [l,r]=stereo([{...clip,audio} as unknown as Clip])
  expect(l[0]).toBe(1)
  expect(r[0]).toBe(-.25)
  const data=new DataView(await encodeWav(l,24000,r).arrayBuffer())
  expect(data.getUint16(22,true)).toBe(2)
  expect(data.getUint16(32,true)).toBe(4)
  expect(data.getInt16(44,true)).toBe(32767)
  expect(data.getInt16(46,true)).toBe(-8192)
})

const video=(id:number,at:number,length:number,more:Partial<Clip>={}):Clip=>({...clip,file:sample,id,video:true,start:0,end:length,duration:length,at,pan:0,width:832,height:512,...more})
const song=(id:number,at:number,length:number,more:Partial<Clip>={}):Clip=>({...video(id,at,length),video:false,width:undefined,height:undefined,...more})
const places=(clips:Clip[])=>clips.map(c=>[c.id,c.at])

it('moves the clips behind a shortened or removed one, so that no black gap is left',()=>{
  const film=[video(1,0,8),video(2,8,4),video(3,12,5),song(4,0,20),song(5,9,2)]
  const end=film.map(c=>c.id===1?{...c,end:3}:c)
  // music that began before stays, a sound that began with a later clip goes with it
  expect(places(closeGap(film,end,1))).toEqual([[1,0],[2,3],[3,7],[4,0],[5,4]])
  const begin=film.map(c=>c.id===1?{...c,start:5}:c)
  expect(places(closeGap(film,begin,1))).toEqual([[1,0],[2,3],[3,7],[4,0],[5,4]])
  expect(places(closeGap(film,film.slice(1),1))).toEqual([[2,0],[3,4],[4,0],[5,1]])
  // longer again: they make room
  const short=closeGap(film,end,1)
  expect(places(closeGap(short,short.map(c=>c.id===1?{...c,end:8}:c),1))).toEqual(places(film))
  // a shorter sound and the end of the last clip move nothing
  expect(closeGap(film,film.map(c=>c.id===4?{...c,end:2}:c),4).every((c,i)=>c.at===film[i].at)).toBe(true)
  expect(closeGap(film,film.map(c=>c.id===3?{...c,end:2}:c),3).every((c,i)=>c.at===film[i].at)).toBe(true)
})
it('keeps overlaps and pictures laid over a clip when it gets shorter',()=>{
  const film=[video(1,0,8),video(2,7,4),video(3,2,1)]
  expect(places(closeGap(film,film.map(c=>c.id===1?{...c,end:5}:c),1))).toEqual([[1,0],[2,4],[3,2]])
})
it('swaps two neighbours without a gap and leaves the transition in its place',()=>{
  const film=[video(1,0,8),video(2,7,4,{motion:{keys:[],effect:'none',transition:'wipe',seconds:1}}),video(3,11,5)]
  const swapped=swapClips(film,film[1],-1)
  expect(places(swapped)).toEqual([[2,0],[1,3],[3,11]])
  expect(swapped.map(c=>c.motion?.seconds)).toEqual([0,1,undefined])
  expect(swapped[1].motion).toMatchObject({transition:'wipe',effect:'none'})
  expect(swapClips(film,film[0],-1)).toBe(film)
  expect(places(swapClips(film,film[2],-1))).toEqual([[1,0],[3,7],[2,12]])
})
it('ends the film with the last picture, and with the last sound on request',()=>{
  const film=[video(1,0,8),video(2,8,4),song(3,0,200)]
  expect(filmLength(film)).toBe(12)
  expect(filmLength(film,true)).toBe(200)
  expect(filmLength([song(1,0,30)])).toBe(30)
})
it('fades out a song that is longer than the film',()=>{
  const audio={numberOfChannels:1,getChannelData:()=>new Float32Array(24000*20).fill(.5)} as unknown as AudioBuffer
  const [left]=stereo([video(1,0,6),song(2,0,20,{audio})],6)
  expect(left).toHaveLength(6*24000)
  expect(left[4*24000]).toBeCloseTo(.5)
  expect(left[5.25*24000]).toBeCloseTo(.5*.5**1.5)
  expect(left.at(-1)).toBeCloseTo(0,2)
  // one that fits is not touched
  expect(stereo([video(1,0,20),song(2,0,20,{audio})],20)[0].at(-1)).toBeCloseTo(.5)
})
it('keeps the size of the largest video in the shape of the first',()=>{
  expect(filmSize([video(1,0,3,{width:1920,height:1080})])).toEqual([1920,1080])
  expect(filmSize([video(1,0,3),video(2,3,3,{width:1920,height:1080})])).toEqual([1920,1180])
  expect(filmSize([video(1,0,3,{width:1920,height:1080})],1280)).toEqual([1280,720])
  expect(filmSize([video(1,0,3)],1920)).toEqual([832,512])
  const [w,h]=filmSize([video(1,0,3,{width:4096,height:4096})])
  expect(w*h).toBeLessThanOrEqual(3840*2160)
  expect(filmSize([video(1,0,3,{width:7680,height:4320})])).toEqual([3840,2160])
})
it('opens an older project as it was and a new one also in an older version',async()=>{
  const film=[video(1,0,2),song(2,0,5)]
  const decode=async(file:File)=>file.type.startsWith('video/')?video(0,0,2,{file}):song(0,0,5,{file})
  const files=[new File(['v'],'a.mp4',{type:'video/mp4'}),sample]
  const saved=saveCut({clips:film.map((c,i)=>({...c,file:files[i]})),cues:[],filter:'none',name:'Holiday'})
  expect(await readCut(saved,decode,signal)).toMatchObject({edge:0,whole:false,name:'Holiday'})
  const text=await saved.text()
  // what 4.0.1 looks at
  expect(text).toContain('"edge":1280,"auto":true')
  const old=new TextEncoder().encode(text.slice(4,text.lastIndexOf('}')+1).replace(',"auto":true','').replace(',"whole":false','').replace(',"name":"Holiday"',''))
  const size=new DataView(new ArrayBuffer(4))
  size.setUint32(0,old.length,true)
  // its film went on until the song was over
  expect(await readCut(new Blob([size,old,...files]),decode,signal)).toMatchObject({edge:1280,whole:true,name:''})
})
it('orders a film with every file once and leaves out what is not heard in it',async()=>{
  const [first,second]=splitClip({...video(1,0,4),audio:{} as AudioBuffer},2,2)!
  const order=await filmOrder('Sea',[first,second,song(3,0,9),song(4,5,9,{audio:{} as AudioBuffer})],{size:[832,512],seconds:4,filter:'none',cues:[]})
  const length=new DataView(await order.slice(0,4).arrayBuffer()).getUint32(0,true)
  const head=JSON.parse(await order.slice(4,4+length).text())
  expect(head).toMatchObject({title:'Sea',sources:[sample.size],drawn:[],cut:{width:832,height:512,duration:4,captions:[]}})
  expect(head.cut.edits).toHaveLength(2)
  expect(head.cut.edits[1]).toMatchObject({source:0,video:true,sound:true,start:2,end:4,at:2,cutIn:true,cutOut:false,motion:{keys:[],transition:'fade',seconds:0,effect:'none'}})
  expect(order.size).toBe(4+length+sample.size)
})
