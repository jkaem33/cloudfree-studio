export type Keyframe={time:number;x:number;y:number;zoom:number;opacity:number}
export type Motion={keys:Keyframe[];transition:'fade'|'wipe';seconds:number;effect:string}
export const plain:Motion={keys:[],transition:'fade',seconds:0,effect:'none'}
export function interpolate(keys:Keyframe[],time:number):Keyframe{
  const a=keys.findLast(k=>k.time<=time)??keys[0]
  const b=keys.find(k=>k.time>=time)??keys.at(-1)
  if(!a||!b)return {time,x:0,y:0,zoom:1,opacity:1}
  const blend=(key:keyof Keyframe)=>a[key]+(b[key]-a[key])*(time-a.time)/(b.time-a.time||1)
  return {time,x:blend('x'),y:blend('y'),zoom:blend('zoom'),opacity:blend('opacity')}
}
export function geometry(w:number,h:number,sw:number,sh:number,clip:Clip,time:number){
  const motion=clip.motion??plain
  const p=interpolate(motion.keys,time)
  const ratio=Math.min(w/sw,h/sh)*p.zoom
  const fraction=motion.seconds?Math.max(0,Math.min(1,(time-clip.start)/motion.seconds)):1
  return {x:(w-sw*ratio)/2+w*p.x/100,y:(h-sh*ratio)/2+h*p.y/100,width:sw*ratio,height:sh*ratio,
    alpha:p.opacity*(motion.transition==='fade'?fraction:1),wipe:motion.transition==='wipe'?fraction:1}
}
export type Clip = { motion?:Motion; id: number; file:File; url:string; audio?:AudioBuffer; duration:number; start:number; end:number; at:number; gain:number; pan:number; fade:number; video:boolean;
  /** Pixels of a video as it is shown. */
  width?:number; height?:number;
  /** This end was made by a split: the sound goes on in the next part, so it must not fade there. */
  cutIn?:boolean; cutOut?:boolean }
export const sampleRate = 24000
export function span(clips:Clip[]) {
  return Math.max(0,...clips.map(c=>c.at+c.end-c.start))
}
/** The film ends with its last picture, or with `whole` when the last sound is over. Sound alone is heard to its end. */
export function filmLength(clips:Clip[],whole=false) {
  const pictures=clips.filter(c=>c.video)
  return span(whole || !pictures.length ? clips : pictures)
}
/**
 * How large the film gets: the shape of its first video and the size of the largest one, so that nothing gets smaller
 * by cutting. `edge` is another long side, 0: none. Never more than 4K.
 */
export function filmSize(clips:Clip[],edge=0):[number,number] {
  const videos=clips.filter(c=>c.video && c.width && c.height)
  if(!videos.length)return [1280,720]
  const width=videos[0].width!,height=videos[0].height!
  const long=Math.min(edge||3840,3840,Math.max(...videos.map(c=>Math.max(c.width!,c.height!))))
  const scale=Math.min(long/Math.max(width,height),Math.sqrt(3840*2160/(width*height)))
  const even=(side:number)=>Math.max(2,Math.floor(side*scale/2+.001)*2)
  return [even(width),even(height)]
}
const over=(c:Clip)=>c.at+c.end-c.start
/**
 * After a video clip got shorter, longer or was taken out: what comes behind it moves along, so that no black gap is left.
 * Sound that begins with those clips or later goes with them. What overlapped before still does.
 */
