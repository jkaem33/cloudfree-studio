import {readScore,type Arrangement} from './music'

/** Everything a person enters for a composition. The recordings made from it are not part of it. */
export type Draft = {
  text:string      // the note list as typed; it can be unfinished
  notes:number[]   // the last complete list, and one length per note
  ticks:number[]
  tempo:number; shift:number; soft:boolean; song:boolean; settings:Arrangement
  lyrics:string; singer:string; vibrato:number; breath:number; steps:number
}
export const DRAFT_KEY='studio.composition.v1'
export const EIGHTH=48
const MAX_NOTES=128
const MOTIF=[60,64,67,0,69,67,64,62,60,55,60,64,62,0,60,0]

export const emptyDraft:Draft={
  text:JSON.stringify(MOTIF),notes:MOTIF,ticks:MOTIF.map(()=>EIGHTH),tempo:110,shift:0,soft:true,song:false,
  settings:{bars:8,seed:42,style:'house',instrument:0,drums:true,bass:true},
  lyrics:'ra',singer:'',vibrato:.6,breath:-30,steps:20,
}

/** New notes with the lengths of the old ones: what is the same at the start and at the end keeps its length. */
export function carryTicks(notes:number[], ticks:number[], next:number[]) {
  if(notes.length===next.length)return ticks
  let head=0, tail=0
  const shorter=Math.min(notes.length,next.length)
  while(head<shorter&&notes[head]===next[head])head++
  while(tail<shorter-head&&notes.at(-1-tail)===next.at(-1-tail))tail++
  return next.map((_,i)=>i<head?ticks[i]:i>=next.length-tail?ticks[notes.length-next.length+i]:EIGHTH)
}

/** The typed list. The lengths follow as soon as it is complete again. */
export function typeNotes(draft:Draft, text:string):Draft {
  try{
    const notes=readScore(text)
    return {...draft,text,notes,ticks:carryTicks(draft.notes,draft.ticks,notes)}
  }catch{return {...draft,text}}
}
export const withNotes=(draft:Draft,notes:number[],ticks:number[]):Draft=>({...draft,text:JSON.stringify(notes),notes,ticks})

export function insertNote(draft:Draft, after:number):Draft {
  if(draft.notes.length>=MAX_NOTES)return draft
  const copy=<T,>(list:T[])=>[...list.slice(0,after+1),list[after],...list.slice(after+1)]
  return withNotes(draft,copy(draft.notes),copy(draft.ticks))
}
export function deleteNote(draft:Draft, index:number):Draft {
  if(draft.notes.length<2)return draft
  return withNotes(draft,draft.notes.filter((_,i)=>i!==index),draft.ticks.filter((_,i)=>i!==index))
}

/** Lyrics for a spoken voice: one word per sounding note, "-" holds the word before it. Same rule as the server. */
export function wrongWord(lyrics:string, melody:number[]) {
  const words=lyrics.trim().split(/\s+/), queue=words.length>1?words.values():undefined
  let rest=true
  for(const note of melody){
    if(note){
      const word=queue?queue.next().value??'':words[0]
      if(word==='-'?rest:word.length>40||!/\p{L}/u.test(word))return word
    }
    rest=!note
  }
}

export const saveDraft=(draft:Draft)=>JSON.stringify({format:'StudioScore1',...draft})

/** Reads a saved composition. Throws when it is something else or damaged. */
export function openDraft(source:string):Draft {
  const data=JSON.parse(source) as Partial<Draft>&{format?:string}
  if(data?.format!=='StudioScore1')throw RangeError()
  const {settings:s,notes,ticks}=data
  const number=(value:unknown,min:number,max:number,whole=true)=>
    typeof value==='number'&&value>=min&&value<=max&&(!whole||Number.isInteger(value))
  if(!s||!Array.isArray(notes)||!Array.isArray(ticks)||notes.length!==ticks.length||readScore(JSON.stringify(notes)).length!==notes.length||
    !ticks.every(v=>number(v,1,384))||typeof data.text!=='string'||data.text.length>1024||
    !number(data.tempo,50,200)||!number(data.shift,-12,12)||typeof data.soft!=='boolean'||typeof data.song!=='boolean'||
    ![4,8,16,32,64].includes(s.bars)||!Number.isInteger(s.seed)||!['house','ballad','swing'].includes(s.style)||
    ![0,24,73,89].includes(s.instrument)||typeof s.drums!=='boolean'||typeof s.bass!=='boolean'||
    typeof data.lyrics!=='string'||data.lyrics.length>4096||typeof data.singer!=='string'||
    !number(data.vibrato,0,1,false)||!number(data.breath,-60,-10)||![10,20,40].includes(data.steps??0))throw RangeError()
  const fields=Object.keys(emptyDraft) as (keyof Draft)[]
  return Object.fromEntries(fields.map(key=>[key,data[key]])) as Draft
}

/** What a recording was made from: when this changes, the recording belongs to an earlier version. */
export const madeFrom=({text:_,singer,lyrics,vibrato,breath,steps,...score}:Draft, vocals:boolean)=>
  JSON.stringify(vocals?{...score,singer,lyrics,vibrato,breath,steps}:score)
