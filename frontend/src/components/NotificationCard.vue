<script setup>
// 单条通知卡片：只负责展示和把点击冒泡给 App.vue，
// 桥接、状态和关闭计时都不在这里。
// 另外支持两种免按键的关闭方式：按住向上拖动，以及指针在窗口上向上滚滚轮。
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
  item: { type: Object, required: true },
})

const emit = defineEmits(['close', 'action', 'remove'])

const iconFailed = ref(false)
const dragging = ref(false)
const offsetY = ref(0)
const cardRef = ref(null)

// 上滑关闭的手感参数：拖过卡片高度的 35% 才算关闭，并限制在 24~72 像素之间。
const SWIPE_RATIO = 0.35
const SWIPE_MIN_DISTANCE = 24
const SWIPE_MAX_DISTANCE = 72
// 小于这个距离的抖动不算拖动，避免手一抖卡片就跟着动。
const SWIPE_START_DISTANCE = 3
const SWIPE_SNAP_MS = 160
const SWIPE_EXIT_MS = 120
// 滚轮停止滚动多久后回弹（毫秒）。
const WHEEL_IDLE_MS = 220

let pointerId = null
let startY = 0
let threshold = SWIPE_MIN_DISTANCE
let cardHeight = 0
let dragItem = null
let exitTimer = 0
let wheelTimer = 0
let animation = null

const cardStyle = computed(() => {
  if (offsetY.value <= 0) return {}
  return {
    transform: `translateY(${-offsetY.value}px)`,
    opacity: String(swipeOpacity(offsetY.value)),
  }
})

function swipeOpacity(distance) {
  return Math.max(0.4, 1 - distance / (threshold * 4))
}

// 按钮、链接等可点元素上按下不算拖动，否则会抢掉点击。
function isInteractive(target) {
  return (
    target instanceof Element &&
    Boolean(target.closest('button, a, input, textarea, select, [data-no-swipe]'))
  )
}

function stopListening() {
  window.removeEventListener('pointermove', onPointerMove)
  window.removeEventListener('pointerup', onPointerUp)
  window.removeEventListener('pointercancel', onPointerCancel)
}

function cancelAnimation() {
  if (animation) {
    animation.cancel()
    animation = null
  }
}

function clearWheelTimer() {
  if (wheelTimer) {
    clearTimeout(wheelTimer)
    wheelTimer = 0
  }
}

// 量一次卡片高度，算出“拖过多少算关闭”的阈值。
function measure() {
  const element = cardRef.value
  if (!element) return

  const rect = element.getBoundingClientRect()
  cardHeight = rect.height
  threshold = Math.min(
    SWIPE_MAX_DISTANCE,
    Math.max(SWIPE_MIN_DISTANCE, Math.round(rect.height * SWIPE_RATIO)),
  )
}

function resetSwipe() {
  if (exitTimer) {
    clearTimeout(exitTimer)
    exitTimer = 0
  }
  clearWheelTimer()
  cancelAnimation()
  stopListening()
  pointerId = null
  dragItem = null
  dragging.value = false
  offsetY.value = 0
}

function onPointerDown(event) {
  if (dragging.value || exitTimer) return
  if (event.pointerType === 'mouse' && event.button !== 0) return
  if (isInteractive(event.target)) return

  const element = event.currentTarget
  clearWheelTimer()
  measure()

  pointerId = event.pointerId
  startY = event.clientY
  dragItem = props.item
  dragging.value = true
  offsetY.value = 0

  // 指针滑出卡片后仍要收到移动和抬起事件；没有真实指针时捕获会失败，忽略即可。
  try {
    element.setPointerCapture(event.pointerId)
  } catch {
    /* 浏览器预览或自动化验证时可能没有可捕获的指针 */
  }

  window.addEventListener('pointermove', onPointerMove)
  window.addEventListener('pointerup', onPointerUp)
  window.addEventListener('pointercancel', onPointerCancel)

  // 阻止按下后的文字选中和拖拽图片。
  event.preventDefault()
}

function onPointerMove(event) {
  if (!dragging.value || event.pointerId !== pointerId) return

  const distance = startY - event.clientY
  // 只认向上滑，向下拖不动。
  offsetY.value = distance > SWIPE_START_DISTANCE ? distance : 0
}

function onPointerUp(event) {
  if (!dragging.value || event.pointerId !== pointerId) return

  stopListening()
  pointerId = null
  dragging.value = false

  const item = dragItem
  dragItem = null

  if (offsetY.value >= threshold) {
    slideOutAndClose(item)
  } else {
    snapBack()
  }
}

function onPointerCancel(event) {
  if (!dragging.value || event.pointerId !== pointerId) return

  stopListening()
  pointerId = null
  dragging.value = false
  snapBack()
}

function currentFrame() {
  return {
    transform: `translateY(${-offsetY.value}px)`,
    opacity: swipeOpacity(offsetY.value),
  }
}

function snapBack() {
  const element = cardRef.value
  const from = currentFrame()
  offsetY.value = 0
  dragItem = null

  if (!element?.animate) return
  cancelAnimation()
  animation = element.animate([from, { transform: 'translateY(0)', opacity: 1 }], {
    duration: SWIPE_SNAP_MS,
    easing: 'ease-out',
  })
}

function slideOutAndClose(item) {
  const element = cardRef.value

  const finish = () => {
    exitTimer = 0
    // 滑出期间新通知顶掉了这条卡片：不要把新通知关掉。
    if (props.item === item) emit('close')
  }

  if (!element?.animate) {
    finish()
    return
  }

  cancelAnimation()
  animation = element.animate(
    [currentFrame(), { transform: `translateY(${-(cardHeight + 24)}px)`, opacity: 0.2 }],
    { duration: SWIPE_EXIT_MS, easing: 'ease-out', fill: 'forwards' },
  )
  exitTimer = window.setTimeout(finish, SWIPE_EXIT_MS)
}

