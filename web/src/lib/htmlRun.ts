/**
 * An HTML page the model wrote, made ready to run with its scripts in a sealed frame (`HtmlRun.tsx`).
 *
 * The seal is the frame, not this file: `sandbox` without an origin of its own, and the policy that the server sends
 * with the empty page (`server/src/studio_server/html_run.py`). A page in `srcdoc` would take over the policy of
 * Studio, which allows no script inside a page. What happens here makes pages work without a network and storage,
 * tells Studio what goes wrong inside, and closes the ways a policy does not cover (hints to connect, WebRTC).
 * A new Chromium closes those itself (`Connection-Allowlist` of the server), for the others it is what `start` does:
 * it takes WebRTC away. Every document inside the page would have it again, so there is none: no element for one, no
 * HTML with one, and whatever gets in all the same is gone before anything in it runs.
 */
import { guardLoops } from './loopGuard'

/** `allow-forms`: without it a page does not even hear that the button of a form was pressed. Nothing is ever sent (form-action 'none'). */
export const RUN_SANDBOX = 'allow-scripts allow-forms'
export const RUN_PAGE = '/api/preview/page'
const POLICY = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data: blob:; media-src data: blob:; form-action 'none'; base-uri 'none'; require-trusted-types-for 'script'; trusted-types default"
/** Elements that load, refer or open a frame by themselves. They become unknown ones, as in the still preview. */
const SEALED = /<(\/?)(?=(?:[\w.-]+:)?(?:link|meta|base|i?frame|frameset|object|embed|portal|fencedframe)(?![a-z0-9-]))/gi

/** Messages of a page in one second. More than the start script lets through can only come from a page that wants to block Studio. */
export const MAX_MESSAGES = 200
/**
 * What a running page tells Studio. `gone`: it leaves its frame, because it loads itself again or something else. By the
 * time that arrives the window that sent it may be no more, so `from` holds the name of the frame.
 */
export interface RunMessage { preview: 'ready' | 'error' | 'alert' | 'link' | 'loop' | 'gone'; text?: string; from?: string }
export function readMessage(data: unknown): RunMessage | null {
  const message = data as RunMessage | null
  if (typeof message !== 'object' || !message || !['ready', 'error', 'alert', 'link', 'loop', 'gone'].includes(message.preview)) return null
  return { preview: message.preview, text: typeof message.text === 'string' ? message.text.slice(0, 500) : '',
    from: typeof message.from === 'string' ? message.from : '' }
}

/** All that WebKit says about an error in a sealed page: no text and no line. */
export const HIDDEN_ERROR = 'Script error.'

