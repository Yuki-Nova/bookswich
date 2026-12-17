<script setup>
// LoginPanel.vue — B5-A 登录页：密码 → POST /api/auth/login → 存 token + HttpOnly cookie
import { ref } from 'vue'
import { setToken } from '../auth'

const emit = defineEmits(['logged-in'])

const password = ref('')
const loading = ref(false)
const error = ref('')

async function login() {
  if (!password.value) {
    error.value = '请输入密码'
    return
  }
  loading.value = true
  error.value = ''
  try {
    const r = await fetch('/api/auth/login', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password: password.value }),
    })
    const d = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(d.detail || '登录失败')
    setToken(d.token)
    emit('logged-in')
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="login-wrap">
    <form class="login-card" @submit.prevent="login">
      <div class="login-logo">b</div>
      <h1 class="login-title">bookswich</h1>
      <p class="login-sub">教材 PDF → Markdown · 访问受保护</p>
      <input
        v-model="password"
        type="password"
        class="login-input"
        placeholder="访问密码"
        autocomplete="current-password"
        autofocus
      />
      <button class="btn login-btn" type="submit" :disabled="loading">
        {{ loading ? '登录中…' : '登 录' }}
      </button>
      <p v-if="error" class="login-error">{{ error }}</p>
    </form>
  </div>
</template>

<style scoped>
.login-wrap {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 100vh;
  padding: 24px;
  background:
    radial-gradient(640px 360px at 50% 25%, var(--accent-soft), transparent 70%),
    var(--bg);
}
.login-card {
  width: min(360px, 100%);
  padding: 36px 28px;
  border-radius: var(--r-lg);
  text-align: center;
  background: var(--surface-1);
  border: 1px solid var(--line-strong);
  box-shadow: var(--shadow-1);
}
.login-logo {
  width: 44px;
  height: 44px;
  margin: 0 auto 14px;
  border-radius: var(--r-md);
  background: var(--seal);
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 20px;
  font-weight: 700;
  font-family: var(--font-serif);
}
.login-title {
  margin: 0 0 6px;
  font-size: 20px;
  color: var(--text);
  font-family: var(--font-serif);
  letter-spacing: 0.06em;
}
.login-sub {
  margin: 0 0 24px;
  font-size: 12.5px;
  color: var(--text-2);
}
.login-input {
  width: 100%;
  padding: 10px 12px;
  margin-bottom: 16px;
  border-radius: var(--r-sm);
  border: 1px solid var(--line-strong);
  background: var(--surface-2);
  color: var(--text);
  font-size: 14px;
  box-sizing: border-box;
}
.login-input:focus {
  outline: none;
  border-color: var(--accent);
}
.login-btn {
  width: 100%;
  padding: 10px;
  font-size: 14px;
}
.login-error {
  margin: 12px 0 0;
  color: var(--err);
  font-size: 13px;
}
</style>
