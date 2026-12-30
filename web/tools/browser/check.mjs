// Opens the pages of a running Studio in real browsers: errors, accessibility (axe), sideways scrolling, and the
// parts that only a real layout can prove (gallery rows, focus, the growing chat list).
//   node check.mjs <http://localhost:port/> <folder for pictures of failures> [chromium,firefox,webkit,chrome]
// STUDIO_BROWSER_TOOLS: another folder whose node_modules holds playwright and axe-core.
import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

const require = createRequire(process.env.STUDIO_BROWSER_TOOLS ? join(process.env.STUDIO_BROWSER_TOOLS, 'x.js') : import.meta.url)
const playwright = require('playwright')
const axe = `${readFileSync(require.resolve('axe-core/axe.min.js'), 'utf8')};0`
const [, , base, pictures, only = 'chromium,firefox,webkit'] = process.argv

const PAGES = { welcome: 'chat', chat: 'chat', image: 'bild', settings: 'einstellungen', models: 'modelle', video: 'video' }
const LOOKS = {
  light: { viewport: { width: 1280, height: 820 }, colorScheme: 'light', lang: 'en' },
  dark: { viewport: { width: 1280, height: 820 }, colorScheme: 'dark', lang: 'de' },
  phone: { viewport: { width: 390, height: 780 }, colorScheme: 'light', lang: 'de' },
}
// Firefox and WebKit name a viewport key they do not know; that is no error of the page
const HARMLESS = /interactive-widget/

const problems = []
const say = (where, what) => {
  problems.push(`${where}: ${what}`)
  console.log(`FAIL ${where}: ${what}`)
}

async function open(browser, look, where) {
  const { lang, ...options } = LOOKS[look]
  const context = await browser.newContext({ ...options, locale: 'de-DE', reducedMotion: 'reduce' })
  await context.addInitScript((l) => localStorage.setItem('studio.lang', l), lang)
  const page = await context.newPage()
  page.on('console', (m) => m.type() === 'error' && !HARMLESS.test(m.text()) && say(where, `console: ${m.text().slice(0, 300)}`))
  page.on('pageerror', (e) => say(where, `error: ${String(e).slice(0, 300)}`))
  // no model is installed here: show the pages as with one
  await page.route('**/api/status', async (route) => {
    const res = await route.fetch().catch(() => null)
    const j = await res?.json().catch(() => null)
    if (!j) return // the page is closed already
    Object.assign(j.models, { needs_setup: false, choose_chat: false })
    for (const f of ['chat', 'images']) j.features[f] = { ...j.features[f], available: true, reason: null }
    Object.assign(j.engine, { ready: true, detail: null, models_missing: [] })
    await route.fulfill({ response: res, json: j })
  })
  return { context, page }
}

/** Rows out of sight are only space: the height must stay the same, and no gap may stay. */
async function rows(page, where) {
    const found = await page.evaluate(async () => {
      const feed = document.querySelector('.feed-scroll')
      const wait = (ms) => new Promise((r) => setTimeout(r, ms))
      const pages = () => document.querySelectorAll('.feed__grid').length
      // load until enough is there and nothing more arrives, however slow the computer is
      for (let i = 0, still = 0; i < 60 && still < 5; i++) {
        const before = pages()
        if (feed.scrollHeight < 20000) feed.scrollTop = feed.scrollHeight
        else feed.scrollTop = 0
        await wait(200)
        still = feed.scrollTop === 0 && pages() === before ? still + 1 : 0
      }
      // the images alone: a note above the composer comes and goes, and with it the room below them
      const rowsHeight = () => document.querySelector('.feed').offsetHeight
      const height = rowsHeight()
      // for the message when something is wrong: which day changed, and where the page stood
      const days = () => [...document.querySelectorAll('.feed__group')].map((g) => Math.round(g.getBoundingClientRect().height))
      const before = days()
      const out = { height, drift: 0, gaps: [], tiles: 0, changed: null }
      const gaps = () => {
        const view = feed.getBoundingClientRect()
        return [...document.querySelectorAll('.feed__space')].filter((space) => {
          const r = space.getBoundingClientRect()
          return r.bottom > view.top + 1 && r.top < view.bottom - 1
        }).length
      }
      for (let i = 0; i <= 20; i++) {
        feed.scrollTop = ((height - feed.clientHeight - 1500) * i) / 20
        // often, not once: a wrong height can last only a few frames
        for (const from = performance.now(); performance.now() - from < 200; await wait(5)) {
          out.drift = Math.max(out.drift, Math.abs(rowsHeight() - height))
          if (!out.changed && Math.abs(rowsHeight() - height) > 2) {
            const now = days()
            out.changed = { step: i, days: [before.length, now.length], width: document.querySelector('.feed__grid').getBoundingClientRect().width,
              which: now.flatMap((h, k) => (h === before[k] ? [] : [[k, before[k], h]])).slice(0, 8) }
          }
        }
        out.tiles = Math.max(out.tiles, document.querySelectorAll('.feed [data-image-id]').length)
        // a busy computer may draw the rows late; a gap that stays is the fault
        const from = performance.now()
        while (gaps() && performance.now() - from < 2000) await wait(20)
        if (gaps()) out.gaps.push({ step: i, spaces: gaps(), top: Math.round(feed.scrollTop) })
      }
      feed.scrollTop = 0
      await wait(200)
      return out
    })
    if (found.height < 5000) say(where, `the gallery did not load more images (${found.height} px)`)
    if (found.drift > 2 || found.gaps.length) say(where, `gallery rows: ${JSON.stringify(found)}`)
    if (found.tiles > 200) say(where, `${found.tiles} tiles in the page at once`)
}

