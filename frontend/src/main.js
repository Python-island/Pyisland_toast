import { createApp } from 'vue'
import App from './App.vue'
import './style.css'
import './styles/theme.css'

if (new URLSearchParams(window.location.search).get('debugBounds') === '1') {
  document.body.classList.add('debug-bounds')
}

createApp(App).mount('#app')
