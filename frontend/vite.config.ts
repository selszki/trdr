import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

// A parent shell may export NODE_ENV=production; React's production build has
// no act(), so force the test environment only while Vitest runs.
if (process.env.VITEST) {
  process.env.NODE_ENV = 'test'
}

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { '/api': process.env.TRDR_API_PROXY_TARGET || 'http://127.0.0.1:8000' }
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    css: true
  }
})
