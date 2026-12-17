<script setup lang="ts">
import { computed } from 'vue'
import type { Box, Detection, DisplaySettings } from '../types'
import { annotationVisible, annotationText } from '../lib'
const props = defineProps<{ detections: Detection[]; display?: DisplaySettings }>()
// 类别总开关同时关闭框、文字、ID、置信度及区域填充。
const visible = computed(() => props.detections.filter(d => props.display?.enabled !== false && (!d.className || props.display?.classes[d.className]?.enabled !== false)))
function show(d: Detection, part: 'labels' | 'boxes' | 'ids' | 'confidence' | 'fills') { return annotationVisible(props.display, d.className, part) }
function boxStyle(box: Box) {
  return { left: box[0]*100+'%', top: box[1]*100+'%', width:(box[2]-box[0])*100+'%', height:(box[3]-box[1])*100+'%' }
}
</script>
<template>
  <template v-for="detection in visible" :key="detection.id">
    <template v-if="detection.type === 'polygon' && detection.points">
      <svg class="danger-polygon-overlay" viewBox="0 0 100 100" preserveAspectRatio="none"><polygon v-if="show(detection,'boxes') || show(detection,'fills')" :points="detection.points.map(p=>p.map(v=>v*100).join(',')).join(' ')" :stroke="show(detection,'boxes') ? detection.color || '#eab308' : 'none'" :fill="show(detection,'fills') ? detection.color || '#eab308' : 'none'" fill-opacity=".12" :stroke-width="display?.lineWidth ?? 1.5" vector-effect="non-scaling-stroke" /></svg>
      <span v-if="detection.label && show(detection,'labels')" class="danger-zone-label"
            :class="{ 'speed-limit': detection.className === 'speed_zone' }"
            :style="{ left: detection.bbox[0]*100+'%', top: detection.bbox[1]*100+'%',
                      color: detection.className === 'speed_zone' ? undefined : detection.color || '#eab308' }">{{detection.label}}</span>
    </template>
    <div v-else class="detection-box" :class="{'speed-mark':detection.className==='speed_vehicle'||detection.className==='overspeed_vehicle', 'align-right':detection.bbox[0]>.62,warning:detection.warning, info:detection.level==='info', 'hide-box':!show(detection,'boxes')}" :style="{...boxStyle(detection.bbox), ...(detection.color ? {'--annotation-color':detection.color, '--annotation-ink':['#ffff00','#c8c8c8'].includes(detection.color.toLowerCase()) ? '#202020' : '#fff'} : {}), borderWidth:(display?.lineWidth ?? 1.5)+'px'}">
      <span v-if="show(detection,'labels') || show(detection,'confidence')" class="detection-label"><template v-if="show(detection,'labels')">{{annotationText(detection.label, detection.targetId)}}</template><b v-if="show(detection,'confidence')"> {{Math.round(detection.confidence*100)}}%</b></span>
      <span v-if="detection.targetId && show(detection,'ids')" class="detection-id">ID {{detection.targetId}}</span><i v-if="show(detection,'boxes')"></i>
    </div>
  </template>
</template>
<style scoped>
.danger-zone-label.speed-limit {
  background: #102a56;
  color: #fff;
  font-weight: 600;
  padding: 3px 6px;
  border-radius: 3px;
  white-space: nowrap;
}
.detection-box.speed-mark .detection-label {
  background: #111827;
  color: var(--annotation-color);
  font-size: clamp(11px, 1.05vw, 17px);
  line-height: 1.3;
  height: auto;
  padding: 2px 5px;
  top: auto;
  bottom: 100%;
}
.speed-mark.align-right .detection-label { left: auto; right: 0; }
</style>
