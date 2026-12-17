<script setup lang="ts">
import { ref } from 'vue'
import { Settings2, X } from 'lucide-vue-next'
const props = defineProps<{ baseUrl: string; real: boolean; runningCount: number }>()
const dialog = ref<HTMLDialogElement>()
const directory = ref('')
const datasetDirectory = ref('')
const busy = ref(false)
const error = ref('')
const saved = ref(false)
async function request(method: string, body?: object) {
  const response = await fetch(props.baseUrl.replace(/\/$/, '') + '/api/v1/configuration/settings', {
    method, headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(15000),
  })
  const value = await response.json()
  if (!response.ok) throw Error(typeof value.detail === 'string' ? value.detail : '设置读取或保存失败')
  directory.value = value.evidence_directory
  datasetDirectory.value = value.dataset_directory || ''
  if (!datasetDirectory.value) throw Error('后端未返回训练数据目录，请检查后端版本并重启服务')
}
async function open() {
  error.value = ''; saved.value = false; directory.value = ''; datasetDirectory.value = ''; dialog.value?.showModal()
  if (!props.real) { error.value = '请先连接真实后端'; return }
  busy.value = true
  try { await request('GET') }
  catch (e) { error.value = e instanceof Error ? e.message : '读取失败' }
  finally { busy.value = false }
}
async function save() {
  busy.value = true; error.value = ''; saved.value = false
  try {
    await request('PUT', { evidence_directory: directory.value.trim(), dataset_directory: datasetDirectory.value.trim() })
    saved.value = true
  }
  catch (e) { error.value = e instanceof Error ? e.message : '保存失败' }
  finally { busy.value = false }
}
defineExpose({ open })
</script>

<template>
  <dialog ref="dialog" class="modal global-settings-modal">
    <form @submit.prevent="save" @input="saved=false">
      <div class="modal-heading"><h2><Settings2 :size="19" />全局设置</h2><button type="button" class="icon-button" aria-label="关闭全局设置" @click="dialog?.close()"><X :size="18" /></button></div>
      <label class="modal-label" for="evidence-directory">着装检测、车辆通行与违规记录保存位置</label>
      <input id="evidence-directory" v-model="directory" :disabled="busy || !real || runningCount > 0" placeholder="例如 D:\AnTongRecords" autocomplete="off" />
      <p class="modal-hint">填写后端主机上的完整目录。保存后，着装检测、车辆通行与违规记录都切换至新目录，原目录记录保留在原处。</p>
      <label class="modal-label" for="dataset-directory">训练数据保存位置</label>
      <input id="dataset-directory" v-model="datasetDirectory" :disabled="busy || !real || runningCount > 0" placeholder="例如 D:\AnTongDatasets" maxlength="2048" autocomplete="off" />
      <p class="modal-hint">请使用独立目录。各输入源单独开启采集后，按源编号和日期保存整帧原图与预测文件。磁盘剩余空间不足 5 GiB 时自动停止采集，视频分析继续运行。</p>
      <p v-if="runningCount" class="modal-hint">请先停止所有分析任务，再修改目录。</p>
      <p v-if="error" class="global-settings-error" role="alert">{{ error }}</p>
      <p v-if="saved" role="status">设置已保存</p>
      <div class="modal-footer"><button type="button" class="secondary-button" @click="dialog?.close()">关闭</button><button class="primary-button" :disabled="busy || !real || runningCount > 0 || !directory.trim() || !datasetDirectory.trim()">{{ busy ? '处理中…' : '保存设置' }}</button></div>
    </form>
  </dialog>
</template>
