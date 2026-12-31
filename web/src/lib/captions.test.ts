import {expect,it} from 'vitest'
import {followCues,readSubtitles,sampleRate,shownCues,speechParts,splitClip,stereo,subRip,subtitles,wrapText,type Clip,type Cue} from './timeline'
import {readCut,saveCut} from './cutProject'

const audio={numberOfChannels:1,length:10*sampleRate,getChannelData:()=>new Float32Array(10*sampleRate).fill(.5)} as unknown as AudioBuffer
const file=new File(['video'],'talk.mp4',{type:'video/mp4'})
const clip=(changes:Partial<Clip>={}):Clip=>({file,url:'blob:a',video:true,audio,id:1,start:0,end:10,duration:10,at:0,pan:0,gain:1,fade:0,...changes})
const times=(cues:Cue[])=>cues.map(c=>[c.from,c.to])

it('moves captions with their clip, hides cut ones and brings them back',()=>{
  const film=[clip()], cues=[{from:1,to:3,text:'one'},{from:7,to:9,text:'two'}]
  expect(times(followCues(cues,film,[clip({at:5})]))).toEqual([[6,8],[12,14]])
  // the first two seconds are cut away: everything is heard two seconds earlier
  expect(times(followCues(cues,film,[clip({start:1})]))).toEqual([[0,2],[6,8]])
  const short=[clip({end:5})]
  const cut=followCues(cues,film,short)
  expect(shownCues(cut,5).map(c=>c.text)).toEqual(['one'])
  expect(shownCues(followCues(cut,short,film),10).map(c=>c.text)).toEqual(['one','two'])
  expect(followCues(cues,film,[])).toEqual([])
})
it('keeps captions on the right part after a split',()=>{
  const film=[clip()], parts=splitClip(film[0],5,2)!
  const cues=followCues([{from:1,to:3,text:'one'},{from:7,to:9,text:'two'}],film,parts)
  expect(times(cues)).toEqual([[1,3],[7,9]])
  expect(times(followCues(cues,parts,[parts[0],{...parts[1],at:20}]))).toEqual([[1,3],[22,24]])
})
it('gives captions to the speaking video, not to the music below it',()=>{
  const music=clip({id:2,video:false,file:new File(['x'],'song.mp3')})
  const film=[music,clip()], cue={from:1,to:3,text:'one'}
  expect(times(followCues([cue],film,[{...music,at:4},clip()]))).toEqual([[1,3]])
})
it('does not fade where a clip was split',()=>{
  const parts=splitClip(clip({fade:1}),5,2)!
  const [left]=stereo(parts)
  expect(left[0]).toBe(0)
  expect(left[5*sampleRate-1]).toBe(.5)
  expect(left[5*sampleRate]).toBe(.5)
  expect(left[10*sampleRate-1]).toBe(0)
})
it('cuts speech in a pause, leaves out silence and joins a short rest',()=>{
  const rate=1000, sound=new Float32Array(12500).fill(.5)
  sound.fill(0,4600,4800)
  const parts=speechParts(sound,rate)
  expect(parts[0].from).toBe(0)
  expect(parts[0].to).toBeGreaterThanOrEqual(4600)
  expect(parts[0].to).toBeLessThanOrEqual(4800)
  expect(parts.at(-1)!.to).toBe(12500)
  for(const {from,to} of parts)expect(to-from).toBeGreaterThanOrEqual(1000)
  expect(speechParts(new Float32Array(9000),rate)).toEqual([])
})
it('writes and reads SRT and WebVTT',()=>{
  const cues=[{from:0,to:2.5,text:'A & <b>'},{from:3661.02,to:3663,text:'Ä'}]
  expect(subRip(cues)).toContain('2\n01:01:01,020 --> 01:01:03,000\nÄ')
  expect(readSubtitles(subRip([cues[1]]).replaceAll('\n','\r\n'))).toEqual([cues[1]])
  expect(readSubtitles(subtitles(cues))).toEqual(cues)
  expect(readSubtitles('WEBVTT\n\nNOTE no caption\n\n00:01.000 --> 00:02.000 align:start\nshort')).toEqual([{from:1,to:2,text:'short'}])
  expect(readSubtitles('no captions')).toEqual([])
  expect(readSubtitles('00:01.000 --> 00:02.000\n<v.loud Ann>a <b>b</b> <00:01.500><c.red>c</c> <font color="#fff">d</font> 1 < 2 > 0 <<i>e</i>>')[0].text)
    .toBe('a b c d 1 < 2 > 0 <e>')
})
it('reads captions with endless digits in no time and keeps the ones around them',()=>{
  const digits='1'.repeat(3_000_000), good='00:01.000 --> 00:02.000 line:0 position:50%\nshort'
  const begin=Date.now()
  expect(readSubtitles(`${good}\n\n${digits} --> \nno\n\n1:${digits} -->\nno\n\n${good}`)).toHaveLength(2)
  expect(Date.now()-begin).toBeLessThan(5000)
  expect(readSubtitles('1\n  123:04:05,6 --> 123:04:06.789\nlong ago')).toEqual([{from:442_800+245.6,to:442_800+246.789,text:'long ago'}])
})
it('breaks a long caption into lines that fit',()=>{
  const lines=wrapText('a sentence that is far too long for a narrow picture',20,line=>line.length)
  expect(lines.length).toBeGreaterThan(2)
  expect(lines.every(line=>line.length<=20)).toBe(true)
})
it('keeps captions of cut parts in the project, so that they come back',async()=>{
  const film=[clip({id:7})], short=[clip({id:7,end:5})]
  const cut=followCues([{from:1,to:3,text:'one'},{from:7,to:9,text:'two'}],film,short)
  const opened=await readCut(saveCut({clips:short,cues:cut,filter:'none'}),async()=>clip(),new AbortController().signal)
  expect(shownCues(opened.cues,5).map(c=>c.text)).toEqual(['one'])
  expect(shownCues(followCues(opened.cues,opened.clips,[{...opened.clips[0],end:10}]),10).map(c=>c.text)).toEqual(['one','two'])
  const wrong=saveCut({clips:short,cues:[{from:0,to:1,text:'x'}],filter:'none'})
  const text=(await wrong.text()).replace('"text":"x"','"text":"x","clip":9').slice(4)
  const head=new DataView(new ArrayBuffer(4))
  head.setUint32(0,new TextEncoder().encode(text).length-file.size,true)
  await expect(readCut(new Blob([head,text]),async()=>clip(),new AbortController().signal)).rejects.toThrow()
})
it('opens a project whose compressed sound is a little shorter in this browser',async()=>{
  const signal=new AbortController().signal
  const saved=saveCut({clips:[clip()],cues:[{from:8,to:10,text:'end'}],filter:'none'})
  const opened=await readCut(saved,async()=>clip({duration:9.9}),signal)
  expect(opened.clips[0].end).toBe(9.9)
  expect(shownCues(opened.cues,9.9)[0].to).toBe(9.9)
  await expect(readCut(saved,async()=>clip({duration:9}),signal)).rejects.toThrow()
})
