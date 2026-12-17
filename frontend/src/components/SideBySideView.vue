<script setup>
// SideBySideView.vue — 并排预览：左网页内嵌 PDF 阅览器（pdf.js）+ 右重建 Markdown（含 HTML 表格内 KaTeX 公式渲染）
import { computed, ref, watch } from 'vue'
import { Marked } from 'marked'
import markedKatex from 'marked-katex-extension'
import DOMPurify from 'dompurify'
import katex from 'katex'
import PdfViewer from './PdfViewer.vue'
import 'katex/dist/katex.min.css'
import { authFetch, authedUrl } from '../auth'

function normalizeInlineDisplay(md) {
  return md.replace(/\$\$(?!\$)([\s\S]+?)\$\$/g, (m, body) => `\n$$\n${body.trim()}\n$$\n`)
}

function renderMathTextNodes(html) {
  if (typeof DOMParser === 'undefined' || !html.includes('$')) return html
  const doc = new DOMParser().parseFromString(`<div>${html}</div>`, 'text/html')
  const cells = doc.querySelectorAll('td, th')
  cells.forEach((cell) => {
    const walker = doc.createTreeWalker(cell, NodeFilter.SHOW_TEXT)
    const nodes = []
    let n
    while ((n = walker.nextNode())) {
      if (n.nodeValue && n.nodeValue.includes('$')) nodes.push(n)
    }
    for (const node of nodes) {
      const txt = node.nodeValue
      const parts = txt.split(/(\$\$[\s\S]+?\$\$|\$[^\n$]+?\$)/g)
      if (parts.length <= 1) continue
      const frag = doc.createDocumentFragment()
      for (const part of parts) {
        if (part.startsWith('$$') && part.endsWith('$$') && part.length > 4) {
          const span = doc.createElement('span')
          span.innerHTML = katex.renderToString(part.slice(2, -2).trim(), { throwOnError: false, displayMode: true })
          frag.appendChild(span)
        } else if (part.startsWith('$') && part.endsWith('$') && part.length > 2) {
          const span = doc.createElement('span')
          span.innerHTML = katex.renderToString(part.slice(1, -1).trim(), { throwOnError: false, displayMode: false })
          frag.appendChild(span)
        } else {
          frag.appendChild(doc.createTextNode(part))
        }
      }
      node.parentNode?.replaceChild(frag, node)
    }
  })
  return doc.body.firstElementChild?.innerHTML || html
}

const props = defineProps({
  bookId: Number,
  bookTitle: String,
  chapters: Array,
  initialChapter: Number,
})

const chapterNo = ref(0)
const md = ref('')
const loading = ref(false)
const error = ref('')
const copied = ref(false)

async function copyMarkdown() {
  if (!md.value) return
  try {
    await navigator.clipboard.writeText(md.value)
    copied.value = true
    setTimeout(() => { copied.value = false }, 1500)
  } catch { /* 剪贴板权限拒绝时忽略 */ }
}

watch(chapterNo, async (no) => {
  if (!no) return
  loading.value = true
  error.value = ''
  md.value = ''
  try {
    const r = await authFetch(`/api/books/${props.bookId}/compare/chapter/${no}?as=markdown`)
    const d = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(d.detail || '加载失败')
    md.value = d.markdown || ''
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
})

watch(() => props.initialChapter, (no) => {
  if (no) { chapterNo.value = no; return }
  if (props.chapters?.length && chapterNo.value === 0) chapterNo.value = props.chapters[0].no
}, { immediate: true })

const pdfPage = computed(() => {
  const ch = (props.chapters || []).find(c => c.no === chapterNo.value)
  const m = /p(\d+)/.exec(ch?.page_range || '')
  return m ? parseInt(m[1], 10) : 1
})

const pdfUrl = computed(() =>
  props.bookId ? authedUrl(`/api/books/${props.bookId}/pdf`) : ''
)

// 每次渲染使用独立 Marked 实例，避免修改全局状态
const renderedHtml = computed(() => {
  if (!md.value) return ''
  const parser = new Marked(
    markedKatex({
      throwOnError: false,
      output: 'html',
      nonStandard: true,
    }),
    {
      renderer: {
        image({ href, title, text }) {
          let src = href || ''
          if (src && !/^(https?:|data:)/i.test(src)) {
            src = authedUrl(`/api/books/${props.bookId}/media/${src.replace(/^(\.\/|\/)/, '')}`)
          }
          const safeTitle = title ? ` title="${title.replace(/"/g, '&quot;')}"` : ''
          const safeAlt = (text || '').replace(/"/g, '&quot;')
          return `<img src="${src}" alt="${safeAlt}"${safeTitle} loading="lazy">`
        },
      },
    }
  )
  const raw = parser.parse(normalizeInlineDisplay(md.value), { async: false })
  const clean = DOMPurify.sanitize(raw)
  return renderMathTextNodes(clean)
})
</script>

<template>
  <div>
    <div class="diff-toolbar">
      <select v-model="chapterNo" class="chapter-select diff-ch">
        <option v-for="ch in chapters || []" :key="ch.no" :value="ch.no">{{ ch.no }}. {{ ch.title }}</option>
      </select>
      <span v-if="chapterNo" class="diff-meta">
        <template v-if="pdfPage > 1">PDF 第 {{ pdfPage }} 页起</template>
        <template v-else>PDF 起始页未知</template>
        <span class="d-add"> · 左 PDF / 右 Markdown</span>
      </span>
      <button type="button" class="link-btn sbs-copy" :disabled="!md" @click="copyMarkdown">
        {{ copied ? '已复制' : '复制 Markdown' }}
      </button>
    </div>

    <p v-if="loading" class="msg">加载章节中…</p>
    <p v-else-if="error" class="msg err">{{ error }}</p>
    <p v-else-if="!chapterNo" class="msg">无章节可预览</p>

    <div v-else class="sbs-view">
      <div class="sbs-pane">
        <div class="sbs-pane-label">原始 PDF</div>
        <PdfViewer :pdf-url="pdfUrl" :start-page="pdfPage" />
      </div>
      <div class="sbs-pane">
        <div class="sbs-pane-label">重建 Markdown</div>
        <div class="sbs-md">
          <div v-if="!md" class="msg sbs-msg">该章节无内容</div>
          <article v-else class="md-body" v-html="renderedHtml"></article>
        </div>
      </div>
    </div>
  </div>
</template>
