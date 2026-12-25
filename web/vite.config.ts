import { readFileSync, readdirSync } from 'node:fs'
import { defineConfig, type Plugin, type ProxyOptions } from 'vite'
import react from '@vitejs/plugin-react'

const backend = 'http://127.0.0.1:8790'

// Studio answers only to its own Host and Origin (local-only protection). The dev server on
// :5173 forwards with the backend's Host and turns its own Origin into the backend's. Any other Origin
// stays as it is, so that Studio still refuses it.
const proxy: ProxyOptions = {
  target: backend,
  changeOrigin: true,
  configure: (p) => {
    p.on('proxyReq', (forwarded, req) => {
      if (req.headers.origin === `http://${req.headers.host}`) forwarded.setHeader('origin', backend)
    })
  },
}

/**
 * What pdf.js loads while it draws a PDF: character maps, the standard fonts and the image decoders without
 * WebAssembly (the CSP allows none). They become files of the interface, each with its license beside it.
 * The version is part of the path, because everything under assets/ is cached for good. In the dev server
 * they come from node_modules (src/lib/pdf.ts).
 */
const pdfFiles: Plugin = {
  name: 'studio-pdf-files',
  apply: 'build',
  generateBundle() {
    const root = new URL('./node_modules/pdfjs-dist/', import.meta.url)
    const { version } = JSON.parse(readFileSync(new URL('package.json', root), 'utf8')) as { version: string }
    const add = (file: string) =>
      this.emitFile({ type: 'asset', fileName: `assets/pdfjs-${version}/${file}`, source: readFileSync(new URL(file, root)) })
    add('LICENSE')
    const wanted: Record<string, RegExp> = {
      cmaps: /./,
      // not Liberation Sans (GPL-2.0): it stands in for Arial, for which every system has a font of its own
      standard_fonts: /^(?!.*Liberation)/i,
      wasm: /^LICENSE_(PDFJS_)?(JBIG2|OPENJPEG)$|^(jbig2|openjpeg)_nowasm_fallback\.js$/,
    }
    for (const [folder, files] of Object.entries(wanted))
      for (const name of readdirSync(new URL(folder, root))) if (files.test(name)) add(`${folder}/${name}`)
  },
}

export default defineConfig({
  plugins: [react(), pdfFiles],
  server: {
    port: 5173,
    proxy: {
      '/api': proxy,
      '/media': proxy,
    },
  },
  preview: {
    proxy: {
      '/api': proxy,
      '/media': proxy,
    },
  },
  build: {
    outDir: '../server/static',
    emptyOutDir: true,
    target: 'es2022',
    // fonts (KaTeX) stay files: the CSP allows fonts only from Studio itself, not data: URLs
    assetsInlineLimit: (file: string) => (/\.(woff2?|ttf|otf)$/i.test(file) ? false : undefined),
  },
})
