import {defineConfig} from 'vite'
export default defineConfig({
  build: {
    outDir: '../star_chat/static', emptyOutDir: true,
    rollupOptions: {
      output:{manualChunks(id){
        if (id.includes('/node_modules/highlight.js/')) return 'highlight'
        if (/\/node_modules\/(?:react-dom|react|scheduler)\//.test(id)) return 'react'
      }}
    }
  },
  server: {host:'127.0.0.1', proxy: {'/api': 'http://127.0.0.1:8765'}}
})

