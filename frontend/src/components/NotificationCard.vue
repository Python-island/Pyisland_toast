<script setup>
// 单条通知卡片：只负责展示和把点击冒泡给 App.vue，
// 桥接、状态和关闭计时都不在这里。
import { ref, watch } from 'vue'

const props = defineProps({
  item: { type: Object, required: true },
})

const emit = defineEmits(['close', 'action', 'remove'])

const iconFailed = ref(false)

// 换了一条通知（或同一条更新了）就重新尝试加载图标。
watch(
  () => props.item,
  () => {
    iconFailed.value = false
  },
)
</script>

<template>
  <article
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
        title="仅隐藏通知"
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
