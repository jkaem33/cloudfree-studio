import {expect,it} from 'vitest'
import {bestEdge,canvasSize,edges,exactSize,largerEdge,stillSize} from './guidedSize'

const HD={width:1920,height:1080}
it('preselects a working size that does not make the source smaller',()=>{
  const edge=bestEdge(edges('upscale',2),HD)
  expect(edge).toBe(2048)
  expect(exactSize(HD,edge,2)).toEqual({width:3840,height:2160})
  // 4x reads at most 1024 px: this is as good as it gets, and the interface says so
  expect(bestEdge(edges('upscale',4),HD)).toBe(1024)
  expect(exactSize(HD,1024,4)).toEqual({width:4096,height:2304})
  expect(bestEdge(edges('upscale',2),{width:480,height:640})).toBe(768)
})
it('really makes a picture larger, and a film only one step',()=>{
  const sizes=[512,720,1080,1440,2160]
  expect(largerEdge(sizes,{width:640,height:480})).toBe(1080)
  expect(largerEdge(sizes,{width:640,height:480},true)).toBe(720)
  // nothing is larger: the largest there is
  expect(largerEdge(sizes,{width:3000,height:2000})).toBe(2160)
})
it('never enlarges a small input before the model',()=>
  expect(exactSize({width:320,height:240},512,2)).toEqual({width:640,height:480}))
it('knows the size of a painted result without its padding',()=>{
  // Values from film.resolution() and film.content()
  expect(canvasSize(HD,512)).toEqual({width:512,height:288})
  expect(canvasSize({width:1216,height:896},768)).toEqual({width:768,height:566})
  expect(canvasSize({width:3000,height:2000},1024)).toEqual({width:1024,height:682})
  expect(canvasSize({width:1000,height:1000},1024)).toEqual({width:1024,height:1024})
})
it('knows the size of an enlarged picture',()=>{
  // Values from image_tools.read_photo(), which rounds like Pillow's thumbnail()
  expect(stillSize({width:1216,height:896},1024,4)).toEqual({width:4096,height:3020})
  expect(stillSize({width:500,height:333},512,4)).toEqual({width:2000,height:1332})
  expect(stillSize({width:896,height:1216},1024,4)).toEqual({width:3020,height:4096})
  expect(stillSize({width:3000,height:2000},2048,2)).toEqual({width:4096,height:2730})
})
