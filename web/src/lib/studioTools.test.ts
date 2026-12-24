import { expect, it } from 'vitest'
import type { Model } from '../api/models'
import { lookup } from './agent'
import { makeLayer, pixelAt, trimCanvas, emptyProject } from './layerProject'
import { compose, readScore } from './music'
import { chooseChat, estimate } from './modelChoice'

const layer = makeLayer({width:100, height:50} as ImageBitmap, 'test')
it('maps the brush through rotation, mirroring, border, translation and scale', () => {
  const pos = pixelAt({...layer,angle:90,flip:true,scale:2,x:10,y:15},5, 135, 120)
  expect(pos.x).toBeCloseTo(25)
  expect(pos.y).toBeCloseTo(15)
})
it('keeps hidden and locked layers aligned through a reversible crop', () => {
  const p = {...emptyProject, layers:[layer,{...layer,visible:false,locked:true}]}
  const out = trimCanvas(p,10,20,30,40)!
  expect([out.width,out.height]).toEqual([360,240])
  expect(out.layers.map(l => [l.x,l.y])).toEqual([[-10,-20],[-10,-20]])
  expect(p.layers[0].x).toBe(0)
  expect(trimCanvas(p,400,0,0,0)).toBeUndefined()
  expect(trimCanvas(p,-1,0,0,0)).toBeUndefined()
})
it('creates matching PCM and MIDI including rests and transposition', async () => {
  const data = compose('[0,60,0,0]',120,5,false)
  const wav = new Uint8Array(await data.wav.arrayBuffer())
  expect(wav.length).toBe(44+24000*2)
  expect(wav.slice(44,12044).some(Boolean)).toBe(false)
  expect(wav.slice(12044,24044).some(Boolean)).toBe(true)
  const midi = new Uint8Array(await data.midi.arrayBuffer())
  expect(new DataView(midi.buffer).getUint32(18)).toBe(midi.length-22)
  expect(Array.from(midi.slice(-12))).toEqual([48,144,65,90,48,128,65,0,96,255,47,0])
})
it('rejects invalid scores and out-of-range synthesis settings', () => {
  for (const invalid of ['null','[]','[60.1]','[true]','[100]','["60"]',JSON.stringify(Array(129).fill(60))])
    expect(() => readScore(invalid)).toThrow()
  expect(() => compose('[60]',0,0,true)).toThrow()
  expect(() => compose('[60]',100,13,true)).toThrow()
})
it('reads nested data without traversing inherited properties', () => {
  expect(lookup('{"a":[{"x":true}]}','a.0.x')).toBe('true')
  expect(lookup('{}','constructor.name')).toBeUndefined()
  expect(lookup('null','x')).toBeUndefined()
})
it('prefers measured latency over size only with enough eligible models', () => {
  const a = {id:'a', state:'installed', verified:true, supported:true, roles:['chat'], requires:[],
    fit:{fit:'good'}, license:{requires_acceptance:false}, size_bytes:10} as unknown as Model
  const b = {...a, id:'b', size_bytes:50}
  const rows = [4,3,200].map(seconds => ({id:'b',seconds,at:0}))
  expect(chooseChat([a,b],'speed',false,rows)).toBe(a)
  rows.push({id:'a',seconds:8,at:0})
  expect(estimate('b',rows)).toBe(4)
  expect(chooseChat([a,b],'speed',false,rows)).toBe(b)
  expect(chooseChat([a,{...b,verified:false}],'speed',false,rows)).toBe(a)
})

it('matches only supported catalog entries by name or Hub repo without network access', async () => {
  const {catalogMatches} = await import('./models')
  const wan = {name:'Wan 2.2 TI2V',id:'wan-2.2-ti2v-5b',license:{url:'https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B'},supported:true} as Model
  const list = [wan,{...wan,supported:false},{...wan,retired:true}]
  for (const q of ['wan 2.2','Wan-AI/Wan2.2-TI2V-5B','https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B/tree/main'])
    expect(catalogMatches(list,q)).toEqual([wan])
  expect(catalogMatches(list,'https://other.invalid/Wan-AI/Wan2.2-TI2V-5B')).toEqual([])
})
it('synchronizes custom MIDI lengths with the vocal sample clock',async()=>{
  const {wav,midi}=compose('[69,0,72]',120,0,true,[96,24,48])
  expect(wav.size).toEqual(44+21000*2)
  const pcm=new Int16Array(await wav.arrayBuffer(),44)
  expect(pcm.slice(12000,15000).some(Boolean)).toBe(false)
  expect(Array.from(new Uint8Array(await midi.arrayBuffer()).slice(-20)))
    .toEqual([0,144,69,90,96,128,69,0,24,144,72,90,48,128,72,0,0,255,47,0])
  for(const ticks of [[12],[385,24],[12.1,24],[11,24]])expect(()=>compose('[60,62]',120,0,true,ticks)).toThrow()
})
