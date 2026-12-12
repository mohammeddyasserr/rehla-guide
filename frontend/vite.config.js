import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const apiTarget = 'http://127.0.0.1:8000'

// The SPA page /chats shares its name with the backend /chats API. Browser
// navigations must reach the app; only fetch/XHR calls go to the API.
function serveAppForPageLoad(request) {
  if ((request.headers.accept || '').includes('text/html')) {
    return '/index.html'
  }
}

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/auth': { target: apiTarget, bypass: serveAppForPageLoad },
      '/chats': { target: apiTarget, bypass: serveAppForPageLoad },
      '/admin': { target: apiTarget, bypass: serveAppForPageLoad },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: './src/test/setup.js',
  },
})
