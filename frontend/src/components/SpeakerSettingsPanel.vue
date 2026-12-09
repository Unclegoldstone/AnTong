<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { api } from '../api'
import { speakerIssue, speakerStatusLabels } from '../speakers'
import type { SpeakerCatalog, SpeakerJob, SpeakerSettings } from '../types'

const props = defineProps<{ modelValue: SpeakerSettings; baseUrl: string; real: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: SpeakerSettings] }>()
const catalog = ref<SpeakerCatalog>()
const loading = ref(false)
const testing = ref(false)
const error = ref('')
const job = ref<SpeakerJob>()
const testText = ref('喇叭测试，请注意施工安全。')
const selected = computed(() => catalog.value?.devices.find(d => d.id === props.modelValue.device_id))
let epoch = 0
let timer: ReturnType<typeof setTimeout> | undefined
function update(patch: Partial<SpeakerSettings>) { emit('update:modelValue', { ...props.modelValue, ...patch }) }
async function refresh() {
  const version = ++epoch
  clearTimeout(timer)
  testing.value = false
  job.value = undefined
  error.value = ''
  if (!props.real) { catalog.value = undefined; return }
  loading.value = true
  try {
    const result = await api.speakers(props.baseUrl)
    if (version === epoch) catalog.value = result
  } catch (exc) {
    if (version === epoch) { catalog.value = undefined; error.value = exc instanceof Error ? exc.message : '无法检测服务器扬声器' }
  } finally { if (version === epoch) loading.value = false }
}
async function test() {
  const issue = speakerIssue(props.modelValue)
  if (issue) { error.value = issue; return }
  if (!testText.value.trim()) { error.value = '请输入试播内容'; return }
  const version = epoch
  const base = props.baseUrl
  testing.value = true
  error.value = ''
  try {
    const result = await api.testSpeaker(base, props.modelValue, testText.value)
    if (version !== epoch) return
    job.value = result
    const poll = async () => {
      if (version !== epoch || !job.value?.id) return
      try {
        const value = await api.speakerJob(base, job.value.id)
        if (version !== epoch) return
        job.value = value
        if (['queued', 'speaking'].includes(value.status)) timer = setTimeout(() => { void poll() }, 700)
        else testing.value = false
      } catch (exc) {
        if (version === epoch) { error.value = exc instanceof Error ? exc.message : '播报状态查询失败'; testing.value = false }
      }
    }
    timer = setTimeout(() => { void poll() }, 500)
  } catch (exc) {
    if (version === epoch) { error.value = exc instanceof Error ? exc.message : '试播失败'; testing.value = false }
  }
}
watch(() => [props.baseUrl, props.real], () => { void refresh() }, { immediate: true })
onUnmounted(() => { epoch++; clearTimeout(timer) })
</script>

<template>
  <fieldset class="speaker-settings">
    <legend>扬声器播报</legend>
    <label class="loop-option"><input type="checkbox" :checked="modelValue.enabled" :disabled="!real" @change="update({enabled: ($event.target as HTMLInputElement).checked})" />发现违规时向指定扬声器播报</label>
    <p class="modal-hint">使用后端服务器上的设备；同一喇叭依次播放，不同喇叭独立播放。保存后，下次开始分析生效。</p>
    <p v-if="!real" class="modal-hint">请连接真实后端后配置扬声器，演示模式不播放。</p>
    <template v-if="real">
      <div class="speaker-device-row"><label class="modal-label" for="speaker-device">输出设备</label><button type="button" class="text-button" :disabled="loading || testing" @click="refresh">{{ loading ? '正在检测…' : '刷新设备' }}</button></div>
      <select id="speaker-device" :value="modelValue.device_id || ''" :disabled="!modelValue.enabled || loading || testing" @change="update({device_id: ($event.target as HTMLSelectElement).value || null})">
        <option value="">请选择服务器扬声器</option>
        <option v-if="modelValue.device_id && !selected" :value="modelValue.device_id">原设备暂不可用，请刷新或重新选择</option>
        <option v-for="device in catalog?.devices || []" :key="device.id" :value="device.id">{{ device.name }}</option>
      </select>
      <p v-if="catalog && !catalog.devices.length" class="modal-hint">未发现音频输出，请检查服务器上的 USB 连接与驱动。</p>
      <template v-if="modelValue.enabled">
        <label class="modal-label" for="speaker-volume">播报音量：{{ modelValue.volume }}%</label>
        <input id="speaker-volume" type="range" min="0" max="100" step="1" :value="modelValue.volume" @input="update({volume: Number(($event.target as HTMLInputElement).value)})" />
        <label class="modal-label" for="speaker-helmet">未戴安全帽</label><input id="speaker-helmet" :value="modelValue.helmet_text" maxlength="300" required @input="update({helmet_text: ($event.target as HTMLInputElement).value})" />
        <label class="modal-label" for="speaker-vest">未穿安全服／反光衣</label><input id="speaker-vest" :value="modelValue.vest_text" maxlength="300" required @input="update({vest_text: ($event.target as HTMLInputElement).value})" />
        <details><summary>明火与烟雾播报文字</summary><label class="modal-label" for="speaker-fire">明火确认报警</label><input id="speaker-fire" :value="modelValue.fire_text" maxlength="300" required @input="update({fire_text: ($event.target as HTMLInputElement).value})" /><label class="modal-label" for="speaker-smoke">烟雾确认报警</label><input id="speaker-smoke" :value="modelValue.smoke_text" maxlength="300" required @input="update({smoke_text: ($event.target as HTMLInputElement).value})" /></details>
        <label class="modal-label" for="speaker-intrusion">危险区入侵确认报警</label><input id="speaker-intrusion" :value="modelValue.intrusion_text" maxlength="300" required @input="update({intrusion_text: ($event.target as HTMLInputElement).value})" />
        <p class="modal-hint">增量1仅在实际采样发现违规时提醒；增量2、增量3仅在新确认报警时提醒。不依赖保存快照开关，导出视频不播报。</p>
        <label class="modal-label" for="speaker-test-text">试播内容</label><input id="speaker-test-text" v-model="testText" maxlength="300" />
        <button type="button" class="secondary-button speaker-test-button" :disabled="!selected || loading || testing" @click="test">{{ testing ? '正在试播…' : '向所选扬声器试播' }}</button>
        <p v-if="job" class="modal-hint" role="status">{{ speakerStatusLabels[job.status] }}{{ job.error ? '：' + job.error : '' }}<span v-if="job.status === 'completed'">，请现场确认声音。</span></p>
      </template>
      <p v-if="error" class="speaker-error" role="alert">{{ error }}</p>
    </template>
  </fieldset>
</template>
