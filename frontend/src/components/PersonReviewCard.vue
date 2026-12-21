<script setup lang="ts">
import { computed } from 'vue'
import { reviewOptions, reviewState } from '../attireReview'
import type { Annotation, PersonReview, ReviewLabel } from '../types'

const props = defineProps<{
  index: number
  image: string
  box: Annotation
  review?: PersonReview | null
  busy: boolean
  draft?: ReviewLabel[]
  message?: string
}>()
const emit = defineEmits<{ choose: [key: ReviewLabel] }>()
const labels = computed(() => props.draft ?? props.review?.labels ?? [])
const state = computed(() => reviewState(props.review))
const status = { pending: '待复核', compliant: '复核合规', violation: '确认违规' }
const initial = computed(() => {
  const attributes = props.box.attributes
  const missing = []
  if (attributes?.helmet === false) missing.push('未佩戴安全帽')
  if (attributes?.vest === false) missing.push('未穿安全服')
  return missing.join('、') || props.box.label || '疑似违规'
})
</script>

<template>
  <article class="person-review" :aria-label="'人员 ' + (index + 1) + ' 着装复核'">
    <a :href="image" target="_blank" rel="noreferrer" :class="state">
      <img :src="image" :alt="'查看人员截图 ' + (index + 1)" loading="lazy" />
      <b>{{ index + 1 }}</b>
      <span role="status">{{ draft ? '保存中…' : status[state] }}</span>
    </a>
    <div class="algorithm">算法初筛　{{ initial }}</div>
    <div class="choices" role="group" :aria-label="'人员 ' + (index + 1) + ' 复核选项'">
      <label v-for="option in reviewOptions" :key="option.key"
             :class="{ green: option.key === 'compliant', checked: labels.includes(option.key) }">
        <input type="checkbox" :checked="labels.includes(option.key)" :disabled="busy || (labels.length === 1 && labels[0] === option.key)"
               @change="emit('choose', option.key)" />
        {{ option.text }}
      </label>
    </div>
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
.choices label:has(input:disabled), .choices input:disabled { cursor:default }
.person-review p[role=alert] { color:#9a192e; line-height:1.55; overflow-wrap:anywhere }
</style>
