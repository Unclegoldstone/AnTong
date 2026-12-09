<script setup lang="ts">
import { computed } from 'vue'
import DetectionOverlay from './DetectionOverlay.vue'
import type { Detection, DisplaySettings, IncrementSnapshot } from '../types'
const props = defineProps<{ snapshot: IncrementSnapshot; display?: DisplaySettings }>()
// B、D复用同一标记组件与颜色规则，快照仅缩小文字，不独立定义颜色。
const detections = computed<Detection[]>(() => props.snapshot.output.annotations.map(a => ({
  id: a.id, points: a.points, type: a.type, label: a.label, confidence: a.confidence, bbox: a.coordinates,
  className: a.class_name, targetId: a.target_id, color: a.color,
  level: a.level, warning: a.level === 'warning',
})))
</script>
<template>
  <div class="snapshot-image" :style="{ aspectRatio: snapshot.width / snapshot.height }">
    <img :src="snapshot.image" :draggable="false" alt="带检测标记的最近采样快照" />
    <DetectionOverlay :detections="detections" :display="display" />
  </div>
</template>
