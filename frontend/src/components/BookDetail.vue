<script setup>
// BookDetail.vue — 教材校勘详情：状态/错误展示、结构重建、导出工具栏、内联删除确认、质检对比并排面板
import { computed, ref, watch } from 'vue'
import ComparePanel from './ComparePanel.vue'
import { authFetch, authedUrl } from '../auth'

const props = defineProps({
  book: Object,
  settings: Object,
  quota: Object,
  parseTask: Object,
})
const emit = defineEmits(['deleted', 'rebuilt'])

const STATUS_TEXT = {
  pending: '待解析',
  parsing: '解析中',
  parsed: '解析完成',
  structure_ok: '结构完成',
  failed: '解析失败',
}
const STATUS_PILL = {
  pending: 'pill',
  parsing: 'pill gold',
  parsed: 'pill green',
  structure_ok: 'pill green',
  failed: 'pill red',
}

const chapters = ref([])
const chapter = ref(0)
const importing = ref(false)
const rebuilding = ref(false)
const deleting = ref(false)
const confirmDelete = ref(false)
const actionMsg = ref(null)

watch(() => props.book?.id, async (id) => {
  chapters.value = []
  chapter.value = 0
  confirmDelete.value = false
  actionMsg.value = null
  if (!id) return
  try {
    const r = await authFetch(`/api/books/${id}/chapters`)
    if (!r.ok) return
    const d = await r.json()
    chapters.value = d.chapters || []
  } catch { /* 未重建的书忽略 */ }
}, { immediate: true })

const isReady = computed(() =>
  props.book?.parse_status === 'parsed' || props.book?.parse_status === 'structure_ok'
)

const progressPct = computed(() => {
  const raw = props.book?.parse_progress || ''
  const m = /(\d+)\/(\d+)/.exec(raw)
  if (!m) return 8
  const total = Math.max(1, Number(m[2]))
  return Math.min(100, Math.max(6, Math.round((Number(m[1]) / total) * 100)))
})

function chapterHref(b) {
  return chapter.value
    ? `/api/books/${b.id}/export?format=rebuilt&chapter=${chapter.value}`
    : `/api/books/${b.id}/export?format=rebuilt`
}

function startParse(b) {
  actionMsg.value = null
  props.parseTask?.startParse(b, props.quota)
}

async function rebuildStructure(b) {
  rebuilding.value = true
  actionMsg.value = null
  try {
    const r = await authFetch(`/api/books/${b.id}/rebuild`, { method: 'POST' })
    const d = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(d.detail || '结构重建失败')
    actionMsg.value = { text: `结构重建完成：共 ${d.chapters} 个章节`, ok: true }
    const cr = await authFetch(`/api/books/${b.id}/chapters`)
    if (cr.ok) chapters.value = (await cr.json()).chapters || []
    emit('rebuilt')
  } catch (e) {
    actionMsg.value = { text: `重建失败：${e.message}`, ok: false }
  } finally {
    rebuilding.value = false
  }
}

async function importObsidian(b) {
  importing.value = true
  actionMsg.value = null
  try {
    const r = await authFetch(`/api/books/${b.id}/import-obsidian`, { method: 'POST' })
    const d = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(d.detail || '导入失败')
    actionMsg.value = { text: `已导入 Obsidian：${d.files} 个文件（图片已转为 OSS 外链）`, ok: true }
  } catch (e) {
    actionMsg.value = { text: `导入失败：${e.message}`, ok: false }
  } finally {
    importing.value = false
  }
}

async function executeDelete(b) {
  if (b.parse_status === 'parsing') return
  deleting.value = true
  actionMsg.value = null
  try {
    const r = await authFetch(`/api/books/${b.id}`, { method: 'DELETE' })
    const d = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(d.detail || '删除失败')
    confirmDelete.value = false
    emit('deleted')
  } catch (e) {
    actionMsg.value = { text: `删除失败：${e.message}`, ok: false }
  } finally {
    deleting.value = false
  }
}
</script>

