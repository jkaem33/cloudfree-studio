// @vitest-environment jsdom
import { expect, it } from 'vitest'
import { cleanCss, cleanElement, framePage } from './documentFrame'
import { takeFonts, withFallback } from './docx'

const HOSTILE = `<h1 onclick="alert(1)" style="background:url(https://evil.test/a.png);color:red">Title</h1>
<script>alert(1)</script><a href="javascript:alert(1)" target="_blank" ping="https://evil.test">link</a>
<img src="https://evil.test/p.png" onerror="alert(1)"><img src="data:image/png;base64,AAAA"><img src="data:text/html;base64,AAAA">
<svg><script>alert(1)</script><a xlink:href="https://evil.test"><text>t</text></a><use href="#x"/><animate attributeName="href"/></svg>
<iframe srcdoc="x"></iframe><form action="https://evil.test"><input></form><object data="x"></object>
<meta http-equiv="refresh" content="0;url=https://evil.test"><link rel="stylesheet" href="https://evil.test/a.css"><base href="https://evil.test">
<style>@import "https://evil.test/b.css"; p{background:url('//evil.test/c')} </style><video poster="https://evil.test"></video>`

it('leaves nothing in a page that runs, loads or leads somewhere', () => {
  const html = framePage(`<html><body>${HOSTILE}</body></html>`)
  expect(html).not.toMatch(/evil\.test|javascript:|alert|onclick|onerror|<script|<iframe|<form|<object|<link|<base|refresh/i)
  expect(html).toContain('Title')
  expect(html).toContain('data:image/png;base64,AAAA')
  expect(html).toContain("default-src 'none'")
})

it('counts pictures a browser cannot draw', () => {
  const box = document.createElement('div')
  box.innerHTML = '<img src="data:image/x-emf;base64,AAAA"><img src="data:image/png;base64,AAAA">'
  expect(cleanElement(box)).toBe(1)
})

it('styles cannot end their element', () => {
  expect(cleanCss('a{content:"</style><script>"}')).not.toContain('<')
  expect(cleanCss('a{src:url(data:font/ttf;base64,AA)}')).toContain('data:font')
})

it('styles made to be slow take no time', () => {
  const start = performance.now()
  expect(cleanCss('url('.repeat(200_000))).not.toContain('url(')
  expect(cleanCss(`url(${' '.repeat(200_000)}`)).not.toContain('url(')
  cleanCss('@import'.repeat(200_000))
  takeFonts('@font-face{'.repeat(200_000))
  takeFonts(`@font-face{font-family:x;src:${'url(data:'.repeat(200_000)}}`)
  withFallback('font-family:'.repeat(200_000))
  withFallback('--docx-'.repeat(200_000))
  expect(performance.now() - start).toBeLessThan(2000)
})

it('takes the fonts out of the styles and puts a like one behind every other', () => {
  const { css, fonts } = takeFonts("@font-face { font-family: 'Own'; src: url(data:font/ttf;base64,QUI=); font-weight: bold; } p { color: red }")
  expect(css.trim()).toBe('p { color: red }')
  expect(fonts.map((f) => [f.family, f.weight, f.style, f.bytes.byteLength])).toEqual([['Own', 'bold', 'normal', 2]])
  expect(withFallback('font-family: Calibri; color: red')).toBe("font-family: Calibri,Carlito,'Like Calibri',sans-serif; color: red")
  expect(withFallback("font-family:'Times New Roman'}")).toContain("'Times New Roman',serif")
  expect(withFallback('font-family: var(--docx-minorHAnsi-font)')).toBe('font-family: var(--docx-minorHAnsi-font)')
})