export function closeGap(before:Clip[],after:Clip[],id:number):Clip[] {
  const old=before.find(c=>c.id===id)
  if(!old?.video)return after
  const now=after.find(c=>c.id===id)
  const behind=(c:Clip)=>c.video && c.id!==id && c.at>old.at && over(c)>over(old)
  const followers=before.filter(behind)
  if(!followers.length)return after
  const stay=before.filter(c=>c.video && c.id!==id && !behind(c)).map(over)
  const by=Math.max(old.at,...stay,...(now?[over(now)]:[]))-Math.max(over(old),...stay)
  const first=Math.min(...followers.map(c=>c.at))
  if(!by)return after
  return after.map(c=>followers.some(f=>f.id===c.id) || !c.video && c.at>=first-.001 ? {...c,at:Math.max(0,c.at+by)} : c)
}
/** The video clip before (-1) or behind (1) this one. */
export function neighbour(clips:Clip[],clip:Clip,by:-1|1) {
  const row=clips.filter(c=>c.video).sort((a,b)=>a.at-b.at)
  return clip.video ? row[row.indexOf(clip)+by] : undefined
}
/** Two neighbouring videos change places. The film stays as long as it was; a transition stays where it is. */
export function swapClips(clips:Clip[],clip:Clip,by:-1|1):Clip[] {
  const other=neighbour(clips,clip,by)
  if(!other)return clips
  const [a,b]=by<0?[other,clip]:[clip,other]
  const gap=b.at-over(a)
  const fades=(to:Clip,from:Clip)=>{
    const {seconds,transition}=from.motion??plain
    return to.motion || seconds ? {motion:{...(to.motion??plain),seconds,transition}} : {}
  }
  const first={...b,at:a.at,...fades(b,a)}
  const second={...a,at:Math.max(a.at,over(first)+gap),...fades(a,b)}
  return clips.map(c=>c===a?first:c===b?second:c)
}
export function splitClip(c:Clip, time:number, id:number) {
  const pos=c.start+time-c.at
  if (pos<=c.start || pos>=c.end) return
  // One clip before, two parts after: together they must look and sound as before
  return [{...c,end:pos,cutOut:true},{...c,start:pos,at:time,id,cutIn:true,motion:c.motion&&{...c.motion,seconds:0}}]
}
/** So long a song that is longer than the film gets quiet at its end, in seconds. The server does the same (cut_film.py). */
const OUT=1.5
export function stereo(clips:Clip[],seconds=span(clips)) {
  if (!(seconds>0 && seconds<=600)) throw RangeError()
  const track=new Float32Array(Math.ceil(seconds*sampleRate))
  const right=new Float32Array(track.length)
  for (const c of clips) {
    if (!c.audio || !c.gain) continue
    const channels=Array.from({length:c.audio.numberOfChannels},(_,i)=>c.audio!.getChannelData(i))
    const pan=c.pan??0
    const l=channels[0],r=channels[1]??l
    const offset=Math.round(c.at*sampleRate), length=Math.round((c.end-c.start)*sampleRate)
    const begin=Math.round(c.start*sampleRate), fade=c.fade*sampleRate
    const left=track.length-offset, tail=!c.video && length>left+sampleRate/100 ? Math.min(left,OUT*sampleRate) : 0
    for (let j=0;j<length && j<left;j++) {
      const gain=c.gain*(fade ? Math.min(1,c.cutIn?1:j/fade,c.cutOut?1:(length-j-1)/fade):1)*(tail ? Math.min(1,(left-j)/tail)**1.5 : 1)
      track[j+offset]+=(l[begin+j]||0)*gain*Math.min(1,1-pan)
      right[j+offset]+=(r[begin+j]||0)*gain*Math.min(1,1+pan)
    }
  }
  let peak=1
  for (const ch of [track,right]) for (const v of ch) peak=Math.max(peak,Math.abs(v))
  if (peak>1) for (const ch of [track,right]) for (let i=0;i<ch.length;i++) ch[i]/=peak
  return [track,right] as const
}
export function mix(clips:Clip[],seconds?:number) {
  const [left,right]=stereo(clips,seconds)
  for(let i=0;i<left.length;i++)left[i]=(left[i]+right[i])/2
  return left
}
export function timestamp(seconds:number) {
  return new Date(Math.round(seconds*1000)).toISOString().slice(11,23)
}
/** `clip` is the clip whose speech this is; the caption moves with it. `off`: that part is cut away. */
export type Cue = {from:number; to:number; text:string; clip?:number; off?:boolean}
const covers=(c:Clip,time:number)=>time>=c.at && time<=c.at+c.end-c.start
const middle=(cue:Cue)=>(cue.from+cue.to)/2
/** The clip that is most likely heard at a caption: audible, a video before music, the shorter one. */
function speaker(clips:Clip[],cue:Cue) {
  return clips.filter(c=>c.audio && c.gain>0 && covers(c,middle(cue)))
    .sort((a,b)=>Number(b.video)-Number(a.video)||(a.end-a.start)-(b.end-b.start))[0]?.id
}
/** Captions after an edit: they move with their clip, and those of a deleted clip go with it. */
export function followCues(cues:Cue[],before:Clip[],after:Clip[]):Cue[] {
  return cues.flatMap(cue=>{
    const id=cue.clip??speaker(before,cue)
    const old=before.find(c=>c.id===id)
    if(!old)return cue
    const shift=(c:Clip)=>(c.at-c.start)-(old.at-old.start)
    const heard=(c:Clip)=>covers(c,middle(cue)+shift(c))
    let now=after.find(c=>c.id===id)
    // After a split the second part has a new id
    if(!now||!heard(now))now=after.find(c=>c.file===old.file && !before.some(b=>b.id===c.id) && heard(c))??now
    if(!now)return []
    const by=shift(now), off=!heard(now)
    return !by && now.id===cue.clip && off===!!cue.off ? cue : {...cue,from:cue.from+by,to:cue.to+by,clip:now.id,off}
  })
}
/** What is shown and exported: in order, within the film and without captions of cut parts. `row` is the place in the list. */
export function shownCues(cues:Cue[],duration:number) {
  return cues.map((c,row)=>({...c,row,from:Math.max(0,c.from),to:Math.min(duration,c.to)}))
    .filter(c=>!c.off && c.to-c.from>.05).sort((a,b)=>a.from-b.from)
}
export function subtitles(cues:Cue[]) {
  return 'WEBVTT\n\n'+cues.map(c=>timestamp(c.from)+' --> '+timestamp(c.to)+'\n'+
    c.text.replace(/\s+/g,' ').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')+'\n').join('\n')
}
export function subRip(cues:Cue[]) {
  const time=(s:number)=>timestamp(s).replace('.',',')
  return cues.map((c,i)=>`${i+1}\n${time(c.from)} --> ${time(c.to)}\n${c.text.trim().replace(/\s*\n\s*/g,'\n')}\n`).join('\n')
}
// The tags of WebVTT and SubRip and the times inside a cue. Any other "<" belongs to the text.
const MARKUP=/<(?:\/?(?:[bicuv]|lang|ruby|rt|font)(?:[\s.][^<>\n]*)?|\d[\d:.]*)>/gi
/** WebVTT and SubRip files. Everything that is not a time line with text below it is skipped. */
export function readSubtitles(file:string):Cue[] {
  const seconds=(text:string)=>text.replace(',','.').split(':').reduce((sum,part)=>sum*60+Number(part),0)
  return file.replace(/\r\n?/g,'\n').split(/\n{2,}/).flatMap(block=>{
    const lines=block.split('\n')
    const at=lines.findIndex(line=>line.includes('-->'))
    // The times stand at the beginning of their line. Without a limit a line of endless digits takes hours
    const times=lines[at]?.slice(0,200).match(/((?:\d{1,9}:)?\d{1,9}:\d{1,9}[.,]\d{1,9})\s*-->\s*((?:\d{1,9}:)?\d{1,9}:\d{1,9}[.,]\d{1,9})/)
    const text=lines.slice(at+1).join('\n').replace(MARKUP,'').replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&amp;/g,'&').trim()
    return times && text && seconds(times[2])>seconds(times[1]) ? [{from:seconds(times[1]),to:seconds(times[2]),text:text.slice(0,4000)}] : []
  })
}
/**
 * Pieces of speech for the recognition, in samples. It cuts where it is quietest, not in the
 * middle of a word, and leaves out silence. A short rest joins the piece before it: alone it would
 * be too short to be understood.
 */
