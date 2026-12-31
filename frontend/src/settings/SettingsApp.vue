<script setup>
// 设置页：同一个 index.html 用 ?view=settings 进入。
// 改动立刻发给 Python（立即生效），写盘由后端在窗口关闭时统一处理。
import { onMounted, ref } from 'vue'

import { connectBridge } from '../bridge.js'
import SwitchControl from './SwitchControl.vue'

const enabled = ref(true)
const doNotDisturb = ref(false)
const privacyMode = ref(false)
const displayScreen = ref('cursor')

const SCREEN_OPTIONS = [
  { value: 'cursor', label: '跟随鼠标' },
  { value: 'primary', label: '主屏幕' },
]

let bridge = null

function applyConfig(raw) {
  let data = raw
  if (typeof raw === 'string') {
    try {
      data = JSON.parse(raw)
    } catch (error) {
      console.warn('[settings] 配置解析失败', error)
      return
    }
  }
  if (!data || typeof data !== 'object') return

  enabled.value = Boolean(data.enabled)
  doNotDisturb.value = Boolean(data.doNotDisturb)
  privacyMode.value = Boolean(data.privacyMode)
  displayScreen.value = data.displayScreen === 'primary' ? 'primary' : 'cursor'
}

function send(method, value) {
  if (bridge && typeof bridge[method] === 'function') {
    bridge[method](value)
  }
}

function setEnabled(value) {
  enabled.value = value
  send('set_enabled', value)
}

function setDoNotDisturb(value) {
  doNotDisturb.value = value
  send('set_do_not_disturb', value)
}

function setPrivacyMode(value) {
  privacyMode.value = value
  send('set_privacy_mode', value)
}

function setDisplayScreen(mode) {
  if (displayScreen.value === mode) return
  displayScreen.value = mode
  send('set_display_screen', mode)
}

function closeWindow() {
  if (bridge && typeof bridge.request_close === 'function') {
    bridge.request_close()
  }
}

onMounted(async () => {
  bridge = await connectBridge('settingsBridge')
  if (bridge) {
    if (typeof bridge.configLoaded?.connect === 'function') {
      bridge.configLoaded.connect(applyConfig)
    }
    bridge.frontend_ready?.()
    return
  }

  // 浏览器预览：没有 Python，用默认配置把页面填上。
  applyConfig({
    enabled: true,
    doNotDisturb: false,
    privacyMode: false,
    displayScreen: 'cursor',
  })
})
</script>

<template>
  <div class="settings">
    <header class="settings__header">
      <h1 class="settings__title">设置</h1>
      <p class="settings__hint">改动立即生效，关闭窗口时保存。</p>
    </header>

    <section class="settings__group">
      <div class="row">
        <div class="row__text">
          <span class="row__title">启用通知岛</span>
          <span class="row__desc">关闭后不再弹出任何横幅，也不检测刷屏</span>
        </div>
        <SwitchControl
          :model-value="enabled"
          label="启用通知岛"
          @update:model-value="setEnabled"
        />
      </div>

      <div class="row">
        <div class="row__text">
          <span class="row__title">免打扰</span>
          <span class="row__desc">暂时不弹横幅，也不打断刷屏；托盘里也能切换</span>
        </div>
        <SwitchControl
          :model-value="doNotDisturb"
          label="免打扰"
          @update:model-value="setDoNotDisturb"
        />
      </div>

      <div class="row">
        <div class="row__text">
          <span class="row__title">隐私模式</span>
          <span class="row__desc">横幅只显示“收到一条新通知”，不显示应用名、标题和正文</span>
        </div>
        <SwitchControl
          :model-value="privacyMode"
          label="隐私模式"
          @update:model-value="setPrivacyMode"
        />
      </div>

      <div class="row">
        <div class="row__text">
          <span class="row__title">显示屏幕</span>
          <span class="row__desc">横幅弹在哪块屏幕上</span>
        </div>
        <div class="segmented" role="radiogroup" aria-label="显示屏幕">
          <button
            v-for="option in SCREEN_OPTIONS"
            :key="option.value"
            class="segmented__item"
            type="button"
            role="radio"
            :class="{ 'segmented__item--on': displayScreen === option.value }"
            :aria-checked="displayScreen === option.value ? 'true' : 'false'"
            @click="setDisplayScreen(option.value)"
          >
            {{ option.label }}
          </button>
        </div>
      </div>
    </section>

    <footer class="settings__footer">
      <button class="btn" type="button" @click="closeWindow">关闭</button>
    </footer>
  </div>
</template>

<style>
/* 通知页把 body 压成内容宽度、透明底；设置页要恢复成普通页面。 */
html.settings-view,
body.settings-view {
  width: auto;
  min-width: 0;
  overflow: auto;
  background: var(--page-bg);
}

body.settings-view #app {
  display: block;
}
</style>

<style scoped>
.settings {
  display: flex;
  flex-direction: column;
  gap: 14px;
  box-sizing: border-box;
  min-height: 100vh;
  padding: 18px 18px 14px;
  color: var(--title-color);
  font-size: 13px;
  line-height: 1.45;
}

.settings__title {
  margin: 0;
  font-size: 16px;
  font-weight: 650;
}

.settings__hint {
  margin: 4px 0 0;
  color: var(--body-color);
  font-size: 12px;
}

.settings__group {
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--card-border);
  border-radius: 12px;
  background: var(--row-bg);
}

.row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 14px;
}

.row + .row {
  border-top: 1px solid var(--divider);
}

.row__text {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.row__title {
  color: var(--title-color);
  font-size: 13px;
  font-weight: 600;
}

.row__desc {
  color: var(--body-color);
  font-size: 12px;
}

.segmented {
  display: flex;
  flex: 0 0 auto;
  gap: 2px;
  padding: 2px;
  border-radius: 999px;
  background: var(--page-bg);
}

.segmented__item {
  padding: 4px 10px;
  border: 1px solid transparent;
  border-radius: 999px;
  background: transparent;
  color: var(--body-color);
  font-size: 12px;
  cursor: pointer;
}

.segmented__item--on {
  border-color: var(--action-border);
  background: var(--action-bg);
  color: var(--action-hover-color);
}

.settings__footer {
  display: flex;
  justify-content: flex-end;
  margin-top: auto;
}

.btn {
  padding: 6px 18px;
  border: 1px solid var(--action-border);
  border-radius: 999px;
  background: var(--action-bg);
  color: var(--action-color);
  font-size: 12.5px;
  cursor: pointer;
}

.btn:hover {
  background: var(--action-hover-bg);
  color: var(--action-hover-color);
}
</style>