const start = String.raw`(function(){
var told=0,toldAt=0,from=window.name
window.name=''
var tell=function(kind,text){var now=Date.now();if(now-toldAt>1000){toldAt=now;told=0}if(++told>50&&kind!=='loop'&&kind!=='gone')return
parent.postMessage({preview:kind,text:String(text===undefined?'':text).slice(0,500),from:from},'*')}
var fix=function(name,value,on){try{Object.defineProperty(on||window,name,{value:value,writable:false,configurable:false})}catch(e){}}
var store=function(){var s=Object.create({getItem:function(k){return Object.prototype.hasOwnProperty.call(this,k)?String(this[k]):null},
setItem:function(k,v){this[k]=String(v)},removeItem:function(k){delete this[k]},clear:function(){for(var k of Object.keys(this))delete this[k]},
key:function(n){return Object.keys(this)[n]||null}});Object.defineProperty(s,'length',{get:function(){return Object.keys(this).length},enumerable:false});return s}
fix('localStorage',store());fix('sessionStorage',store())
;['RTCPeerConnection','webkitRTCPeerConnection','RTCDataChannel','WebTransport'].forEach(function(name){fix(name,undefined)})
// no document inside: the page may change every function it can reach, so what is needed later is kept here
var call=Reflect.apply,replace=''.replace,cut=''.slice,exec=Object.freeze(RegExp.prototype).exec,Eye=MutationObserver,see=Eye.prototype.observe
var drop=Element.prototype.remove,inDocument=Document.prototype.querySelectorAll,inRoot=DocumentFragment.prototype.querySelectorAll
// rules for loading pages ahead would send requests that no policy covers
var parse=JSON.parse,ahead=function(code){try{var rules=call(exec,/^\s*\{/,[code])&&parse(code)
return !!rules&&('prefetch' in rules||'prerender' in rules)}catch(e){return false}}
var clean=function(html){return call(replace,''+html,[${SEALED},'<$1x-'])}
var watch=function(root){var find=root===document?inDocument:inRoot
call(see,new Eye(function(){for(var i=0,all=call(find,root,['iframe,frame,object,embed,portal,fencedframe,script[type*="speculationrules" i]']);all[i];i++)call(drop,all[i],[])}),
[root,{__proto__:null,childList:true,subtree:true}]);return root}
watch(document)
// "javascript:" may run, but its value must not become a new document
try{trustedTypes.createPolicy('default',{createHTML:clean,createScriptURL:function(url){return url},
createScript:function(code,type,sink){return ahead(code)?'':/location/i.test(sink)?code+'\n;void 0':code}})}catch(e){}
;['createElement','createElementNS'].forEach(function(name,at){var make=Document.prototype[name]
fix(name,function(a,b,c){var tag=call(cut,clean('<'+(at?b:a)),[1]);return call(make,this,at?[a,tag,c]:[tag,b])},Document.prototype)})
var attach=Element.prototype.attachShadow
fix('attachShadow',function(o){return watch(call(attach,this,[{__proto__:null,mode:o.mode,delegatesFocus:!!o.delegatesFocus,slotAssignment:o.slotAssignment||'named'}]))},Element.prototype)
// new ways to parse HTML (setHTMLUnsafe and its kind) could make a closed shadow root nobody can watch
;[Element,CharacterData,DocumentType,DocumentFragment,ShadowRoot,Document].forEach(function(kind){[kind,kind.prototype].forEach(function(on){
Object.getOwnPropertyNames(on).forEach(function(name){if(/HTML(?:Unsafe)?$/.test(name)&&!/^(?:inner|outer|get|insertAdjacent)/.test(name))fix(name,undefined,on)})})})
// document.write in pieces: the start of a tag waits for the rest of its name. A template could be a shadow root
var written=function(html){return call(replace,clean(html),[/<(\/?)(?=template)/gi,'<$1x-'])}
var write=Document.prototype.write,held=''
;['write','writeln'].forEach(function(name,line){fix(name,function(){var html=held;for(var i=0;i<arguments.length;i++)html+=arguments[i]
html=written(line?html+'\n':html);var open=call(exec,/<\/?[\w.:-]*$/,[html]);held=open?open[0]:''
call(write,this,[open?call(cut,html,[0,open.index]):html])},Document.prototype)})
window.alert=function(t){tell('alert',t)};window.confirm=function(t){tell('alert',t);return true}
window.prompt=function(t,d){tell('alert',t);return d===undefined?'':String(d)};window.print=function(){}
var since=0,count=0
fix('__loop',function(){if(++count%16)return true;var now=Date.now()
if(!since){since=now;setTimeout(function(){since=0},0)}else if(now-since>4000){tell('loop');throw new Error('This loop ran too long and was stopped.')}return true})
// Studio has told about the loop already. WebKit says only "Script error." about it, still in the task the loop ran in
var report=function(text){text=String(text===undefined?'':text)
if(text.indexOf('ran too long')<0&&!(text==='${HIDDEN_ERROR}'&&since&&Date.now()-since>4000))tell('error',text)}
addEventListener('error',function(e){if(e.message)report(e.message)},true)
addEventListener('unhandledrejection',function(e){report(e.reason&&e.reason.message||e.reason)})
// not beforeunload: that also comes when the person only thinks about leaving Studio
addEventListener('pagehide',function(){tell('gone')})
addEventListener('click',function(e){var a=e.target&&e.target.closest&&e.target.closest('a[href]');if(!a)return;var to=a.getAttribute('href')
if(to.charAt(0)==='#'||/^javascript:/i.test(to))return;e.preventDefault();tell('link',to)},true)
addEventListener('submit',function(e){if(e.defaultPrevented)return;e.preventDefault();var to=e.target.getAttribute('action');if(to)tell('link',to)})
})()`

/** An attribute as it stands in the text; `from` and `to`: its value, with the quotes. */
interface Attribute { name: string; value: string; from: number; to: number }

