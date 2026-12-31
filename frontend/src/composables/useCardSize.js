import { nextTick, onBeforeUnmount, onMounted } from 'vue'

/**
 * 观察舞台尺寸并上报给 Python：原生窗口要按内容实际大小调整。
 *
 * @param {import('vue').Ref<HTMLElement|null>} stageRef 舞台元素
 * @param {(width: number, height: number) => void} report 上报回调；不满足条件时由回调自己决定不报
 * @returns {{ scheduleReport: () => void, measureNow: () => void }}
 */
export function useCardSize(stageRef, report) {
  let observer = null
  let frame = 0

  function measureNow() {
    frame = 0
    const stage = stageRef.value
    if (!stage) return

    const width = stage.offsetWidth
    const height = stage.offsetHeight
    if (width <= 0 || height <= 0) return

    report(width, height)
  }

  // 一帧内只报一次：ResizeObserver 可能连续触发多次。
  function scheduleReport() {
    if (frame) cancelAnimationFrame(frame)
    frame = requestAnimationFrame(measureNow)
  }

  onMounted(async () => {
    await nextTick()

    if (stageRef.value && 'ResizeObserver' in window) {
      observer = new ResizeObserver(scheduleReport)
      observer.observe(stageRef.value)
    }

    scheduleReport()
  })

  onBeforeUnmount(() => {
    if (frame) cancelAnimationFrame(frame)
    observer?.disconnect()
  })

  return { scheduleReport, measureNow }
}
