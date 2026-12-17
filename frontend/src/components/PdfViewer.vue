<script setup>
// PdfViewer.vue — 网页内嵌 PDF 阅览器（支持章节跳转监听、缩放、页码指示与 pdfDoc 销毁释放）
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
  pdfUrl: { type: String, required: true },
  startPage: { type: Number, default: 1 },
})

const root = ref(null)
const pages = ref(null)
const loading = ref(false)
const error = ref('')
const totalPages = ref(0)
const currentPage = ref(1)
const zoom = ref(1.0)

let pdfDoc = null
let io = null
let pdfjsLib = null
const rendered = new Set()

async function ensurePdfjs() {
  if (pdfjsLib) return pdfjsLib
  pdfjsLib = await import('pdfjs-dist')
  const worker = await import('pdfjs-dist/build/pdf.worker.min.mjs?url')
  pdfjsLib.GlobalWorkerOptions.workerSrc = worker.default
  return pdfjsLib
}

async function cleanupDoc() {
  if (io) {
    io.disconnect()
    io = null
  }
  rendered.clear()
  if (pdfDoc) {
    try {
      await pdfDoc.destroy()
    } catch { /* 忽略销毁异常 */ }
    pdfDoc = null
  }
}

async function renderPage(pageNo, holder) {
  if (rendered.has(pageNo) || !pdfDoc) return
  rendered.add(pageNo)
  try {
    const page = await pdfDoc.getPage(pageNo)
    const viewport1 = page.getViewport({ scale: 1 })
    const baseWidth = holder.clientWidth || (root.value ? root.value.clientWidth - 24 : 720)
    const scale = (baseWidth / viewport1.width) * zoom.value
    const viewport = page.getViewport({ scale })

    const oldCanvas = holder.querySelector('canvas')
    if (oldCanvas) oldCanvas.remove()

    const canvas = document.createElement('canvas')
    const dpr = window.devicePixelRatio || 1
    canvas.width = Math.floor(viewport.width * dpr)
    canvas.height = Math.floor(viewport.height * dpr)
    canvas.style.width = `${Math.round(zoom.value * 100)}%`
    canvas.style.height = 'auto'
    canvas.style.display = 'block'
    canvas.style.margin = '0 auto'

    const ctx = canvas.getContext('2d', { alpha: false })
    const transform = dpr !== 1 ? [dpr, 0, 0, dpr, 0, 0] : null
    await page.render({ canvasContext: ctx, viewport, transform }).promise
    holder.insertBefore(canvas, holder.firstChild)
    holder.classList.add('rendered')
  } catch {
    rendered.delete(pageNo)
  }
}

function buildPlaceholders(aspect) {
  if (!pages.value) return
  const frag = document.createDocumentFragment()
  for (let i = 1; i <= totalPages.value; i++) {
    const holder = document.createElement('div')
    holder.className = 'pdf-page'
    holder.dataset.page = String(i)
    if (aspect) holder.style.aspectRatio = aspect
    const label = document.createElement('span')
    label.className = 'pdf-page-no'
    label.textContent = String(i)
    holder.appendChild(label)
    frag.appendChild(holder)
  }
  pages.value.appendChild(frag)
}

function setupObserver() {
  if (!pages.value) return
  io = new IntersectionObserver((entries) => {
    let bestVisible = null
    for (const e of entries) {
      if (e.isIntersecting) {
        const p = Number(e.target.dataset.page)
        renderPage(p, e.target)
        if (bestVisible === null || p < bestVisible) bestVisible = p
      }
    }
    if (bestVisible !== null) currentPage.value = bestVisible
  }, { root: root.value, rootMargin: '360px 0px' })
  pages.value.querySelectorAll('.pdf-page').forEach((el) => io.observe(el))
}

function scrollToStart(pageNo = props.startPage) {
  if (!pages.value) return
  const target = pages.value.querySelector(`.pdf-page[data-page="${pageNo}"]`)
  if (target) {
    currentPage.value = pageNo
    target.scrollIntoView({ block: 'start' })
  }
}

function setZoom(next) {
  const clamped = Math.min(2.0, Math.max(0.6, Number(next.toFixed(2))))
  if (clamped === zoom.value) return
  zoom.value = clamped
  rendered.clear()
  if (pages.value) {
    pages.value.querySelectorAll('.pdf-page canvas').forEach(c => c.remove())
    const visibleHolder = pages.value.querySelector(`.pdf-page[data-page="${currentPage.value}"]`)
    if (visibleHolder) renderPage(currentPage.value, visibleHolder)
  }
}

async function load() {
  loading.value = true
  error.value = ''
  totalPages.value = 0
  currentPage.value = props.startPage || 1
  await cleanupDoc()
  if (pages.value) pages.value.innerHTML = ''
  try {
    const lib = await ensurePdfjs()
    const opts = { url: props.pdfUrl, withCredentials: true }
    try {
      const h = await fetch(props.pdfUrl, { method: 'HEAD', credentials: 'same-origin' })
      const cl = parseInt(h.headers.get('content-length') || '0', 10)
      if (cl > 0) {
        opts.length = cl
        opts.rangeChunkSize = 65536
      }
    } catch { /* HEAD 失败回退无 length 模式 */ }
    pdfDoc = await lib.getDocument(opts).promise
    totalPages.value = pdfDoc.numPages

    let aspect = ''
    try {
      const p1 = await pdfDoc.getPage(1)
      const v = p1.getViewport({ scale: 1 })
      aspect = `${v.width} / ${v.height}`
    } catch { /* 忽略 */ }

    buildPlaceholders(aspect)
    setupObserver()
    requestAnimationFrame(() => scrollToStart(props.startPage))
  } catch (e) {
    error.value = e?.message || String(e)
  } finally {
    loading.value = false
  }
}

watch(() => props.pdfUrl, load)
watch(() => props.startPage, (nextPage) => {
  if (pdfDoc && nextPage) scrollToStart(nextPage)
})
onMounted(load)
onBeforeUnmount(cleanupDoc)
</script>

<template>
  <div class="pdf-shell">
    <div v-if="totalPages" class="pdf-toolbar">
      <span class="pdf-page-ind">第 {{ currentPage }} / {{ totalPages }} 页</span>
      <div class="pdf-zoom-ops">
        <button type="button" class="pdf-zbtn" title="缩小" @click="setZoom(zoom - 0.15)">−</button>
        <span class="pdf-zval">{{ Math.round(zoom * 100) }}%</span>
        <button type="button" class="pdf-zbtn" title="放大" @click="setZoom(zoom + 0.15)">+</button>
        <button type="button" class="pdf-zbtn" title="定位到本章首页" @click="scrollToStart(startPage)">回章首</button>
      </div>
    </div>
    <div ref="root" class="pdf-viewer">
      <p v-if="loading" class="msg pdf-msg">加载 PDF…</p>
      <p v-else-if="error" class="msg err pdf-msg">{{ error }}</p>
      <div ref="pages" class="pdf-pages"></div>
    </div>
  </div>
</template>
