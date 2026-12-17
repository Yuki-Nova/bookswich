<script setup>
// App.vue — bookswich 校勘工作台主骨架：顶栏 + 可折叠左 rail + 右 workspace
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import BookDetail from './components/BookDetail.vue'
import LoginPanel from './components/LoginPanel.vue'
import SidebarPanel from './components/SidebarPanel.vue'
import UploadPanel from './components/UploadPanel.vue'
import { authFetch, fetchAuthStatus, isLoggedIn, logout } from './auth'
import { useParseTask } from './composables/useParseTask'

const books = ref([])
const quota = ref(null)
const settings = ref(null)
const selectedId = ref(readUrlBookId())
const railCollapsed = ref(false)
const theme = ref(readTheme())

const authChecking = ref(true)
const authRequired = ref(true)
const authenticated = ref(isLoggedIn())

// 按 ID 动态派生选中教材，保证轮询与重建后详情状态实时同步
const selectedBook = computed(() =>
  books.value.find(b => b.id === selectedId.value) || null
)

function readTheme() {
  try {
    return localStorage.getItem('shiro-theme') === 'light' ? 'light' : 'dark'
  } catch {
    return 'dark'
  }
}

function toggleTheme() {
  const next = theme.value === 'dark' ? 'light' : 'dark'
  theme.value = next
  document.documentElement.setAttribute('data-theme', next)
  try {
    localStorage.setItem('shiro-theme', next)
  } catch { /* 忽略无痕模式限制 */ }
}

function readUrlBookId() {
  try {
    const raw = new URLSearchParams(window.location.search).get('book')
    const n = raw ? parseInt(raw, 10) : 0
    return Number.isFinite(n) && n > 0 ? n : null
  } catch {
    return null
  }
}

function syncUrlBookId(id) {
  try {
    const url = new URL(window.location.href)
    if (id) url.searchParams.set('book', String(id))
    else url.searchParams.delete('book')
    window.history.replaceState(null, '', url.toString())
  } catch { /* 忽略 */ }
}

function selectBook(b) {
  const id = b ? b.id : null
  selectedId.value = id
  syncUrlBookId(id)
}

async function refreshBooks() {
  try {
    const r = await authFetch('/api/books')
    if (!r.ok) return
    const d = await r.json()
    books.value = d.books || []
    if (selectedId.value && !books.value.some(b => b.id === selectedId.value)) {
      selectedId.value = null
      syncUrlBookId(null)
    }
  } catch { /* 网络错误由各自面板反馈 */ }
}

async function refreshQuota() {
  try {
    const r = await authFetch('/api/quota')
    if (r.ok) quota.value = await r.json()
  } catch { /* 忽略 */ }
}

async function refreshSettings() {
  try {
    const r = await authFetch('/api/settings')
    if (r.ok) settings.value = await r.json()
  } catch { /* 忽略 */ }
}

function refreshAll() {
  return Promise.all([refreshBooks(), refreshQuota(), refreshSettings()])
}

const parseTask = useParseTask(books, refreshBooks, refreshQuota)

function handleUnauthorized() {
  parseTask.stopPolling()
  authRequired.value = true
  authenticated.value = false
  books.value = []
}

function handleLoggedIn() {
  authenticated.value = true
  refreshAll()
}

function handleLogout() {
  parseTask.stopPolling()
  logout()
  authenticated.value = false
  books.value = []
}

function onBookChanged() {
  refreshAll()
}

function onBookDeleted() {
  selectBook(null)
  refreshAll()
}

onMounted(async () => {
  window.addEventListener('bookswich:unauthorized', handleUnauthorized)
  const st = await fetchAuthStatus()
  authRequired.value = Boolean(st?.auth_required)
  if (!authRequired.value) {
    authenticated.value = true
  } else {
    authenticated.value = isLoggedIn()
  }
  authChecking.value = false
  if (authenticated.value) {
    await refreshAll()
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('bookswich:unauthorized', handleUnauthorized)
  parseTask.stopPolling()
})
</script>

<template>
  <div v-if="authChecking" class="boot-screen">
    <div class="boot-mark">b</div>
    <p class="boot-text">正在校验工作台会话…</p>
  </div>

  <LoginPanel v-else-if="authRequired && !authenticated" @logged-in="handleLoggedIn" />

  <div v-else class="app-shell">
    <header class="nav">
      <div class="nav-inner">
        <button
          type="button"
          class="nav-toggle"
          :title="railCollapsed ? '展开书库边栏' : '收起书库边栏'"
          :aria-label="railCollapsed ? '展开书库边栏' : '收起书库边栏'"
          @click="railCollapsed = !railCollapsed"
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round">
            <rect x="3" y="4" width="18" height="16" rx="2" />
            <line x1="9" y1="4" x2="9" y2="20" />
          </svg>
        </button>

        <div class="brand" @click="selectBook(null)" style="cursor:pointer">
          <span class="brand-mark">b</span>
          <span>bookswich</span>
          <span class="brand-sub">教材 PDF → Markdown</span>
        </div>

        <div class="nav-stats">
          <span v-if="quota" class="pill hide-mobile" :class="quota.priority_exhausted ? 'amber' : 'blue'">
            <span class="dot"></span>
            {{ quota.priority_used }}/{{ quota.daily_priority_pages }} 页
          </span>

          <button type="button" class="btn sm" @click="selectBook(null)">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
              <path d="M12 5v14M5 12h14" />
            </svg>
            上传 PDF
          </button>

          <button
            type="button"
            class="nav-toggle"
            :title="theme === 'dark' ? '切换浅色纸面' : '切换夜间星图'"
            :aria-label="theme === 'dark' ? '切换浅色' : '切换深色'"
            @click="toggleTheme"
          >
            <svg v-if="theme === 'dark'" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <circle cx="12" cy="12" r="4" />
              <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41" />
            </svg>
            <svg v-else width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
            </svg>
          </button>

          <button v-if="authRequired" type="button" class="btn ghost sm" @click="handleLogout">
            退出
          </button>
        </div>
      </div>
    </header>

    <main class="layout">
      <aside class="rail" :class="{ collapsed: railCollapsed }">
        <SidebarPanel
          :books="books"
          :quota="quota"
          :settings="settings"
          :parse-task="parseTask"
          :selected-id="selectedId"
          :collapsed="railCollapsed"
          @select="selectBook"
          @changed="onBookChanged"
          @expand="railCollapsed = false"
        />
      </aside>

      <section class="workspace">
        <BookDetail
          v-if="selectedBook"
          :book="selectedBook"
          :settings="settings"
          :quota="quota"
          :parse-task="parseTask"
          @deleted="onBookDeleted"
          @rebuilt="refreshAll"
        />
        <UploadPanel v-else :quota="quota" @changed="onBookChanged" />
      </section>
    </main>
  </div>
</template>
