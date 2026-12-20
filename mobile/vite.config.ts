/// <reference types="vitest/config" />
import { readFileSync } from 'node:fs';

import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';
import tailwindcss from '@tailwindcss/vite';

const version: string = JSON.parse(
  readFileSync(new URL('./package.json', import.meta.url), 'utf8'),
).version;

// In a browser (npm run dev) the hub is this origin: /api goes to the dev hub, sockets too.
const hub = process.env.VITE_HUB_PROXY ?? 'http://localhost:8000';

export default defineConfig({
  plugins: [vue(), tailwindcss()],
  define: { __APP_VERSION__: JSON.stringify(version) },
  server: { port: 5174, proxy: { '/api': { target: hub, ws: true, changeOrigin: true } } },
  test: { environment: 'happy-dom' },
});
