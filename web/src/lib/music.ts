import { encodeWav } from './dictation'

// Each step defaults to an eighth note. Zero is a rest. Keep preview and MIDI timing identical.
export function readScore(input: string): number[] {
  const clean = input.trim().replace(/^\x60{3}(?:json)?\s*/i, '').replace(/\x60{3}$/, '')
  const notes: unknown = JSON.parse(clean)
  if (!Array.isArray(notes) || !notes.length || notes.length > 128 ||
    !notes.every(n => Number.isInteger(n) && (n === 0 || (n >= 24 && n <= 96)))) throw Error()
  return notes
}

export function compose(input: string, bpm: number, transpose: number, soft: boolean, durations?:number[]) {
  const notes = readScore(input)
  if (!Number.isInteger(bpm) || bpm < 50 || bpm > 200 ||
      !Number.isInteger(transpose) || Math.abs(transpose) > 12) throw Error()
  const rate = 24000, beat = 30 * rate / bpm
  const ticks=durations ?? notes.map(()=>48)
  const total=ticks.reduce((n,t)=>n+t,0)
  if(ticks.length!==notes.length || total>24576 || !ticks.every(t=>Number.isInteger(t)&&t>=12&&t<=384))throw RangeError()
  const samples = new Float32Array(Math.round(beat * total/48))
  let elapsed=0
  const tempo = Math.round(60000000 / bpm)
  const track = [0,255,81,3,tempo>>16,(tempo>>8)&255,tempo&255,0,192,soft ? 4 : 11]
  let delta = 0
  function time(ticks: number) {
    if (ticks >= 16384) track.push(128 | (ticks >> 14))
    if (ticks >= 128) track.push(128 | ((ticks >> 7)&127))
    track.push(ticks & 127)
  }
  notes.forEach((value,i) => {
    const start=Math.round(elapsed*beat/48)
    elapsed+=ticks[i]
    const end=Math.round(elapsed*beat/48)
    if (!value) { delta += ticks[i]; return }
    const note = value + transpose
    time(delta)
    track.push(144,note,90)
    time(ticks[i])
    track.push(128,note,0)
    delta = 0
    const phase = 2 * Math.PI * 440 * 2 ** ((note-69)/12) / rate
    for (let j=start; j<end; j++) {
      const t = (j-start)/rate, angle = (j-start)*phase
      const gain = Math.min(1,t*150,(end-1-j)/400) * Math.exp(-t*(soft ? 3 : 10))
      samples[j] = gain * (0.62*Math.sin(angle) + (soft ? 0.1 : 0.3)*Math.sin(2*angle))
    }
  })
  time(delta)
  track.push(255,47,0)
  const midi = new Uint8Array([77,84,104,100,0,0,0,6,0,0,0,1,0,96,77,84,114,107,
    0,0,track.length>>8,track.length&255,...track])
  return { wav: encodeWav(samples,rate), midi: new Blob([midi],{type:'audio/midi'}) }
}

export type Arrangement = {bars:number; seed:number; style:'house'|'ballad'|'swing'; instrument:0|24|73|89; drums:boolean; bass:boolean}

// Learn a second-order transition model from the motif. Reprise the opening every eight bars.
export function variation(motif:number[], bars:number, seed:number) {
  if(![4,8,16,32,64].includes(bars) || !motif.some(Boolean) || !Number.isInteger(seed)) throw RangeError()
  const transitions=new Map<string,number[]>()
  motif.forEach((value,i)=>{
    const one=motif[(i+motif.length-1)%motif.length], two=motif[(i+2*motif.length-2)%motif.length]
    for(const k of [String(one),two+','+one]){
      if(!transitions.has(k))transitions.set(k,[])
      transitions.get(k)!.push(value)
    }
  })
  const roll=()=>{seed=(Math.imul(seed,1664525)+1013904223)>>>0;return seed/2**32}
  const out:number[]=[]
  for(let i=0;i<bars*8;i++){
    const a=out[i-2],b=out[i-1]
    const choices=(roll()>.3 && transitions.get(a+','+b)) || transitions.get(String(b)) || motif
    out.push(i%64<8?motif[(i%64)%motif.length]:choices[Math.floor(roll()*choices.length)])
  }
  out[out.length-2]=motif.find(Boolean)!
  out[out.length-1]=0
  return out
}