/** Nothing is cut off at the side of a small phone, however long the texts of the person are. */
async function small(page, where) {
  await page.setViewportSize({ width: 320, height: 700 })
  await page.waitForTimeout(300)
  const found = await page.evaluate(() => {
    const wide = [document.documentElement, ...document.querySelectorAll('body *')].filter((e) => {
      if (e.scrollWidth <= e.clientWidth + 1) return false
      // a row of tabs or a line of code may scroll sideways; a part that also holds the page may not
      return e === document.documentElement || (e.clientHeight > innerHeight / 2 && /auto|scroll/.test(getComputedStyle(e).overflowX))
    })
    return wide.map((e) => `${e.className || e.tagName} ${e.scrollWidth} > ${e.clientWidth}`)
  })
  if (found.length) say(where, `wider than a window of 320 px: ${found.join(', ')}`)
}

const TESTS = {
  async image(page, where) {
    const { width, height } = page.viewportSize()
    // a few widths: a line of tiles can miss the edge by a fraction of a pixel at one of them only
    for (const less of [0, 15, 7]) {
      await page.setViewportSize({ width: width - less, height })
      await page.waitForTimeout(300)
      await rows(page, `${where} ${width - less}px`)
    }
    if ((await page.locator('.feed .tile--failed').count()) !== 1) say(where, 'the failed job has no tile')

    // the viewer gives the focus to the picture shown last, although its row was not drawn
    await page.locator('.feed [data-image-id]').first().click()
    await page.waitForTimeout(500)
    for (let i = 0; i < 40; i++) await page.keyboard.press('ArrowRight', { delay: 20 })
    await page.keyboard.press('Escape')
    await page.waitForTimeout(800)
    const focus = await page.evaluate(() => {
      const r = document.activeElement.getBoundingClientRect()
      return { id: document.activeElement.dataset.imageId, seen: r.top < innerHeight && r.bottom > 0 }
    })
    if (!focus.id || !focus.seen) say(where, `focus after the viewer: ${JSON.stringify(focus)}`)
  },
  /** The list draws 200 chats and more at its end. */
  async chat(page, where, look) {
    if (look === 'phone') return // behind the menu there
    const count = () => page.locator('.chat-item').count()
    const first = await count()
    await page.evaluate(() => {
      const list = document.querySelector('.sidebar__list')
      list.scrollTop = list.scrollHeight
    })
    await page.waitForTimeout(500)
    const then = await count()
    if (first !== 200 || then <= first) say(where, `chat list: ${first}, then ${then} rows`)
  },
}

for (const name of only.split(',')) {
  // "chrome" is the Chrome of this computer, for a run without a download
  const browser = await (name === 'chrome' ? playwright.chromium.launch({ channel: 'chrome' }) : playwright[name].launch())
  for (const look of Object.keys(LOOKS)) {
    for (const [key, path] of Object.entries(PAGES)) {
      const where = `${name} ${look} ${key}`
      const before = problems.length
      const { context, page } = await open(browser, look, where)
      try {
        await page.goto(base + path)
        await page.waitForTimeout(1500)
        const later = page.getByRole('button', { name: /^(Later|Später)$/ })
        const welcome = await later.count()
        if (key === 'welcome' && !welcome) say(where, 'the welcome screen did not open')
        // the models page has none
        if (key !== 'welcome' && welcome) await later.click()
        await page.waitForTimeout(300)
        await TESTS[key]?.(page, where, look)
        const wide = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
        if (wide > 0) say(where, `the page is ${wide} px wider than the window`)
        await page.evaluate(axe)
        const found = await page.evaluate(async () =>
          (await window.axe.run()).violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.html.slice(0, 160)).join(' | ')}`))
        for (const v of found) say(where, `axe ${v}`)
        if (look === 'phone') await small(page, where)
      } catch (e) {
        say(where, String(e).slice(0, 400))
      }
      if (problems.length > before) await page.screenshot({ path: join(pictures, `${where.replaceAll(' ', '-')}.png`) }).catch(() => {})
      else console.log(`ok   ${where}`)
      await context.close()
    }
  }
  await browser.close()
}
console.log(problems.length ? `${problems.length} problems` : 'all pages ok')
process.exit(problems.length ? 1 : 0)
