import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.jsx'
import { installBusyRetry } from './utils/busyRetry.js'

installBusyRetry('')   // retry 429/503 from the server with backoff, then say it is busy

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <App />
  </StrictMode>,
)

if ('serviceWorker' in navigator && window.location.protocol === 'https:') {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').then((reg) => {
      console.log('PWA ServiceWorker registered:', reg);
    }).catch((err) => {
      console.error('PWA ServiceWorker registration failed:', err);
    });
  });
}
