<script setup>
// 扁平开关：只有一个轨道和一个滑块，状态完全由 modelValue 决定。
const props = defineProps({
  modelValue: { type: Boolean, required: true },
  label: { type: String, default: '' },
})

const emit = defineEmits(['update:modelValue'])

function toggle() {
  emit('update:modelValue', !props.modelValue)
}
</script>

<template>
  <button
    class="switch"
    type="button"
    role="switch"
    :class="{ 'switch--on': modelValue }"
    :aria-checked="modelValue ? 'true' : 'false'"
    :aria-label="label"
    @click="toggle"
  >
    <span class="switch__thumb" />
  </button>
</template>

<style scoped>
.switch {
  position: relative;
  flex: 0 0 auto;
  width: 40px;
  height: 22px;
  padding: 0;
  border: 0;
  border-radius: 999px;
  background: var(--switch-off);
  cursor: pointer;
  transition: background 160ms ease;
}

.switch--on {
  background: var(--action-color);
}

.switch__thumb {
  position: absolute;
  top: 2px;
  left: 2px;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: var(--switch-thumb);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.22);
  transition: transform 160ms ease;
}

.switch--on .switch__thumb {
  transform: translateX(18px);
}

.switch:focus-visible {
  outline: 2px solid var(--action-border);
  outline-offset: 2px;
}
</style>
