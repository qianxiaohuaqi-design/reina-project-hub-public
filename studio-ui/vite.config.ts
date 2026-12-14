import { defineConfig } from 'vite';

export default defineConfig({
  base: '/studio/',
  build: {
    // Fonts must remain same-origin files to preserve font-src 'self' CSP.
    assetsInlineLimit: 0,
    rollupOptions: { input: { studio: 'index.html', render: 'render.html' } },
  },
  plugins: [{
    name: 'daylight-local-board-assets',
    enforce: 'pre',
    transform(code, id) {
      if (!id.replaceAll('\\', '/').includes('/@excalidraw/excalidraw/dist/') ||
          !code.includes('ASSETS_FALLBACK_URL')) return;
      const internalCdn = /\x60https:\/\/esm\.sh\/\$\{[^\n]{1,200}?\}\/dist\/prod\/\x60/g;
      return { code: code.replace(internalCdn, 'new URL("/studio/assets/excalidraw/",location.origin).href'), map: null };
    },
  }],
  server: {
    host: '127.0.0.1',
    proxy: { '/api': 'http://127.0.0.1:8765' },
  },
});
