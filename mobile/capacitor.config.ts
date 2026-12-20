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
    // The app is dark (the bifrost theme has one scheme): light bar icons, drawn edge to edge.
    SystemBars: { style: 'DARK', initialViewportFitValueHint: 'cover' },
  },
};

export default config;