/** The attributes of the tag whose name ends at `at`, read as a browser does. null: the tag has no end. */
function readTag(code: string, at: number): { attributes: Attribute[]; end: number } | null {
  const attributes: Attribute[] = []
  const eat = (what: RegExp) => {
    what.lastIndex = at
    const [text] = what.exec(code) ?? ['']
    at += text.length
    return text
  }
  const gap = /[\t\n\f\r /]+/y, word = /[^\t\n\f\r />][^\t\n\f\r />=]*/y, is = /[\t\n\f\r ]*=[\t\n\f\r ]*/y
  const content = /"[^"]*"|'[^']*'|[^\t\n\f\r >"'][^\t\n\f\r >]*/y
  for (;;) {
    eat(gap)
    if (at >= code.length) return null
    if (code[at] === '>') return { attributes, end: at + 1 }
    const name = eat(word).toLowerCase()
    if (!eat(is)) {
      attributes.push({ name, value: '', from: at, to: at })
      continue
    }
    const from = at, text = eat(content), quoted = /^["']/.test(text)
    if (!text && /["']/.test(code[at] ?? '')) return null
    attributes.push({ name, value: quoted ? text.slice(1, -1) : text, from, to: at })
  }
}

const SIGNS: Record<string, string> = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: '\xa0' }
/** An attribute without its character references. null: it has some this does not know. */
function plainValue(value: string): string | null {
  const known = /&(?:#(?:[xX]([0-9a-fA-F]+)|(\d+));?|(amp|lt|gt|quot|apos|nbsp);)/g
  if (/(?<!&)&[a-z]+\d*;/i.test(value.replace(known, ''))) return null
  return value.replace(known, (_, hex?: string, number?: string, name?: string) => {
    if (name) return SIGNS[name]
    const point = hex ? parseInt(hex, 16) : Number(number)
    return point > 0 && point <= 0x10ffff ? String.fromCodePoint(point) : '\ufffd'
  })
}
const asValue = (text: string) => `"${text.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;')}"`

const isScript = (type: string | undefined) => !type || /^(?:module|(?:text|application)\/(?:x-)?(?:java|ecma)script)$/i.test(type.trim())
// "</script" inside a file would end the element early
const inScript = (text: string) => text.replace(/<(?=\/script|!--)/gi, '\\x3c')
/** The text in these is no markup. */
const RAW = new Set(['script', 'style', 'title', 'textarea', 'xmp', 'noembed', 'noframes'])
/** Characters that may come in from other files: a page could name the same one thousands of times. */
const MAX_ADDED = 20_000_000

export interface OtherFile { name: string; text: string }

/**
 * The page for the frame. `missing`: what it wants to load and cannot, by address. `others`: open files it may use.
 * Without `running` only the other files are put in, for the still preview, which seals the page itself.
 * The text is read once from start to end: it is worked out while Studio draws, and it may be made to take long.
 */
export function runDocument(code: string, others: OtherFile[] = [], running = true): { page: string; missing: string[] } {
  const missing = new Set<string>()
  const late: string[] = []
  const find = (address: string | undefined): OtherFile | undefined => {
    if (!address || /^(?:[a-z][a-z0-9+.-]*:|\/\/)/i.test(address)) return undefined
    const path = decode(address.replace(/[?#].*$/, '')).replace(/^\.?\//, ''), name = path.split('/').at(-1)
    return others.find(f => f.name === path) ?? others.find(f => f.name.split('/').at(-1) === name)
  }
  const note = (address: string) => { if (!/^(?:data|blob|#)/i.test(address)) missing.add(address) }
  const guard = (text: string) => running ? guardLoops(text) : text
  const made = new Map<string, string>()
  let room = MAX_ADDED
  /** The other file as it stands in the page. undefined: there is none, or no room for it. */
  const added = (as: 'script' | 'style' | 'picture', file: OtherFile | undefined, make: (text: string) => string) => {
    if (!file) return undefined
    const key = `${as} ${file.name}`, text = made.get(key) ?? make(file.text)
    made.set(key, text)
    room -= text.length
    return room < 0 ? undefined : text
  }

  const out: string[] = []
  let done = 0
  /** Everything up to `from` as it is, then `text` in the place of what stands there up to `to`. */
  const put = (from: number, text: string, to: number) => {
    out.push(code.slice(done, from).replace(SEALED, '<$1x-'), text)
    done = to
  }
  const closing = new Map<string, number>()
  /** Where the text of the element ends. Looked for once: without an end there is none for the next one either. */
  const endOf = (name: string, from: number) => {
    let at = closing.get(name) ?? -1
    if (at < from) {
      const end = new RegExp(`</${name}(?=[\\t\\n\\f\\r />])`, 'gi')
      end.lastIndex = from
      at = end.exec(code)?.index ?? Infinity
      closing.set(name, at)
    }
    return at
  }
  /** null: it stays as it is. */
  const script = (value: (name: string) => string | undefined, text: string): string | null => {
    const type = value('type'), kind = plainValue(type ?? '') ?? type
    if (/speculationrules/i.test(kind ?? '')) return ''
    if (!isScript(kind)) return null
    const src = value('src'), file = find(src)
    const own = src === undefined ? guard(text) : added('script', file, t => inScript(guard(t)))
    if (own === undefined) {
      note(src!)
      return ''
    }
    const asModule = /^\s*module\s*$/i.test(kind ?? '')
    const made = `<script${asModule ? ' type="module"' : ''}>${own}</script>`
    // a script of its own file with "defer" waits for the page; written into the page it would not
    if (!file || asModule || value('defer') === undefined) return made
    late.push(made)
    return ''
  }

  const next = /<!--(?:-?>)?|<(?:[!?]|\/(?![a-z>]))[^>]*|<\/?([a-z][^\t\n\f\r />]*)/gi
  for (let found; (found = next.exec(code));) {
    const at = found.index, name = found[1]?.toLowerCase()
    if (found[0] === '<!--') {
      const end = /--!?>/g
      end.lastIndex = next.lastIndex
      if (!end.exec(code)) break
      next.lastIndex = end.lastIndex
    }
    if (!name) continue
    const tag = readTag(code, next.lastIndex)
    // a browser drops a tag without an end, and what would come after it is part of the tag
    if (!tag) break
    next.lastIndex = tag.end
    if (found[0][1] === '/') continue
    const { attributes } = tag
    const value = (name: string) => attributes.find(a => a.name === name)?.value

    const close = RAW.has(name) ? endOf(name, tag.end) : Infinity
    if (close < Infinity) {
      const last = readTag(code, close + 2 + name.length)
      if (!last) break
      next.lastIndex = last.end
      if (name === 'script') put(at, script(value, code.slice(tag.end, close)) ?? code.slice(at, last.end), last.end)
      if (name === 'style') put(at, code.slice(at, last.end), last.end)
      continue
    }
    if (name === 'link' && /(?:^|\s)stylesheet(?:\s|$)/i.test(value('rel') ?? '')) {
      const href = value('href'), text = added('style', find(href), t => t.replace(/<(?=\/style)/gi, '\\3c '))
      if (href && text === undefined) note(href)
      put(at, text === undefined ? '' : `<style>${text}</style>`, tag.end)
      continue
    }
    const picture = name === 'img' ? attributes.find(a => a.name === 'src') : undefined
    for (const one of attributes) {
      if (one === picture && one.value) {
        const file = find(one.value)
        const data = added('picture', file && /\.svg$/i.test(file.name) ? file : undefined, t => 'data:image/svg+xml,' + encodeURIComponent(t))
        if (data === undefined) note(one.value)
        else put(one.from, `"${data}"`, one.to)
      } else if (running) {
        const text = plainValue(one.value)
        if (text === null || !one.name.startsWith('on') && !/^\s*javascript:/i.test(text)) continue
        const guarded = guardLoops(text)
        if (guarded !== text) put(one.from, asValue(guarded), one.to)
      }
    }
  }
  put(code.length, '', code.length)
  const body = out.join('') + late.join('')
  if (!running) return { page: body, missing: [...missing] }
  // a shadow root that the page brings along closed: nothing could see a frame in it
  const page = '<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="' + POLICY + '">'
    + '<meta name="referrer" content="no-referrer"><meta http-equiv="x-dns-prefetch-control" content="off">'
    + `<meta name="viewport" content="width=device-width"><script>${start}</script>` + body.replace(/shadowrootmode/gi, '$&_')
  return { page, missing: [...missing] }
}

function decode(text: string): string {
  try {
    return decodeURIComponent(text)
  } catch {
    return text
  }
}
