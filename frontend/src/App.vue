<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { connectBridge } from './bridge.js'

// 没有应用图标时用 Pyisland 自己的图标（public/img 会被原样拷进 dist）。
const DEFAULT_ICON = 'img/PyislandLogo.png'
const CLOSE_ACTION_ID = 'close'
const DEFAULT_MAX_WIDTH = 560

const stageRef = ref(null)
const item = ref(null)
const visible = ref(false)
const iconFailed = ref(false)

// 告示卡片由 Python 传 maxWidth（右上角窗口要窄一些），普通通知用默认宽度。
const stageStyle = computed(() => {
  const width = item.value?.maxWidth || DEFAULT_MAX_WIDTH
  return { '--card-max-width': `${width}px` }
})

let bridge = null
let resizeObserver = null
let reportFrame = 0
let closeTimer = 0

const EXIT_ANIMATION_MS = 220

function reportSize() {
  const stage = stageRef.value
  if (!stage || !bridge?.report_size || !item.value || !visible.value) return

  const width = stage.offsetWidth
  const height = stage.offsetHeight
  if (width <= 0 || height <= 0) return

  bridge.report_size(width, height)
}

function scheduleReport() {
  if (reportFrame) cancelAnimationFrame(reportFrame)
  reportFrame = requestAnimationFrame(reportSize)
}

function clearCloseTimer() {
  if (closeTimer) {
    clearTimeout(closeTimer)
    closeTimer = 0
  }
}

function finishClose() {
  clearCloseTimer()
  visible.value = false

  // 等离场动画结束后再通知 Python 销毁窗口，避免窗口瞬间消失。
  closeTimer = window.setTimeout(() => {
    bridge?.close_finished?.()
  }, EXIT_ANIMATION_MS)
}

function handlePythonDismiss() {
  if (visible.value) finishClose()
}

function handleUserClose() {
  if (!visible.value) return

  // Python 端停止自动关闭定时器；前端自己播放离场动画。
  bridge?.user_close?.()
  finishClose()
}

function handleAction(action) {
  if (!visible.value || !item.value) return

  bridge?.user_action?.(item.value.id || '', action.id)
  handleUserClose()
}

function normalizeActions(raw) {
  if (!Array.isArray(raw)) return []

  return raw
    .filter((action) => action && action.id && action.id !== CLOSE_ACTION_ID)
    .map((action) => ({ id: String(action.id), label: String(action.label || action.id) }))
}

async function handlePresent(payload) {
  // 新通知直接顶掉旧通知：如果上一条还在播离场动画，取消它的关闭回调，
  // 否则窗口会在新内容刚显示时又被关掉。
  clearCloseTimer()

  let data = payload
  if (typeof payload === 'string') {
    try {
      data = JSON.parse(payload)
    } catch {
      data = { title: payload }
    }
  }

  item.value = {
    id: data.id || '',
    appName: data.appName || data.app_name || 'Pyisland Toast',
    title: data.title || '通知',
    body: data.body || '',
    icon: data.icon || DEFAULT_ICON,
    actions: normalizeActions(data.actions),
    prompt: Boolean(data.prompt),
    maxWidth: Number(data.maxWidth) || 0,
  }
  iconFailed.value = false
  visible.value = true

  await nextTick()
  scheduleReport()
}

onMounted(async () => {
  await nextTick()

  if (stageRef.value && 'ResizeObserver' in window) {
    resizeObserver = new ResizeObserver(scheduleReport)
    resizeObserver.observe(stageRef.value)
  }

  bridge = await connectBridge()

  if (bridge) {
    bridge.presentRequested?.connect(handlePresent)
    bridge.dismissRequested?.connect(handlePythonDismiss)
    bridge.frontend_ready?.()
  } else {
    // 普通浏览器预览：不连接 Python，仅用于调整样式。
    await handlePresent({
      appName: '浏览器预览',
      title: 'Pyisland Toast',
      body: '这是一条紧凑长条通知，超出宽度的正文会以省略号截断。',
      actions: [
        { id: 'mute:5', label: '5分钟' },
        { id: 'mute:30', label: '半小时' },
        { id: 'mute:60', label: '一小时' },
      ],
    })
  }

  scheduleReport()
})

onBeforeUnmount(() => {
  clearCloseTimer()
  if (reportFrame) cancelAnimationFrame(reportFrame)
  resizeObserver?.disconnect()
})
</script>

<template>
  <div ref="stageRef" class="stage" :style="stageStyle">
    <Transition name="toast">
      <article
        v-if="item && visible"
        class="card"
        :class="{ 'card--prompt': item.prompt }"
        role="status"
        aria-live="polite"
        :title="`${item.appName}\n${item.title}${item.body ? `\n${item.body}` : ''}`"
      >
        <div
          class="card__icon"
          :class="{ 'card__icon--fallback': !item.icon || iconFailed }"
          aria-hidden="true"
        >
          <img
            v-if="item.icon && !iconFailed"
            :src="item.icon"
            alt=""
            @error="iconFailed = true"
          />
        </div>

        <div class="card__content">
          <div class="card__title">{{ item.title }}</div>
          <div v-if="item.body" class="card__body">{{ item.body }}</div>
          <div v-if="item.actions.length" class="card__actions">
            <button
              v-for="action in item.actions"
              :key="action.id"
              class="card__action"
              type="button"
              @click="handleAction(action)"
            >
              {{ action.label }}
            </button>
          </div>
        </div>

        <button class="card__close" type="button" aria-label="关闭通知" @click="handleUserClose">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"
               stroke-linecap="round">
            <path d="M18 6 6 18M6 6l12 12" />
          </svg>
        </button>
      </article>
    </Transition>
  </div>
