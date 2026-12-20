/// <reference types="vitest/config" />
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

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
  // `@/` is this app's src: the files shared verbatim with the web resolve their imports here.
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  define: { __APP_VERSION__: JSON.stringify(version) },
  server: {
    port: 5174,
    // The web's translations and shared files live next door.
    fs: { allow: ['..'] }, proxy: { '/api': { target: hub, ws: true, changeOrigin: true } } },
  test: { environment: 'happy-dom' },
});