<template>
  <section class="card">
    <div class="detail-head">
      <div class="detail-head-main">
        <h1 class="detail-title" :title="book.title">{{ book.title }}</h1>
        <div class="detail-sub">
          <span :class="['status-dot', book.parse_status]"></span>
          <span :class="STATUS_PILL[book.parse_status] || 'pill'">{{ STATUS_TEXT[book.parse_status] || book.parse_status }}</span>
          <span>#{{ book.id }}</span>
          <span>{{ book.page_count }} 页</span>
          <span v-if="book.parse_progress">进度 {{ book.parse_progress }}</span>
        </div>
      </div>

      <!-- 导出与操作工具栏 -->
      <div class="detail-actions">
        <template v-if="isReady">
          <select v-model="chapter" class="chapter-select" :disabled="importing || deleting || rebuilding">
            <option :value="0">整本</option>
            <option v-for="c in chapters" :key="c.no" :value="c.no">{{ c.no }}. {{ c.title }}</option>
          </select>
          <a class="btn" :href="authedUrl(chapterHref(book))" download>
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
              <polyline points="7 10 12 15 17 10" />
              <line x1="12" y1="15" x2="12" y2="3" />
            </svg>
            下载 ZIP
          </a>
          <a class="btn ghost" :href="authedUrl(`/api/books/${book.id}/export?format=raw`)" download title="原始 OCR 合并版">原</a>
          <a class="btn ghost" :href="authedUrl(`/api/books/${book.id}/export?format=obsidian`)" download title="Obsidian 分章版">Obsidian</a>
          <button
            type="button"
            class="btn ghost"
            :disabled="rebuilding || importing"
            title="根据已有批次重跑章节结构重建"
            @click="rebuildStructure(book)"
          >
            {{ rebuilding ? '重建中…' : '重建结构' }}
          </button>
          <button
            v-if="settings?.obsidian_vault_configured"
            type="button"
            class="btn purple"
            :disabled="importing"
            @click="importObsidian(book)"
          >
            {{ importing ? '导入中…' : '导入 Vault' }}
          </button>
        </template>

        <template v-else-if="book.parse_status === 'pending' || book.parse_status === 'failed'">
          <button type="button" class="btn" @click="startParse(book)">
            {{ book.parse_status === 'failed' ? '重试解析' : '开始解析' }}
          </button>
        </template>

        <span v-else class="pill amber">解析进行中</span>

        <button
          v-if="!confirmDelete"
          type="button"
          class="link-btn danger"
          :disabled="deleting || book.parse_status === 'parsing'"
          @click="confirmDelete = true"
        >
          删除
        </button>
      </div>
    </div>

    <!-- 内联删除确认条（取代原生 window.confirm） -->
    <div v-if="confirmDelete" class="confirm-bar">
      <span>确认永久删除《{{ book.title }}》及其本地 PDF、Markdown 与结构产物？</span>
      <div class="confirm-ops">
        <button type="button" class="btn sm danger-btn" :disabled="deleting" @click="executeDelete(book)">
          {{ deleting ? '删除中…' : '确认删除' }}
        </button>
        <button type="button" class="btn ghost sm" :disabled="deleting" @click="confirmDelete = false">
          取消
        </button>
      </div>
    </div>

    <!-- 解析错误显著提示 -->
    <div v-if="book.parse_error" class="error-banner">
      <strong>解析异常：</strong>{{ book.parse_error }}
    </div>

    <!-- 解析中的真实比例进度条 -->
    <div v-if="book.parse_status === 'parsing'" class="detail-progress">
      <div class="bar" style="flex:1">
        <div class="fill" :style="{ width: progressPct + '%' }"></div>
      </div>
      <span class="prog-text">{{ book.parse_progress || '初始化中…' }}（{{ progressPct }}%）</span>
    </div>

    <p v-if="actionMsg" class="msg" :class="actionMsg.ok ? 'ok' : 'err'">{{ actionMsg.text }}</p>

    <!-- 质检 / 对比 / 并排（平铺内嵌，不再套双层卡片阴影） -->
    <ComparePanel v-if="isReady" :book-id="book.id" :book-title="book.title" />
  </section>
</template>