</template>

<style scoped>
.stage {
  --card-max-width: 560px;

  /* 不留阴影 padding：原生窗口边框紧贴卡片，减少被窗口占掉的屏幕面积。 */
  width: max-content;
  max-width: var(--card-max-width);

  --card-bg: rgba(255, 255, 255, 0.97);
  --card-border: rgba(15, 23, 42, 0.1);
  --title-color: #151821;
  --body-color: #5b6472;
  --close-color: #687083;
  --close-hover-bg: rgba(15, 23, 42, 0.07);
  --close-hover-color: #111318;
  --action-color: #2f6fed;
  --action-bg: rgba(47, 111, 237, 0.08);
  --action-border: rgba(47, 111, 237, 0.22);
  --action-hover-color: #1d4fd0;
  --action-hover-bg: rgba(47, 111, 237, 0.16);
}

@media (prefers-color-scheme: dark) {
  .stage {
    --card-bg: rgba(24, 25, 30, 0.97);
    --card-border: rgba(255, 255, 255, 0.12);
    --title-color: #ffffff;
    --body-color: rgba(240, 243, 250, 0.74);
    --close-color: rgba(255, 255, 255, 0.52);
    --close-hover-bg: rgba(255, 255, 255, 0.1);
    --close-hover-color: #ffffff;
    --action-color: #9cc2ff;
    --action-bg: rgba(110, 168, 254, 0.14);
    --action-border: rgba(110, 168, 254, 0.28);
    --action-hover-color: #cfe1ff;
    --action-hover-bg: rgba(110, 168, 254, 0.24);
  }
}

.card {
  display: flex;
  align-items: center;
  gap: 11px;
  width: max-content;
  max-width: var(--card-max-width);
  min-height: 54px;
  padding: 8px 9px 8px 10px;
  color: var(--title-color);
  background: var(--card-bg);
  border: 1px solid var(--card-border);
  border-radius: 15px;
}

.card__icon {
  display: grid;
  flex: 0 0 34px;
  width: 34px;
  height: 34px;
  place-items: center;
  overflow: hidden;
  color: #ffffff;
  border-radius: 10px;
}

.card__icon--fallback {
  background: linear-gradient(135deg, #6ea8fe, #7c5cff);
}

.card__icon img {
  width: 34px;
  height: 34px;
  object-fit: contain;
}

.card__content {
  display: flex;
  min-width: 0;
  flex: 1 1 auto;
  flex-direction: column;
  align-items: flex-start;
  overflow: hidden;
  text-align: left;
}

.card__title,
.card__body {
  max-width: 100%;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.card__title {
  color: var(--title-color);
  font-size: 13px;
  font-weight: 650;
  line-height: 19px;
}

.card__body {
  margin-top: 2px;
  color: var(--body-color);
  font-size: 12.5px;
  font-weight: 400;
  line-height: 18px;
}

/* 告示卡片在右上角，宽度更窄：标题和正文允许换行，图标和关闭按钮靠上对齐。 */
.card--prompt {
  align-items: flex-start;
}

.card--prompt .card__title,
.card--prompt .card__body {
  white-space: normal;
  overflow-wrap: anywhere;
}

.card__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 7px;
}

.card__action {
  padding: 3px 11px;
  color: var(--action-color);
  font-size: 12px;
  font-weight: 550;
  line-height: 18px;
  background: var(--action-bg);
  border: 1px solid var(--action-border);
  border-radius: 999px;
  cursor: pointer;
  transition:
    color 140ms ease,
    background-color 140ms ease;
}

.card__action:hover {
  color: var(--action-hover-color);
  background: var(--action-hover-bg);
}

.card__close {
  display: grid;
  flex: 0 0 24px;
  width: 24px;
  height: 24px;
  padding: 0;
  place-items: center;
  color: var(--close-color);
  background: transparent;
  border: 0;
  border-radius: 8px;
  cursor: pointer;
  transition:
    color 140ms ease,
    background-color 140ms ease;
}

.card__close:hover {
  color: var(--close-hover-color);
  background: var(--close-hover-bg);
}

.card__close svg {
  width: 14px;
  height: 14px;
}

/* 卡片紧贴窗口边缘，进出场只做透明度变化，避免位移被窗口裁掉。 */
.toast-enter-active,
.toast-leave-active {
  transition: opacity 220ms ease;
}

.toast-enter-from,
.toast-leave-to {
  opacity: 0;
}
</style>
