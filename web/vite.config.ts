import { defineConfig, type ProxyOptions } from 'vite'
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

export default defineConfig({
  plugins: [react()],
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
