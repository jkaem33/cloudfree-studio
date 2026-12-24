import {it,expect,vi} from 'vitest'
import {saveCut, readCut} from './cutProject'
import {stereo,splitClip,type Clip} from './timeline'
import {encodeWav} from './dictation'

const sample=new File(['sound'],'piano.wav',{type:'audio/wav'})
const clip={file:sample,url:'blob:source',video:false,id:1,start:0,end:3,duration:3,at:0,pan:-.5,gain:1,fade:0}
const signal=new AbortController().signal
it('keeps cuts, mix, look and captions without duplicating media',async()=>{
  const decode=vi.fn(async (file:File)=>({...clip,file}))
  const tracks=splitClip(clip,2,2)!
  const cues=[{from:0,to:2,text:'Ä ♪'}]
  const data=saveCut(tracks,cues,'grayscale(1)')
  const result=await readCut(data,decode,signal)
  expect(decode).toHaveBeenCalledTimes(1)
  expect(result.clips[0].file).toBe(result.clips[1].file)
  expect(await result.clips[0].file.text()).toEqual('sound')
  expect(result.clips[1]).toMatchObject({at:2,start:2,pan:-.5})
  expect(result.filter).toBe('grayscale(1)')
  expect(result.cues).toEqual(cues)
})
it('refuses truncated media, unsupported filters, invalid offsets and cancelled restores',async()=>{
  const data=saveCut([clip],[],'none')
  const decode=async()=>clip
  await expect(readCut(data.slice(0,-1),decode,signal)).rejects.toThrow()
  await expect(readCut(saveCut([clip],[],'url(remote)'),decode,signal)).rejects.toThrow()
  await expect(readCut(saveCut([{...clip,at:-1}],[],'none'),decode,signal)).rejects.toThrow()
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
