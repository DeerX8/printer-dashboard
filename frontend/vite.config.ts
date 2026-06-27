import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Dev server listens on 0.0.0.0 so the LXC's dashboard is reachable from the
// Mac browser. /api and /ws are proxied to the FastAPI backend (same origin
// in the browser, so no CORS).
export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    port: 5173,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true },
      '/ws': { target: 'ws://127.0.0.1:8000', ws: true },
      // go2rtc (camera) — same path serves its HTTP assets/API and the WS signaling.
      '/go2rtc': { target: 'http://127.0.0.1:1984', changeOrigin: true, ws: true },
    },
  },
})
