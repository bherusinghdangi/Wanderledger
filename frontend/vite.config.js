import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    host: true,
    proxy: {
      '/health': {
        target: 'http://localhost:5000',
        changeOrigin: true,
      },
      // Forward /api/* to Flask during local dev — eliminates CORS issues
      '/api': {
        target: 'http://localhost:5000',
        changeOrigin: true,
        // SSE streams: disable buffering so events arrive immediately
        configure: (proxy) => {
          proxy.on('proxyReq', (_proxyReq, req) => {
            if (req.headers['accept'] === 'text/event-stream') {
              _proxyReq.setHeader('Cache-Control', 'no-cache');
            }
          });
        },
      },
    },
  },
});
