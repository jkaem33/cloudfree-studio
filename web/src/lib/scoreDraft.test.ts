import {expect,it} from 'vitest'
import {variation} from './music'
import {carryTicks,deleteNote,emptyDraft,insertNote,openDraft,saveDraft,typeNotes,withNotes,wrongWord} from './scoreDraft'

const draft=withNotes(emptyDraft,[69,0,72],[96,24,48])
it('keeps the lengths of notes that did not change',()=>{
  expect(typeNotes(draft,'[69,0,72,60]').ticks).toEqual([96,24,48,48])
  expect(typeNotes(draft,'[60,69,0,72]').ticks).toEqual([48,96,24,48])
  expect(typeNotes(draft,'[69,0,74]').ticks).toEqual([96,24,48])
  expect(typeNotes(draft,'[69,72]').ticks).toEqual([96,48])
  expect(carryTicks([60,60],[12,24],[60]).length).toBe(1)
})
it('waits for a complete list while it is typed',()=>{
  const typing=typeNotes(draft,'[69,0,72,')
  expect([typing.text,typing.ticks]).toEqual(['[69,0,72,',[96,24,48]])
  expect(typeNotes(typing,'[69,0,72,60]').ticks).toEqual([96,24,48,48])
})
it('inserts and deletes a note together with its length',()=>{
  expect(insertNote(draft,0)).toMatchObject({text:'[69,69,0,72]',ticks:[96,96,24,48]})
  expect(deleteNote(draft,1)).toMatchObject({text:'[69,72]',ticks:[96,48]})
  expect(deleteNote(withNotes(draft,[60],[48]),0).notes).toEqual([60])
})
it('opens what it saved and refuses other files',()=>{
  expect(openDraft(saveDraft(draft))).toEqual(draft)
  for(const bad of ['[]','{}','x',saveDraft({...draft,ticks:[1]}),saveDraft({...draft,tempo:900})])expect(()=>openDraft(bad)).toThrow()
})
it('finds the word a spoken voice cannot sing',()=>{
  expect(wrongWord('la - lu',[60,62,0,64])).toBeUndefined()
  expect(wrongWord('la 7',[60,62])).toBe('7')
  expect(wrongWord('la - lu',[60,0,62,64])).toBe('-')
  expect(wrongWord('ra',[60,0,62])).toBeUndefined()
})
it('starts every reprise at the beginning of the motif',()=>{
  const motif=[60,62,64,65,67,69,71,72,74,76,77,79]
  const out=variation(motif,16,1)
  expect(out.slice(64,72)).toEqual(motif.slice(0,8))
  // unchanged where the motif already fitted
  expect(variation(motif.slice(0,8),16,1).slice(64,72)).toEqual(motif.slice(0,8))
})
