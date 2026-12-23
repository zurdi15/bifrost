import type { CapacitorConfig } from '@capacitor/cli';

const config: CapacitorConfig = {
  appId: 'dev.zurdi.bifrost',
  appName: 'Bifrost',
  webDir: 'dist',
  // Some hubs are plain http on a LAN: their live sockets (ws://) must open from the
  // app's https://localhost page. HTTP itself goes through CapacitorHttp (native, no CORS).
  android: { allowMixedContent: true },
  plugins: {
    CapacitorHttp: { enabled: true },
    // Drawn edge to edge. Dark is the default scheme; useScheme() changes the bars with it.
    SystemBars: { style: 'DARK', initialViewportFitValueHint: 'cover' },
  },
};

export default config;