export function arrange(input:string,bpm:number,transpose:number,o:Arrangement) {
  if(!Number.isInteger(bpm) || bpm<50 || bpm>200 || !Number.isInteger(transpose) || Math.abs(transpose)>12)throw RangeError()
  const notes=variation(readScore(input),o.bars,o.seed)
  const rate=24000, ticks=96, tempo=Math.round(60000000/bpm)
  const frame=(tick:number)=>Math.round(tick*rate*60/bpm/ticks)
  const pcm=new Float32Array(frame(notes.length*48))
  const events:{at:number;bytes:number[]}[]=[
    {at:0,bytes:[255,81,3,tempo>>16,(tempo>>8)&255,tempo&255]},
    {at:0,bytes:[192,o.instrument]},{at:0,bytes:[193,33]}]
  let random=o.seed
  function play(ch:number,n:number,tick:number,length:number,volume:number){
    events.push({at:tick,bytes:[144+ch,n,Math.round(volume*120)]},{at:tick+length,bytes:[128+ch,n,0]})
    const start=frame(tick), end=frame(tick+length)
    const hz=440*2**((n-69)/12)
    for(let i=start;i<end && i<pcm.length;i++){
      const time=(i-start)/rate, angle=2*Math.PI*hz*time
      const gain=volume*Math.min(1,time*180,(end-i-1)/350)
      let sample:number
      if(ch===9){
        random=(Math.imul(random,1664525)+1013904223)>>>0
        sample=n===36 ? Math.sin(2*Math.PI*(50*time+2*(1-Math.exp(-60*time))))*Math.exp(-14*time) :
          (random/2**31-1)*Math.exp(-time*(n===42?70:24))
      }else if(ch===1)sample=Math.sin(angle)*.8+Math.sin(2*angle)*.2
      else if(o.instrument===73)sample=Math.sin(angle+.08*Math.sin(32*time))*.8
      else if(o.instrument===89)sample=(Math.sin(angle)+Math.sin(angle*1.005))*.45*Math.min(1,time*10)
      else sample=(Math.sin(angle)*.68+Math.sin(angle*2)*.22+Math.sin(angle*3)*.1)*Math.exp(-(o.instrument===24?7:3)*time)
      pcm[i]+=sample*gain
    }
  }
  let root=notes.find(Boolean)!
  notes.forEach((pitch,i)=>{
    const step=i%8,tick=i*48, swing=o.style==='swing' && i%2?14:0
    if(pitch)play(0,pitch+transpose,tick+swing,46-swing,.72)
    if(i%4===0){
      if(pitch)root=pitch
      if(o.bass)play(1,36+(root+transpose)%12,tick,o.style==='house'?80:180,.47)
    }
    if(!o.drums)return
    if(step===0 || (o.style==='house'?step%2===0:step===4))play(9,36,tick,40,.75)
    if(step===2 || step===6)play(9,38,tick,42,.35)
    if(step%2 && o.style!=='ballad')play(9,42,tick+swing,23,.18)
  })
  const track:number[]=[]
  let last=0
  function advance(tick:number){
    let delta=tick-last
    const bytes=[delta&127]
    while((delta>>=7)>0)bytes.unshift(128|(delta&127))
    track.push(...bytes)
    last=tick
  }
  for(const event of events.sort((a,b)=>a.at-b.at)){advance(event.at);track.push(...event.bytes)}
  advance(notes.length*48)
  track.push(255,47,0)
  const midi=new Uint8Array([77,84,104,100,0,0,0,6,0,0,0,1,0,ticks,77,84,114,107,0,0,track.length>>8,track.length&255,...track])
  let peak=1
  for(const x of pcm)peak=Math.max(peak,Math.abs(x))
  for(let i=0;i<pcm.length;i++)pcm[i]/=peak
  return {wav:encodeWav(pcm,rate),midi:new Blob([midi],{type:'audio/midi'})}
}
