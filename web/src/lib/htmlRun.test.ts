// @ts-expect-error it has no types
import { JSDOM } from 'jsdom'
import { describe, expect, it } from 'vitest'
import { readMessage, RUN_SANDBOX, runDocument } from './htmlRun'
import { guardLoops } from './loopGuard'

/** Without the part Studio puts in front. */
const own = (page: string) => page.slice(page.indexOf('</script>') + 9)

describe('a page that runs with its scripts', () => {
  it('stays sealed: an own policy first, and no right that leads out', () => {
    const { page } = runDocument('<script>go()</script>')
    expect(page).toContain("default-src 'none'")
    expect(page.indexOf('Content-Security-Policy')).toBeLessThan(page.indexOf('<script>'))
    expect(page).toContain("form-action 'none'")
    expect(page).not.toMatch(/connect-src|https?:\/\/|'self'/)
    expect(RUN_SANDBOX.split(' ').sort()).toEqual(['allow-forms', 'allow-scripts'])
  })
  it('starts no frame, refers nowhere and names what it cannot load', () => {
    const { page, missing } = runDocument(`<base href=x><meta http-equiv=refresh content="0;url=https://a.example"><iframe srcdoc="x"></iframe>
      <link rel="preconnect" href="https://b.example"><link rel="stylesheet" href="https://c.example/x.css"><img src="photo.jpg"><img src="data:image/png;base64,AA">
      <script src="https://d.example/lib.js"></script>`)
    expect(own(page)).not.toMatch(/<(meta|iframe|base|link)/i)
    expect(own(page)).not.toContain('d.example')
    expect(missing).toEqual(expect.arrayContaining(['https://c.example/x.css', 'photo.jpg', 'https://d.example/lib.js']))
    expect(missing).toHaveLength(3)
  })
  it('leaves scripts as they are, also where they look like an element', () => {
    const script = '<script>if (a<base && b<meta.length) s = "<iframe>"</script>'
    expect(own(runDocument(script).page)).toBe(script)
    const data = '<script type="application/json">{"for": "while (x)"}</script><script type="text/x-template"><link></script>'
    expect(own(runDocument(data).page)).toBe(data)
  })
  it('has no document inside, where WebRTC would be back', async () => {
    // `real`: an element from another kind of document. `F`: the HTML, as a script would hide it
    const run = async (script: string, before = '') => {
      const { window } = new JSDOM(runDocument(`<p id="p">a</p>${before}<script>var F = '<if' + 'rame src' + 'doc="x">b</if' + 'rame>', put = x => document.body.append(x)
        var real = document.implementation.createDocument('http://www.w3.org/1999/xhtml', 'if' + 'rame').documentElement; ${script}</script>`).page, { runScripts: 'dangerously' })
      await new Promise(done => setTimeout(done, 20))
      return window
    }
    for (const script of ["put(document.createElement('if' + 'rame'))", "put(document.createElementNS('http://www.w3.org/1999/xhtml', 'h:IFRAME'.toLowerCase()))", 'put(real)', 'p.innerHTML = F',
      'document.write(F)', "document.write('<if'); document.write('rame src'); document.write('doc=x></iframe>')",
      "String.prototype.replace = () => F; String.prototype.slice = () => F; Element.prototype.remove = () => {}; document.write('<b>'); put(real)"]) {
      const { document } = await run(script)
      expect(document.querySelectorAll('iframe'), script).toHaveLength(0)
    }
    // what looks like a script here is a comment for the browser
    expect((await run('', '<!-- <script> --><iframe srcdoc="x"></iframe><!-- </script> -->')).document.querySelector('iframe')).toBeNull()
    const { root } = await run("var root = p.attachShadow({ mode: 'closed' }); root.append(real, 'text')")
    expect(root.innerHTML).toBe('text')
    expect((await run('', '<!-- <script> --><div id="d"><template shadowrootmode="closed"></template></div><!-- </script> -->')).document.querySelector('#d template')).not.toBeNull()
  })
  it('leaves the usual ways to write a page as they are', async () => {
    const { window } = new JSDOM(runDocument(`<p>a</p><script>document.write('<table id="t">'); for (const n of [1, 2]) document.write('<tr><td>' + n + '</td></tr>'); document.write('</table>')
      document.write('1 <', ' 2 <b'); document.write('>c</b> guys'); var rows = t.rows.length
      t.insertAdjacentHTML('afterend', '<i onclick="done = 1">x</i>'); document.querySelector('i').click(); t.innerHTML += '<tr></tr>'</script><p>last</p>`).page, { runScripts: 'dangerously' })
    await new Promise(done => setTimeout(done, 20))
    expect([window.rows, window.done, window.t.rows.length]).toEqual([2, 1, 3])
    expect(window.document.body.innerHTML).toMatch(/<\/table><i onclick="done = 1">x<\/i>1 &lt; 2 <b>c<\/b> guys<p>last<\/p>$/)
  })
  it('puts in the other open files', () => {
    const others = [{ name: 'style.css', text: 'p { color: red }' }, { name: 'app.js', text: 'console.log("</script>")' }, { name: 'late.js', text: 'late()' },
      { name: 'logo.svg', text: '<svg a="1"/>' }]
    const { page, missing } = runDocument(`<head><link rel="stylesheet" href="./css/style.css?v=2"><script defer src="late.js"></script></head>
      <img alt="" src="logo.svg"><script src="/app.js"></script>`, others)
    expect(missing).toEqual([])
    expect(own(page)).toContain('<style>p { color: red }</style>')
    expect(own(page)).toContain('console.log("\\x3c/script>")')
    expect(own(page)).toContain('src="data:image/svg+xml,%3Csvg%20a%3D%221%22%2F%3E"')
    expect(own(page).endsWith('<script>late()</script>')).toBe(true)
    // for the still preview nothing is put in front
    expect(runDocument('<p>', [], false).page).toBe('<p>')
  })
  it('only believes messages of its own form', () => {
    expect(readMessage({ preview: 'error', text: 'x'.repeat(900) })!.text).toHaveLength(500)
    for (const data of [null, 'ready', { preview: 'token' }, { type: 'ready' }, 3]) expect(readMessage(data)).toBeNull()
    expect(readMessage({ preview: 'ready', text: { a: 1 } })).toEqual({ preview: 'ready', text: '' })
  })
})

