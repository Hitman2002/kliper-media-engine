/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';
import { syntheticLive } from './scripts/synthetic-live.ts';

// The control plane sends no CORS headers, so the browser reaches it through this same-origin proxy.
const api = process.env.KLIPER_API_URL ?? 'http://127.0.0.1:18081';
const proxy = { '/api': api, '/health': api };

export default defineConfig({
  plugins: [react(), syntheticLive()],
  server: { host: '127.0.0.1', port: 5173, strictPort: true, proxy },
  preview: { host: '127.0.0.1', port: 4173, strictPort: true, proxy },
  build: { chunkSizeWarningLimit: 800 },
  test: { environment: 'jsdom', include: ['tests/**/*.test.{ts,tsx}'], restoreMocks: true },
});
