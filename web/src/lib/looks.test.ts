import {expect,it} from 'vitest'
import {applyLook,matrices,recolor} from './looks'
import {looks} from './cutProject'

const color=(filter:string,...rgb:number[])=>recolor(matrices(filter),rgb.map(v=>v/255)).map(v=>Math.round(v*255))

it('gives the colours of the CSS filter functions',()=>{
  // Compared with ctx.filter in Chromium: at most 1 of 255 apart
  expect(color('grayscale(1)',200,100,50)).toEqual([118,118,118])
  expect(color('sepia(1)',100,100,100)).toEqual([135,120,94])
  expect(color('brightness(1.5)',100,50,200)).toEqual([150,75,255])
  expect(color('contrast(0)',10,200,90)).toEqual([128,128,128])
  expect(color('saturate(1)',12,34,56)).toEqual([12,34,56])
  expect(color('hue-rotate(0deg)',12,34,56)).toEqual([12,34,56])
})
it('limits every step to the visible range before the next one',()=>{
  // Without the limit the second step would bring back what the first one lost
  expect(color('brightness(2) brightness(.5)',200,100,0)).toEqual([128,100,0])
})
it('knows every look of the timeline and leaves transparency alone',()=>{
  for(const look of looks)expect(matrices(look).length>0).toBe(look!=='none')
  const data=Uint8ClampedArray.of(200,100,50,77)
  applyLook(data,matrices('grayscale(1)'))
  expect([...data]).toEqual([118,118,118,77])
})