export function speechParts(samples:Float32Array,rate:number,longest=6) {
  const step=Math.round(rate/20)
  const loud=Array.from({length:Math.ceil(samples.length/step)},(_,i)=>{
    let peak=0
    for(const v of samples.subarray(i*step,(i+1)*step))peak=Math.max(peak,Math.abs(v))
    return peak
  })
  const parts:{from:number;to:number}[]=[]
  const max=longest*20
  for(let i=0;i<loud.length;){
    let end=Math.min(loud.length,i+max)
    if(loud.length-end<20)end=loud.length
    else for(let j=end-1;j>i+max*.6;j--)if(loud[j]<loud[end])end=j
    let from=i, to=end
    while(from<to && loud[from]<=.01)from++
    while(to>from && loud[to-1]<=.01)to--
    // A little air on both sides, so that soft beginnings and ends are not lost
    if(to>from)parts.push({from:Math.max(i,from-4)*step,to:Math.min(samples.length,Math.min(end,to+4)*step)})
    i=end
  }
  return parts
}
/** Lines of at most `width`, as measured. A single long word stays whole. */
export function wrapText(text:string,width:number,measure:(line:string)=>number) {
  return text.split('\n').flatMap(paragraph=>{
    const lines:string[]=[]
    for(const word of paragraph.split(/\s+/).filter(Boolean)){
      const longer=lines.length?lines.at(-1)+' '+word:word
      if(lines.length && measure(longer)<=width)lines[lines.length-1]=longer
      else lines.push(word)
    }
    return lines
  })
}
