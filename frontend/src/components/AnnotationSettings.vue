<script setup lang="ts">
import { computed } from 'vue'
import type { DisplaySettings } from '../types'
import { annotationOptions, normalizeDisplaySettings } from '../lib'
const props = defineProps<{ modelValue: DisplaySettings; incrementIds?: string[]; classNames?: string[]; sceneOptions?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: DisplaySettings] }>()
const settings = computed(() => normalizeDisplaySettings(props.modelValue))
const options = computed(() => annotationOptions(props.incrementIds, props.classNames))
const classes = computed(() => options.value.filter(item => item.key !== 'compliant_attire'))
const showCompliantOption = computed(() => options.value.some(item => item.key === 'compliant_attire'))
function updateCompliantBox(checked: boolean) {
  const next = normalizeDisplaySettings(settings.value)
  next.classes.compliant_attire = { enabled: true, labels: false, boxes: checked }
  emit('update:modelValue', next)
}

const switches = [
  {key:'labels', name:'文字标签'}, {key:'boxes', name:'检测框 / 区域边界'},
  {key:'confidence', name:'置信度'}, {key:'ids', name:'人员 / 目标 ID'}, {key:'fills', name:'危险区填充'},
] as const
function update(key: string, value: boolean | number) { emit('update:modelValue', {...settings.value, [key]:value}) }
function updateClass(key: string, part: 'enabled' | 'labels' | 'boxes', value: boolean) {
  const next = normalizeDisplaySettings(settings.value)
  next.classes[key] = {...(next.classes[key] || {labels:true, boxes:true}), [part]:value}
  emit('update:modelValue', next)
}
</script>
<template>
  <div class="annotation-settings">
    <label class="annotation-master"><input type="checkbox" :checked="settings.enabled" @change="update('enabled', ($event.target as HTMLInputElement).checked)" />显示画面标记</label>
    <div class="overlay-switches">
      <label v-if="showCompliantOption">
        <input type="checkbox" :checked="settings.classes.compliant_attire?.enabled !== false && settings.classes.compliant_attire?.boxes !== false" @change="updateCompliantBox(($event.target as HTMLInputElement).checked)" />
        规范着装人员绿框
      </label>
      <label v-for="item in switches" :key="item.key"><input type="checkbox" :checked="settings[item.key]" @change="update(item.key, ($event.target as HTMLInputElement).checked)" />{{item.name}}</label>
      <template v-if="sceneOptions"><label><input type="checkbox" :checked="settings.roi" @change="update('roi', ($event.target as HTMLInputElement).checked)" />ROI 提示</label><label><input type="checkbox" :checked="settings.frameInfo" @change="update('frameInfo', ($event.target as HTMLInputElement).checked)" />画面状态 / 帧信息</label></template>
    </div>
    <label class="annotation-line-width">边框粗细 <output>{{settings.lineWidth.toFixed(1)}} px</output><input aria-label="标记边框粗细" type="range" min="0.5" max="8" step="0.5" :value="settings.lineWidth" @input="update('lineWidth', Number(($event.target as HTMLInputElement).value))" /></label>
    <details v-if="classes.length" class="annotation-class-options" open><summary>按类别分别设置</summary>
      <table class="overlay-table"><thead><tr><th>类别</th><th>显示</th><th>文字</th><th>框</th></tr></thead><tbody>
        <tr v-for="item in classes" :key="item.key"><td>{{item.name}}</td><td><input type="checkbox" :aria-label="item.name+'显示'" :checked="settings.classes[item.key]?.enabled !== false" @change="updateClass(item.key, 'enabled', ($event.target as HTMLInputElement).checked)" /></td><td><input type="checkbox" :aria-label="item.name+'标签'" :checked="settings.classes[item.key]?.labels !== false" @change="updateClass(item.key, 'labels', ($event.target as HTMLInputElement).checked)" /></td><td><input type="checkbox" :aria-label="item.name+'检测框'" :checked="settings.classes[item.key]?.boxes !== false" @change="updateClass(item.key, 'boxes', ($event.target as HTMLInputElement).checked)" /></td></tr>
      </tbody></table>
    </details>
  </div>
</template>
