import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// In dev the browser talks to Vite, which proxies API calls to the FastAPI backend (no CORS needed).
const backend = process.env.VITE_BACKEND_URL ?? 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/api': backend, '/health': backend } },
  test: { environment: 'jsdom', setupFiles: ['./src/test/setup.ts'], css: false },
})
