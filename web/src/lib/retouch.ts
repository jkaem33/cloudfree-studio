import {request} from '../api/client'
import {t} from '../i18n'
import {maskAlpha,neutral} from './layerProject'

export function png(canvas:HTMLCanvasElement){
  return new Promise<Blob>((ok,fail)=>canvas.toBlob(value=>value?ok(value):fail(Error('PNG'))))
}
export function buffer(image:ImageBitmap,colorSpace:PredefinedColorSpace='srgb'){
  const c=document.createElement('canvas')
  c.width=image.width;c.height=image.height
  const ctx=c.getContext('2d',{colorSpace})!
  ctx.drawImage(image,0,0)
  return ctx
}
// The server scales to this size anyway, and a request may have 20 MB
const VISION_EDGE=4096, VISION_BYTES=18*1024**2
/** The picture as the object recognition needs it: small enough, and without transparency. */
async function visible(image:ImageBitmap){
  const scale=Math.min(1,VISION_EDGE/Math.max(image.width,image.height))
  const c=document.createElement('canvas')
  c.width=Math.max(1,Math.round(image.width*scale));c.height=Math.max(1,Math.round(image.height*scale))
  const ctx=c.getContext('2d')!
  ctx.fillStyle='#808080';ctx.fillRect(0,0,c.width,c.height)
  ctx.imageSmoothingQuality='high'
  ctx.drawImage(image,0,0,c.width,c.height)
  for(const quality of [.92,.75,.5]){
    const blob=await new Promise<Blob|null>(ok=>c.toBlob(ok,'image/jpeg',quality))
    if(blob && blob.size<=VISION_BYTES)return blob
  }
  throw Error(t('creative.layers.failed'))
}
export async function subject(image:ImageBitmap,object:number,signal:AbortSignal){
  const res=await request('/api/workspace/vision/'+(object?'subject'+object:'foreground'),{
    method:'POST',signal,body:await visible(image),headers:{'Content-Type':'image/jpeg'}
  })
  return createImageBitmap(await res.blob())
}
/**
 * The mask a little larger and softer than the object, as the gallery does it: recognition stops
 * right at the edge, and a thin line of the old object would stay around the new content.
 */
export function widen(mask:ImageBitmap,width:number,height:number){
  const c=document.createElement('canvas')
  c.width=width;c.height=height
  const ctx=c.getContext('2d')!
  const reach=Math.max(2,Math.round(Math.max(width,height)/260))
  // Each ring adds its part, so the edge fades out over the last third (Canvas blur does not exist in WebKit)
  for(const [distance,strength] of [[reach*1.5,.35],[reach*1.25,.5],[reach,1],[reach/2,1]] as const){
    ctx.globalAlpha=strength
    for(let i=0;i<24;i++)ctx.drawImage(mask,Math.cos(i*Math.PI/12)*distance,Math.sin(i*Math.PI/12)*distance,width,height)
  }
  ctx.globalAlpha=1
  ctx.drawImage(mask,0,0,width,height)
  return c
}
/** The long edge the model works with; the result is enlarged to the layer. */
export const workingEdge=(restore:boolean)=>restore?2048:1024
export async function redraw(image:ImageBitmap,model:string,prompt:string,seed:number,signal:AbortSignal,
  restore:boolean,mask:typeof neutral|undefined,object:CanvasImageSource|undefined,colorSpace:PredefinedColorSpace){
  const ctx=buffer(image,colorSpace)
  const {width:w,height:h}=image
  const header=new TextEncoder().encode(JSON.stringify({model,prompt,kind:'image',pixels:workingEdge(restore),strength:model.endsWith('-mlx')?1:undefined,seed,consent:true}))
  const length=new DataView(new ArrayBuffer(4))
  length.setUint32(0,header.length,true)
  const response=await request('/api/workspace/transform',{method:'POST',signal,
    body:new Blob([length,header,await png(ctx.canvas)]),headers:{'Content-Type':'application/octet-stream'}})
  const result=await createImageBitmap(await response.blob())
  try{
    const generated=buffer(image,colorSpace)
    generated.imageSmoothingQuality='high'
    generated.drawImage(result,0,0,w,h) // the server returns the whole picture without padding
    if(object){
      generated.globalCompositeOperation='destination-in'
      generated.drawImage(object,0,0,w,h)
    }else if(mask && mask.shape!=='none'){
      const pixels=generated.getImageData(0,0,w,h,{colorSpace})
      for(let y=0;y<h;y++)for(let x=0;x<w;x++){
        pixels.data[4*(y*w+x)+3]*=maskAlpha(mask,(x+.5)*100/w,(y+.5)*100/h)
      }
      generated.putImageData(pixels,0,0)
    }
    ctx.globalCompositeOperation='source-atop'
    ctx.drawImage(generated.canvas,0,0)
    return await createImageBitmap(ctx.canvas)
  }finally{result.close()}
}
