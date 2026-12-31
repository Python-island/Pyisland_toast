<script setup>
// 根组件：只负责桥接、当前通知的状态和关闭计时。
// 卡片外观在 components/NotificationCard.vue，
// 尺寸上报在 composables/useCardSize.js，配色与动画在 styles/theme.css。
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { connectBridge } from './bridge.js'
import NotificationCard from './components/NotificationCard.vue'
import { useCardSize } from './composables/useCardSize.js'

// 没有应用图标时用 Pyisland 自己的图标（public/img 会被原样拷进 dist）。
const DEFAULT_ICON = 'img/PyislandLogo.png'
const CLOSE_ACTION_ID = 'close'
const REMOVE_ACTION_ID = 'remove'
const DEFAULT_MAX_WIDTH = 560
const EXIT_ANIMATION_MS = 220

const stageRef = ref(null)
const item = ref(null)
const visible = ref(false)

// 告示卡片由 Python 传 maxWidth（右上角窗口要窄一些），普通通知用默认宽度。
const stageStyle = computed(() => {
  const width = item.value?.maxWidth || DEFAULT_MAX_WIDTH
  return { '--card-max-width': `${width}px` }
})

let bridge = null
let closeTimer = 0

// 只有在显示通知时才把尺寸报给 Python，避免窗口被改成 0 尺寸。
const { scheduleReport } = useCardSize(stageRef, (width, height) => {
  if (!bridge?.report_size || !item.value || !visible.value) return
  bridge.report_size(width, height)
})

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

function handleRemove() {
  if (!visible.value || !item.value) return

  // 先告诉 Python 要删系统通知（此时窗口里还是这条通知），再照常隐藏横幅。
  bridge?.user_action?.(item.value.id || '', REMOVE_ACTION_ID)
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
    timestamp: data.timestamp || '',
    actions: normalizeActions(data.actions),
    prompt: Boolean(data.prompt),
    maxWidth: Number(data.maxWidth) || 0,
    canRemove: Boolean(data.canRemove),
  }
  visible.value = true

  await nextTick()
  scheduleReport()
}

function previewPayload() {
  const params = new URLSearchParams(window.location.search)
  if (params.get('prompt') === '1') {
    return {
      appName: 'Pyisland Toast',
      title: '检测到微信弹窗次数过多',
      body: '是否要设为短时间不弹出？',
      prompt: true,
      maxWidth: 340,
      sticky: true,
      actions: [
        { id: 'mute:5', label: '5分钟' },
        { id: 'mute:30', label: '半小时' },
        { id: 'mute:60', label: '一小时' },
      ],
    }
  }

  return {
    appName: '浏览器预览',
    title: 'Pyisland Toast',
    body: '这是一条紧凑长条通知，超出宽度的正文会以省略号截断。',
    timestamp: '09:30',
    canRemove: true,
  }
}

onMounted(async () => {
  await nextTick()

  bridge = await connectBridge()

  if (bridge) {
    bridge.presentRequested?.connect(handlePresent)
    bridge.dismissRequested?.connect(handlePythonDismiss)
    bridge.frontend_ready?.()
  } else {
    // 普通浏览器预览：不连接 Python，仅用于调整样式。
    // 加 ?prompt=1 可以预览右上角的告示卡片。
    await handlePresent(previewPayload())
  }

  scheduleReport()
})

onBeforeUnmount(() => {
  clearCloseTimer()
})
</script>

<template>
  <div ref="stageRef" class="stage" :style="stageStyle">
    <Transition name="toast">
      <NotificationCard
        v-if="item && visible"
        :item="item"
        @close="handleUserClose"
        @action="handleAction"
        @remove="handleRemove"
      />
    </Transition>
  </div>
</template>

<style scoped>
.stage {
  --card-max-width: 560px;

  /* 不留阴影 padding：原生窗口边框紧贴卡片，减少被窗口占掉的屏幕面积。 */
  width: max-content;
  max-width: var(--card-max-width);
}
</style>
