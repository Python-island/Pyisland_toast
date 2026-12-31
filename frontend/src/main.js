import { createApp } from 'vue'
import App from './App.vue'
import SettingsApp from './settings/SettingsApp.vue'
import './style.css'
import './styles/theme.css'

const params = new URLSearchParams(window.location.search)

// 同一个入口页用 ?view=settings 切到设置页；两个根组件都静态引入，
// 避免 file:// 下动态 import 的加载风险。
if (params.get('view') === 'settings') {
  document.documentElement.classList.add('settings-view')
  document.body.classList.add('settings-view')
  document.title = 'Pyisland Toast 设置'
  createApp(SettingsApp).mount('#app')
} else {
  if (params.get('debugBounds') === '1') {
    document.body.classList.add('debug-bounds')
  }
  createApp(App).mount('#app')
}
