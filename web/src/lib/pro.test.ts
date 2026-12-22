import {expect,it,vi} from 'vitest'
import {executeFlow,node,validFlow} from './flow'
import {maskAlpha,neutral,toneTable} from './layerProject'
import {mix,sampleRate,splitClip,subtitles,type Clip} from './timeline'

it('routes independent branches, repeats, retries and merges the surviving values',async()=>{
  const controller=new AbortController()
  const nodes=[{...node(1),kind:'unique' as const},
    {...node(2,[1]),kind:'substitute' as const,instruction:'{{iteration}} {{input}}',repeat:2,condition:'red'},
    {...node(3,[1]),kind:'infer' as const,instruction:'skip',condition:'red',invert:true},
    {...node(4,[2,3]),kind:'infer' as const,instruction:'translate',retries:1},
    {...node(5,[4,1]),kind:'substitute' as const,instruction:'{{4}} + {{1}}'}]
  const infer=vi.fn().mockRejectedValueOnce(Error()).mockResolvedValue('done')
  const report=vi.fn()
  await executeFlow(nodes,'red\nred',controller.signal,infer,report,'invalid')
  expect(infer).toHaveBeenCalledTimes(2)
  expect(infer).toHaveBeenCalledWith('translate','2 1 red')
  expect(report).toHaveBeenCalledWith(3)
  expect(report).toHaveBeenCalledWith(5,'done + red')
})
it('refuses cycles, imported actions, excessive retries and disconnected variables',async()=>{
  expect(validFlow([node(1,[2]),node(2,[1])])).toBe(false)
  expect(validFlow([{...node(1),kind:'shell'}])).toBe(false)
  expect(validFlow([{...node(1),retries:3}])).toBe(false)
  await expect(executeFlow([{...node(1),kind:'substitute',instruction:'{{3}}'}],'x',
    new AbortController().signal,vi.fn(),vi.fn(),'invalid')).rejects.toThrow('invalid')
})
it('cancels before calling the language model',async()=>{
  const c=new AbortController()
  c.abort()
  const model=vi.fn()
  await expect(executeFlow([{...node(1),instruction:'do'}],'a',c.signal,model,vi.fn(),'bad')).rejects.toThrow()
  expect(model).not.toHaveBeenCalled()
})
it('preserves pixels with the neutral curve and feathers in layer coordinates',()=>{
  expect([...toneTable(neutral)]).toEqual(Array.from({length:256},(_,i)=>i))
  const g={...neutral,shape:'ellipse' as const,radiusX:50,feather:20}
  expect(maskAlpha(g,95,50)).toBeCloseTo(.5)
  expect(maskAlpha({...g,inverse:true},50,50)).toBe(0)
  expect(maskAlpha(g,0,0)).toBe(0)
})
it('keeps split audio aligned, mixes offsets, normalizes peaks and escapes cues',()=>{
  const pcm=new Float32Array(sampleRate).fill(.75)
  const clip={start:0,end:1,at:1,fade:0,gain:1,id:0,audio:{numberOfChannels:1,getChannelData:()=>pcm}} as unknown as Clip
  const parts=splitClip(clip,1.5,2)!
  const samples=mix(parts)
  expect(samples.length).toBe(2*sampleRate)
  expect(samples[0]).toBe(0)
  expect(samples[sampleRate*1.5]).toBe(.75)
  expect(mix([clip,clip])[sampleRate]).toBe(1)
  expect(subtitles([{from:1.02,to:6,text:'<title>'}])).toContain('00:00:01.020 --> 00:00:06.000\n&lt;title&gt;')
})
it('builds a reproducible arrangement with matching WAV and MIDI duration',async()=>{
  const {arrange,variation}=await import('./music')
  const score=[60,64,67,0,60,62,69,67]
  const opts={bars:4,seed:73,drums:true,bass:true,instrument:24,style:'swing'} as const
  expect(variation(score,4,73)).toEqual(variation(score,4,73))
  const song=arrange(JSON.stringify(score),120,2,opts)
  expect(song.wav.size).toBe(44+8*24000*2)
  const bytes=new Uint8Array(await song.midi.arrayBuffer())
  expect(new DataView(bytes.buffer).getUint32(18)).toBe(bytes.length-22)
  expect(bytes.includes(153)).toBe(true)
})
