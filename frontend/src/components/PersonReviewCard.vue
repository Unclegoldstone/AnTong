<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { reviewOptions, reviewChanged, reviewState, toggleReview } from '../attireReview'
import type { Annotation, PersonReview, ReviewLabel } from '../types'

const props = defineProps<{
  index: number
  image: string
  box: Annotation
  review?: PersonReview | null
  busy: boolean
  saving: boolean
  message?: string
}>()
const emit = defineEmits<{ save: [labels: ReviewLabel[]] }>()
const labels = ref<ReviewLabel[]>([])
const changed = computed(() => reviewChanged(labels.value, props.review))
const state = computed(() => reviewState(props.review))
const status = { pending: '待复核', compliant: '复核合规', violation: '确认违规' }
const initial = computed(() => {
  const attributes = props.box.attributes
  const missing = []
  if (attributes?.helmet === false) missing.push('未佩戴安全帽')
  if (attributes?.vest === false) missing.push('未穿安全服')
  return missing.join('、') || props.box.label || '疑似违规'
})

// 同帧其他人员保存后保留当前草稿。本人复核版本变化时，以服务端最新结论为准。
watch(() => props.review?.revision, () => {
  labels.value = [...(props.review?.labels ?? [])]
}, { immediate: true })
</script>

<template>
  <article class="person-review" :aria-label="'人员 ' + (index + 1) + ' 着装复核'">
    <a :href="image" target="_blank" rel="noreferrer" :class="state">
      <img :src="image" :alt="'查看人员截图 ' + (index + 1)" loading="lazy" />
      <b>{{ index + 1 }}</b>
      <span role="status">{{ status[state] }}</span>
    </a>
    <div class="algorithm">算法初筛　{{ initial }}</div>
    <div class="choices" role="group" :aria-label="'人员 ' + (index + 1) + ' 复核选项'">
      <label v-for="option in reviewOptions" :key="option.key"
             :class="{ green: option.key === 'compliant', checked: labels.includes(option.key) }">
        <input type="checkbox" :checked="labels.includes(option.key)" :disabled="busy"
               @change="labels = toggleReview(labels, option.key)" />
        {{ option.text }}
      </label>
    </div>
    <button type="button" class="primary-button" :disabled="!labels.length || !changed || busy"
            @click="emit('save', labels)">
      {{ saving ? '正在保存…' : !review ? '保存复核' : changed ? '保存修改' : '已保存' }}
    </button>
    <p v-if="message" role="alert">{{ message }}</p>
  </article>
</template>

<style scoped>
.person-review { display:flex; flex-direction:column; gap:7px; padding:8px; border:1px solid var(--border); border-radius:8px; font-size:12px }
.person-review a { position:relative; display:block; height:clamp(102px,14vh,175px); background:#f4f3f5; border-radius:5px; overflow:hidden; --badge:#ab2634 }
.person-review a.compliant { --badge:#147547 }
.person-review a.pending { --badge:#995500 }
.person-review img { width:100%; height:100%; object-fit:contain; display:block }
.person-review a b, .person-review a span { position:absolute; top:6px; padding:3px 6px; border-radius:4px; background:var(--badge); color:white; font-size:11px }
.person-review a b { left:6px }
.person-review a span { right:6px }
.algorithm { font-size:11px; color:#665e66; overflow-wrap:anywhere; line-height:16px }
.choices { display:flex; gap:4px; flex-wrap:wrap; margin-top:auto }
.choices label { display:flex; align-items:center; justify-content:center; gap:4px; flex:auto; padding:5px 3px; border:1px solid #e0dce0; border-radius:5px; cursor:pointer; white-space:nowrap; --tone:var(--wine) }
.choices .green { --tone:#147547 }
.choices .checked { border-color:var(--tone); color:var(--tone); background:var(--wine-light) }
.choices .green.checked { background:#eaf8ef }
.choices input[type=checkbox] { margin:0; padding:0; height:13px; width:13px; cursor:pointer; accent-color:var(--tone) }
.person-review button { height:29px; width:100% }
.person-review button:disabled { color:#756970; background:#f6f4f6; border-color:#ede7ea; opacity:1 }
.person-review p[role=alert] { color:#9a192e; line-height:1.55; overflow-wrap:anywhere }
</style>