// 滚轮关闭：指针在窗口上向上滚，位移累加到阈值就关闭；向下滚可以把位移减回去。
// 鼠标滚轮一格约 100 像素，所以一格就能过阈值；触控板的小幅滚动需要多滚一点。
function onWheel(event) {
  if (dragging.value || exitTimer) return
  // 捏合缩放（ctrlKey）不参与，避免误关。
  if (event.ctrlKey) return

  measure()
  const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? cardHeight || 200 : 1
  const delta = event.deltaY * unit
  if (!delta) return

  event.preventDefault()
  clearWheelTimer()
  cancelAnimation()

  offsetY.value = Math.max(0, offsetY.value - delta)

  if (offsetY.value >= threshold) {
    slideOutAndClose(props.item)
    return
  }

  // 停止滚动后回弹。
  wheelTimer = window.setTimeout(() => {
    wheelTimer = 0
    if (!dragging.value && offsetY.value > 0) snapBack()
  }, WHEEL_IDLE_MS)
}

// 换了一条通知（或同一条更新了）就重新尝试加载图标，并放弃进行中的拖动。
watch(
  () => props.item,
  () => {
    iconFailed.value = false
    resetSwipe()
  },
)

onMounted(() => {
  // 监听在 window 上：指针只要在窗口范围内（不只是卡片本体）滚滚轮都能关闭。
  window.addEventListener('wheel', onWheel, { passive: false })
})

onBeforeUnmount(() => {
  window.removeEventListener('wheel', onWheel)
  resetSwipe()
})
</script>

<template>
  <article
    ref="cardRef"
    class="card"
    :class="{ 'card--prompt': item.prompt, 'card--dragging': dragging }"
    :style="cardStyle"
    role="status"
    aria-live="polite"
    :title="`${item.appName}\n${item.title}${item.body ? `\n${item.body}` : ''}`"
    @pointerdown="onPointerDown"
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
        draggable="false"
        @error="iconFailed = true"
      />
    </div>

    <div class="card__content">
      <div class="card__title-row">
        <div class="card__title">{{ item.title }}</div>
        <span v-if="item.timestamp && !item.prompt" class="card__time">{{ item.timestamp }}</span>
      </div>
      <div v-if="item.body" class="card__body">{{ item.body }}</div>
      <div v-if="item.actions.length" class="card__actions">
        <button
          v-for="action in item.actions"
          :key="action.id"
          class="card__action"
          type="button"
          @click="emit('action', action)"
        >
          {{ action.label }}
        </button>
      </div>
    </div>

    <div class="card__buttons">
      <button
        v-if="item.canRemove"
        class="card__button card__button--remove"
        type="button"
        aria-label="隐藏并从通知中心删除"
        title="隐藏并从通知中心删除"
        @click="emit('remove')"
      >
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
             stroke-linecap="round" stroke-linejoin="round">
          <path d="M4 7h16" />
          <path d="M9 7V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2" />
          <path d="M6 7l1 12a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1l1-12" />
          <path d="M10 11v6M14 11v6" />
        </svg>
      </button>
      <button
        class="card__button"
        type="button"
        aria-label="仅隐藏通知"
        title="仅隐藏通知（也可以在卡片上向上滑动，或向上滚滚轮）"
        @click="emit('close')"
      >
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"
             stroke-linecap="round">
          <path d="M18 6 6 18M6 6l12 12" />
        </svg>
      </button>
    </div>
  </article>
</template>

<style scoped>
.card {
  display: flex;
  align-items: center;
  gap: 11px;
  width: max-content;
  max-width: var(--card-max-width, 560px);
  min-height: 54px;
  padding: 8px 9px 8px 10px;
  color: var(--title-color);
  background: var(--card-bg);
  border: 1px solid var(--card-border);
  border-radius: 15px;
  /* 卡片可以上滑关闭：给出可拖动的光标，并禁用触屏默认手势。 */
  cursor: grab;
  touch-action: none;
}

.card--dragging {
  cursor: grabbing;
  user-select: none;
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

.card__title-row {
  display: flex;
  align-items: baseline;
  gap: 8px;
  max-width: 100%;
  min-width: 0;
}

.card__title {
  min-width: 0;
  overflow: hidden;
  color: var(--title-color);
  font-size: 13px;
  font-weight: 650;
  line-height: 19px;
  white-space: nowrap;
  text-overflow: ellipsis;
}

/* 通知到达时间：跟在标题右侧，不抢正文的位置。 */
.card__time {
  flex: 0 0 auto;
  color: var(--time-color);
  font-size: 11.5px;
  font-weight: 400;
  line-height: 19px;
  white-space: nowrap;
}

.card__body {
  max-width: 100%;
  margin-top: 2px;
  overflow: hidden;
  color: var(--body-color);
  font-size: 12.5px;
  font-weight: 400;
  line-height: 18px;
  white-space: nowrap;
  text-overflow: ellipsis;
}

/* 告示卡片在右上角，宽度更窄：标题和正文允许换行，图标和按钮靠上对齐。 */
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

/* 右侧两个按钮：× 只隐藏横幅，🗑 隐藏并从通知中心删除。 */
.card__buttons {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 2px;
}

.card__button {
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

.card__button:hover {
  color: var(--close-hover-color);
  background: var(--close-hover-bg);
}

.card__button--remove:hover {
  color: var(--remove-hover-color);
  background: var(--remove-hover-bg);
}

.card__button svg {
  width: 14px;
  height: 14px;
}
</style>
