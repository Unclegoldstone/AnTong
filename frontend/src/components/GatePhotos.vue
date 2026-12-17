<script setup lang="ts">
import { ref } from 'vue'
import { ArrowDownToLine, Expand } from 'lucide-vue-next'
import { api } from '../api'
import type { PassagePhotos, GatePhoto } from '../types'

defineProps<{ baseUrl:string; recordId:string; photos:PassagePhotos }>()
const gates = ['entry','exit'] as const
const labels = { entry:'入口', exit:'出口' }
const failed = ref({ entry:false, exit:false })
const unavailable = { disabled:'仅记录数据', expired:'已清理', missing:'未取得过线画面', failed:'保存失败' }
function time(photo: GatePhoto) {
  const value = photo.timestamp?.value?.replace('T',' ').slice(0,23)
  const position = photo.video_seconds != null ? '视频 ' + photo.video_seconds.toFixed(3) + ' s' : ''
  return [value, position].filter(Boolean).join(' · ')
}
</script>

<template>
  <div class="gate-photos">
    <figure v-for="gate in gates" :key="gate">
      <figcaption>
        <strong>{{ labels[gate] }}</strong>
        <span>{{ time(photos[gate]) }}</span>
        <a v-if="photos[gate].status === 'saved' && !failed[gate]"
           :href="api.passageImage(baseUrl,recordId,true,gate)" :aria-label="'下载'+labels[gate]+'照片'">
          <ArrowDownToLine :size="14"/>下载
        </a>
      </figcaption>
      <div v-if="photos[gate].status !== 'saved'" class="empty">{{ unavailable[photos[gate].status] }}</div>
      <div v-else-if="failed[gate]" class="empty" role="alert">照片不存在或已清理</div>
      <a v-else class="frame" :href="api.passageImage(baseUrl,recordId,false,gate)" target="_blank" rel="noreferrer"
         :aria-label="'查看'+labels[gate]+'原图'">
        <img :src="api.passageImage(baseUrl,recordId,false,gate)" :alt="labels[gate]+'抓拍'" @error="failed[gate]=true"/>
        <Expand :size="18"/>
      </a>
    </figure>
  </div>
</template>

<style scoped>
.gate-photos { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:14px; margin:8px 0 }
figure { min-width:0; margin:0; border:1px solid #e8e3e6; border-radius:8px; overflow:hidden }
figcaption { display:flex; align-items:center; gap:8px; padding:10px; font-size:12px; min-height:44px }
strong { color:#462b36; white-space:nowrap; font-size:14px }
span { color:#746773; font-variant-numeric:tabular-nums; line-height:1.5 }
figcaption a { margin-left:auto; display:inline-flex; align-items:center; gap:4px; color:var(--wine); white-space:nowrap; text-decoration:none }
.frame,.empty { display:grid; place-items:center; aspect-ratio:16/9; position:relative; background:#19191c; color:white }
.frame img { position:absolute; inset:0; width:100%; height:100%; object-fit:contain }
.frame svg { position:absolute; top:10px; right:10px; filter:drop-shadow(0 0 3px #000) }
.empty { background:#f7f4f6; color:#786a71; font-size:13px }
@media(max-width:900px) { .gate-photos { grid-template-columns:1fr } }
</style>
