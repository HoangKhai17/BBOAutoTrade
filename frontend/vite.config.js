import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
// Output goes to web-static/ (served by FastAPI). Dev: `npm run dev` proxies /api and /ws to the backend on :8800.
export default defineConfig({
  plugins: [react()],
  base: '/',
  build: { outDir: 'web-static', emptyOutDir: true },
  server: { proxy: { '/api': 'http://127.0.0.1:8800', '/ws': { target: 'ws://127.0.0.1:8800', ws: true } } },
})
