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
  it('checks the loops in handlers and in "javascript:" too, in every way to write them', async () => {
    const guarded = (html: string) => own(runDocument(html).page)
    expect(guarded('<body onload="while(1);">')).toBe('<body onload="while(__loop()&amp;&amp;(1));">')
    expect(guarded("<a class=b ONCLICK='for(;;) go(\"x\")' id=c>")).toBe('<a class=b ONCLICK="for(;__loop();) go(&quot;x&quot;)" id=c>')
    expect(guarded('<img src=x onerror=while(1);>')).toBe('<img src=x onerror="while(__loop()&amp;&amp;(1));">')
    expect(guarded('<i onclick="for(var i=0;i&lt;3&amp;&amp;i&#60;9;i++)go()">')).toBe('<i onclick="for(var i=0;__loop()&amp;&amp;(i&lt;3&amp;&amp;i&lt;9);i++)go()">')
    expect(guarded('<i onclick="&#119;hile(1);">')).toContain('__loop')
    expect(guarded('<a href="javascript:while(1);">')).toContain('__loop')
    for (const same of ['<i onclick="go(\'while (1)\')" title="while (1) {}">', '<i onclick="while (a&nosuch;b) c()">', '<p>while (1) onclick="while(1)"</p>',
      '<!-- <body onload="while(1)"> --><p>', '<textarea><body onload="while(1)"></textarea>']) expect(guarded(same)).toBe(same)
    // the still preview runs nothing and stays as written
    const still = '<body onload="while(1);"><script>while(1);</script>'
    expect(runDocument(still, [], false).page).toBe(still)
    // and it does the same as before
    const { window } = new JSDOM(runDocument(`<i id="i" onclick="for (var n = 0; n &lt; 3 &amp;&amp; this.id === 'i'; n++) this.title += &quot;x&quot;">`).page, { runScripts: 'dangerously' })
    window.document.getElementById('i').click()
    expect(window.document.getElementById('i').title).toBe('xxx')
  })
  it('keeps no rules for loading pages ahead', async () => {
    const rules = '{"prefetch":[{"urls":["https://a.example/?q=secret"]}]}'
    for (const type of ['speculationrules', ' SpeculationRules ', 'speculation&#114;ules'])
      expect(own(runDocument(`<p>a</p><script type="${type}">${rules}</script><b>c</b>`).page)).toBe('<p>a</p><b>c</b>')
    // what a script makes later: the element goes, and the text never reaches it where the browser asks the policy first
    let asked: { createScript: (code: string, type: string, sink: string) => string } | undefined
    const { window } = new JSDOM(runDocument(`<body><script>var s = document.createElement('script'); s.type = 'speculation' + 'rules'; s.text = '${rules}'; document.body.append(s)</script>`).page,
      { runScripts: 'dangerously', beforeParse: (w: Record<string, unknown>) => { w.trustedTypes = { createPolicy: (_: string, policy: typeof asked) => { asked = policy } } } })
    await new Promise(done => setTimeout(done, 20))
    expect(window.document.querySelectorAll('script[type]')).toHaveLength(0)
    expect(asked!.createScript(` ${rules}`, 'TrustedScript', 'HTMLScriptElement text')).toBe('')
    for (const other of ['{"a":1}', '{ prefetch() }', 'go()']) expect(asked!.createScript(other, 'TrustedScript', 'HTMLScriptElement text')).toBe(other)
  })
  it('is worked out in one pass, also for a text that is made to take long', () => {
    const size = 300_000, fill = (part: string) => part.repeat(size / part.length)
    const from = performance.now()
    for (const part of ['<script>', '<script ', '<style>', '<style ', '<link ', '<link rel="', '<img ', "<img alt='", '<!--', '<!--<script>', '</p ', '<p a=b ', '<a:', '<x onclick="&#1;"', '<script></script ', '<script type="'])
      for (const running of [true, false]) runDocument(fill(part), [], running)
    let n = 0
    const many = runDocument(fill('<img src=12345>').replace(/12345/g, () => String(n++))).missing
    expect(many).toHaveLength(20_000)
    // one file, named thousands of times
    const { page, missing } = runDocument(fill('<img src=a.svg>') + fill('<script src=a.js></script>'), [{ name: 'a.svg', text: ' '.repeat(size) }, { name: 'a.js', text: 'while(1);'.repeat(30_000) }])
    expect(page.length).toBeLessThan(30_000_000)
    expect(missing).toEqual(['a.svg', 'a.js'])
    expect(performance.now() - from).toBeLessThan(8000)
  }, 60_000)
  it('tells once about a loop it stopped, and still about other errors', async () => {
    const told: [string, string][] = []
    let now = 0
    // the clock jumps instead of running for four seconds
    const { window } = new JSDOM(runDocument(`<script>function go() { while (true) {} }</script>`).page, {
      runScripts: 'dangerously', beforeParse: (w: typeof globalThis) => {
        w.Date.now = () => (now += 100)
        w.postMessage = ((data: { preview: string; text: string }) => { told.push([data.preview, data.text]) }) as typeof w.postMessage
      },
    })
    const fails = (message: string) => window.dispatchEvent(new window.ErrorEvent('error', { message }))
    let stopped = ''
    try { window.go() } catch (e) { stopped = (e as Error).message }
    expect(stopped).toContain('ran too long')
    // what the browsers say about it right after: Chromium and Firefox the text, WebKit nothing; a promise hands over the error
    fails('Uncaught Error: ' + stopped)
    fails('Script error.')
    window.dispatchEvent(Object.assign(new window.Event('unhandledrejection'), { reason: new Error(stopped) }))
    fails('x is not defined')
    expect(told).toEqual([['loop', ''], ['error', 'x is not defined']])
    await new Promise(done => setTimeout(done, 20))
    fails('Script error.')
    expect(told.at(-1)).toEqual(['error', 'Script error.'])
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
    expect(readMessage({ preview: 'ready', text: { a: 1 } })).toEqual({ preview: 'ready', text: '', from: '' })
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
    ['for (const a of b) c()', 'for (const a of b) if(!__loop());else  c()'],
    ['for (x of y()); for (;;);', 'for (x of y()) if(!__loop());else ; for (;__loop(););'],
    ['if (a) /"/.test(b); while (1);', 'if (a) /"/.test(b); while (__loop()&&(1));'],
    ['x = f(a) / 2 + "/"; while (1);', 'x = f(a) / 2 + "/"; while (__loop()&&(1));'],
    ['while (a<!b) c()', 'while (__loop()&&(a<!b)) c()'],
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

  it('takes a script with thousands of loops in each other in one pass', () => {
    const deep = 'while('.repeat(42_000) + '1' + ')'.repeat(42_000) + ';'
    const from = performance.now()
    expect(guardLoops(deep).match(/__loop/g)).toHaveLength(42_000)
    expect(performance.now() - from).toBeLessThan(5000)
  })
  it('still do the same', () => {
    const code = `let s = '', n = 0
      for (let i = 0, j = 9; i < j; i++, j--) { if (i % 2) continue; s += i + ':' + j + ' ' }
      do n++; while (n < 5)
      outer: while (n-- > 0) { for (const c of 'ab') { if (n === 2) break outer; s += c } }
      if (n) for (const c of 'xy') if (c === 'x') s += c; else s += '!'
      else s += 'no'
      next: for (const a of 'pq') for (const b of 'rs') { if (b === 's') continue next; s += a + b }
      return s + n`
    const run = (text: string) => new Function('__loop', text)(() => true)
    expect(run(guardLoops(code))).toBe(run(code))
    expect(guardLoops(code).match(/__loop\(\)/g)).toHaveLength(7)
  })
})
