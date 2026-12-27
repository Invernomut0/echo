import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Another backend can be tried next to the one in use: ECHO_BACKEND=http://127.0.0.1:8010
const backend = process.env.ECHO_BACKEND ?? 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    // Loopback unless start.sh is run with ECHO_LAN=1, which also requires API_TOKEN.
    host: process.env.ECHO_LAN === '1' ? '0.0.0.0' : '127.0.0.1',
    port: 5173,
    open: false,
    proxy: {
      '/api': {
        target: backend,
        changeOrigin: true,
      },
      '/health': {
        target: backend,
        changeOrigin: true,
      },
      '/ws': {
        target: backend.replace('http', 'ws'),
        ws: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
})