describe('loops', () => {
  const cases: [string, string][] = [
    ['while (true) {}', 'while (__loop()&&(true)) {}'],
    ['while(a // end\n) b()', 'while(__loop()&&(a) // end\n) b()'],
    ['do { x() } while (y)', 'do { x() } while (__loop()&&(y))'],
    ['for (;;) x()', 'for (;__loop();) x()'],
    ['for (let i = 0; i < 3; i++) x()', 'for (let i = 0;__loop()&&( i < 3); i++) x()'],
    ['for (const a of b) { c() }', 'for (const a of b) {__loop(); c() }'],
    ['for (const a of b) c()', 'for (const a of b) c()'],
    ['for (let i = f(function(){ for(;;){} }); i; ) {}', 'for (let i = f(function(){ for(;__loop();){} });__loop()&&( i); ) {}'],
    ['x = "while (1) {}"; // for (;;)\n/* while (1) */', 'x = "while (1) {}"; // for (;;)\n/* while (1) */'],
    ['x = `a ${ (() => { while (1) {} })() } while (2)`', 'x = `a ${ (() => { while (__loop()&&(1)) {} })() } while (2)`'],
    ['r = /while (x)["\'`]/g; while (1) {}', 'r = /while (x)["\'`]/g; while (__loop()&&(1)) {}'],
    ['a = b / c; while (1) d = 1 / 2', 'a = b / c; while (__loop()&&(1)) d = 1 / 2'],
    ['o.while(1); o.for(a;b;c)', 'o.while(1); o.for(a;b;c)'],
    // not readable for certain: as it was
    ['while (1 { "', 'while (1 { "'],
    ['x = "open\nwhile (1) {}', 'x = "open\nwhile (1) {}'],
  ]
  for (const [code, guarded] of cases) it(code.slice(0, 50), () => expect(guardLoops(code)).toBe(guarded))

  it('still do the same', () => {
    const code = `let s = '', n = 0
      for (let i = 0, j = 9; i < j; i++, j--) { if (i % 2) continue; s += i + ':' + j + ' ' }
      do n++; while (n < 5)
      outer: while (n-- > 0) { for (const c of 'ab') { if (n === 2) break outer; s += c } }
      return s + n`
    const run = (text: string) => new Function('__loop', text)(() => true)
    expect(run(guardLoops(code))).toBe(run(code))
    expect(guardLoops(code).match(/__loop\(\)/g)).toHaveLength(4)
  })
})
