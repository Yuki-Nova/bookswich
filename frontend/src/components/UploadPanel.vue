<script setup>
// UploadPanel.vue — workspace 空态：上传 hero + 拖拽区（严格校验扩展名/体积，支持 401 登出）
import { ref } from 'vue'
import { getToken, logout } from '../auth'

const MAX_MB = 200
const MAX_BYTES = MAX_MB * 1024 * 1024

defineProps({ quota: Object })
const emit = defineEmits(['changed'])

const fileInput = ref(null)
const file = ref(null)
const uploading = ref(false)
const uploadingMsg = ref(null) // { text, ok } | null
const progress = ref(0)
const dragOver = ref(false)

function acceptFile(candidate) {
  uploadingMsg.value = null
  if (!candidate) {
    file.value = null
    return
  }
  const name = (candidate.name || '').toLowerCase()
  const isPdf = name.endsWith('.pdf') || candidate.type === 'application/pdf'
  if (!isPdf) {
    file.value = null
    uploadingMsg.value = { text: '仅支持 .pdf 格式文件', ok: false }
    if (fileInput.value) fileInput.value.value = ''
    return
  }
  if (candidate.size > MAX_BYTES) {
    file.value = null
    uploadingMsg.value = { text: `文件超过 ${MAX_MB}MB 上限（当前 ${(candidate.size / 1024 / 1024).toFixed(1)}MB）`, ok: false }
    if (fileInput.value) fileInput.value.value = ''
    return
  }
  file.value = candidate
}

function onFile(e) {
  acceptFile(e.target.files?.[0] || null)
}

function onDrop(e) {
  dragOver.value = false
  acceptFile(e.dataTransfer?.files?.[0] || null)
}

function clearFile() {
  file.value = null
  uploadingMsg.value = null
  if (fileInput.value) fileInput.value.value = ''
}

async function upload() {
  if (!file.value || uploading.value) return
  uploading.value = true
  uploadingMsg.value = null
  progress.value = 0
  const fd = new FormData()
  fd.append('file', file.value)
  try {
    const d = await new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest()
      xhr.open('POST', '/api/books/upload')
      xhr.withCredentials = true
      const tok = getToken()
      if (tok) xhr.setRequestHeader('X-Auth-Token', tok)
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) progress.value = Math.round((e.loaded / e.total) * 100)
      }
      xhr.onload = () => {
        if (xhr.status === 401) {
          logout()
          window.dispatchEvent(new CustomEvent('bookswich:unauthorized'))
          reject(new Error('会话已过期，请重新登录'))
          return
        }
        if (xhr.status >= 200 && xhr.status < 300) {
          try {
            resolve(JSON.parse(xhr.responseText))
          } catch {
            reject(new Error('响应解析失败'))
          }
        } else {
          let msg = `上传失败（HTTP ${xhr.status}）`
          try {
            const j = JSON.parse(xhr.responseText)
            if (j.detail) msg = j.detail
          } catch { /* 非 JSON */ }
          reject(new Error(msg))
        }
      }
      xhr.onerror = () => reject(new Error('网络错误'))
      xhr.upload.onerror = () => reject(new Error('上传中断'))
      xhr.send(fd)
    })
    uploadingMsg.value = { text: `已上传《${d.title}》：${d.page_count} 页，可在左侧教材库启动「解析」`, ok: true }
    clearFile()
    emit('changed')
  } catch (e) {
    uploadingMsg.value = { text: `上传失败：${e.message}`, ok: false }
  } finally {
    uploading.value = false
  }
}
</script>

<template>
  <div>
    <section class="card">
      <div class="empty-hero">
        <span class="ph-icon" aria-hidden="true">
          <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
            <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
            <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
          </svg>
        </span>
        <h2 class="empty-title">把教材变成结构化的 Markdown</h2>
        <p class="empty-desc">上传 PDF → MinerU 分批解析 → 结构重建 → 下载 ZIP / 导入 Obsidian</p>
      </div>

      <div
        class="upload-zone"
        :class="{ dragover: dragOver }"
        @dragover.prevent="dragOver = true"
        @dragleave="dragOver = false"
        @drop.prevent="onDrop"
      >
        <input ref="fileInput" type="file" accept=".pdf,application/pdf" @change="onFile" />
        <span class="upload-icon" aria-hidden="true">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
            <polyline points="17 8 12 3 7 8" />
            <line x1="12" y1="3" x2="12" y2="15" />
          </svg>
        </span>
        <span class="upload-title">拖拽 PDF 到此处，或点击选择</span>
        <span class="upload-hint">自动检测页数 · 单文件 ≤ {{ MAX_MB }}MB</span>
        <span v-if="file" class="upload-file">{{ file.name }}</span>
      </div>

      <div class="upload-actions">
        <button type="button" class="btn" :disabled="!file || uploading" @click="upload">
          {{ uploading ? `上传中… ${progress}%` : '上传' }}
        </button>
        <button v-if="file && !uploading" type="button" class="btn ghost" @click="clearFile">取消</button>
      </div>

      <div v-if="uploading" class="upload-progress">
        <div class="bar">
          <div class="fill" :style="{ width: progress + '%' }"></div>
        </div>
        <div class="task-meta">{{ progress }}%</div>
      </div>
      <p v-if="uploadingMsg" class="msg" :class="uploadingMsg.ok ? 'ok' : 'err'">{{ uploadingMsg.text }}</p>

      <div v-if="quota" class="quota-banner" :class="{ warn: quota.priority_exhausted }">
        <span class="qb-dot"></span>
        <span v-if="!quota.priority_exhausted">
          优先解析 {{ quota.daily_priority_pages }} 页/日（超出进普通队列较慢）· 文件 {{ quota.daily_file_limit }} 份/日
        </span>
        <span v-else>优先额度已用完，解析将进入普通队列（耗时较长）</span>
      </div>
    </section>
  </div>
</template>

<style scoped>
.empty-hero { text-align: center; padding: 8px 0 20px; }
.empty-hero .ph-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 48px;
  height: 48px;
  border-radius: var(--r-md);
  background: var(--accent-soft);
  color: var(--accent);
}
.empty-title { margin: 12px 0 4px; font-size: 21px; font-weight: 600; letter-spacing: -0.02em; font-family: var(--font-serif); }
.empty-desc { margin: 0; font-size: 13px; color: var(--text-3); }
</style>
