/**
 * A Word file or an exported page as HTML for a sealed frame. Three locks, each enough alone: the frame has no
 * `allow-scripts`, its CSP forbids every request, and here everything that runs, loads or leads somewhere is taken out.
 */

const CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; form-action 'none'; base-uri 'none'"

/** Elements that run, load or send something, or open a page in the page. */
const FORBIDDEN = 'script,noscript,template,iframe,frame,frameset,object,embed,applet,portal,fencedframe,link,meta,base,form,input,button,select,textarea,audio,video,source,track,animate,animatetransform,animatemotion,set,use,feimage'
/** Attributes with an address in them. */
const ADDRESSES = new Set(['href', 'xlink:href', 'src', 'srcset', 'srcdoc', 'data', 'action', 'formaction', 'poster', 'background', 'ping', 'cite', 'longdesc', 'target', 'download'])
/** What a browser can draw. Word also holds EMF, WMF and TIFF pictures. */
const PICTURE = /^data:image\/(png|jpe?g|gif|webp|bmp|avif|svg\+xml);base64,/i

/** Styles may point only at data that is already in them, and never end their own element. */
export function cleanCss(css: string): string {
  return css
    .replace(/</g, '\\3c ')
    .replace(/@import[^;]*;?/gi, '')
    // ends at the next bracket, so that thousands of open ones cost no more than their length
    .replace(/url\((?!\s*["']?data:)[^()]*\)?/gi, 'none')
}

/** Makes `root` inert. Returns how many pictures cannot be shown. */
export function cleanElement(root: Element): number {
  let lost = 0
  for (const el of [root, ...root.querySelectorAll('*')]) {
    if (el !== root && el.matches(FORBIDDEN)) {
      el.remove()
      continue
    }
    const picture = /^(img|image)$/i.test(el.localName)
    for (const { name, value } of [...el.attributes]) {
      const key = name.toLowerCase()
      const shown = picture && /^(src|href|xlink:href)$/.test(key) && PICTURE.test(value)
      if (key.startsWith('on') || (ADDRESSES.has(key) && !shown)) el.removeAttribute(name)
      else if (key === 'style') el.setAttribute(name, cleanCss(value))
    }
    if (picture && !['src', 'href', 'xlink:href'].some((a) => el.hasAttribute(a))) lost++
    if (el.localName === 'style') el.textContent = cleanCss(el.textContent ?? '')
  }
  return lost
}

/** The page is paper: white in the dark theme too. */
const PAPER = ':root{color-scheme:only light}html,body{margin:0;overflow:hidden;background:none}img:not([src]){outline:1px dashed #7c7c7c}'

export function frameDocument(body: string, css = ''): string {
  return `<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${CSP}"><style>${PAPER}${css}</style></head><body>${body}</body></html>`
}

/** Studio's own HTML export, cleaned and always in its light colors. */
export function framePage(html: string): string {
  const page = new DOMParser().parseFromString(html, 'text/html')
  cleanElement(page.documentElement)
  const styles = [...page.querySelectorAll('style')].map((s) => {
    s.remove()
    return (s.textContent ?? '').replace(/@media\s*\(prefers-color-scheme:\s*dark\)/gi, '@media not all')
  })
  // after the export's own rules: they name both color schemes
  return frameDocument(page.body.innerHTML, `${styles.join('\n')}:root{color-scheme:only light}body{background:var(--bg)}`)
}
