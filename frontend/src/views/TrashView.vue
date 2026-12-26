<template>
  <!-- 回收站（2026-10-18）：删除先落在**这里**，不是直接没了。
       口径：文件与子表都留在服务端，恢复＝原样回来；「彻底删除」才真删（不可恢复）。 -->
  <section class="kn kn-trash">
    <header class="kn-top">
      <div>
        <h1 class="kn-t">回收站</h1>
      </div>
      <div class="kn-ops">
        <span class="kn-count">{{ rows.length ? `${rows.length} 篇` : '' }}</span>
        <button type="button" class="btn ghost sm" :disabled="loading" @click="load">刷新</button>
      </div>
    </header>

    <p v-if="error" class="kn-note kn-note-err">
      {{ error }}
      <button type="button" class="btn ghost sm kn-retry" :disabled="loading" @click="load">重试</button>
    </p>
    <p v-if="toast" class="kn-note">{{ toast }}</p>

    <ul v-if="rows.length" class="kn-list">
      <li v-for="item in rows" :key="item.id" class="card kn-row">
        <div class="trash-main">
          <span class="kn-name">{{ item.filename }}</span>
          <span class="kn-num">
            删除于 {{ fmtDeleted(item.deleted_at) }}<template v-if="item.tags?.length"
              >· {{ item.tags.join(' / ') }}</template
            >
          </span>
        </div>
        <div class="kn-row-ops">
          <button type="button" class="btn primary sm" :disabled="busy" @click="restore(item)">
            恢复
          </button>
          <template v-if="confirmingId === item.id">
            <button type="button" class="btn danger sm" :disabled="busy" @click="purge(item)">
              确认彻底删除
            </button>
            <button type="button" class="btn ghost sm" @click="confirmingId = null">再想想</button>
          </template>
          <button v-else type="button" class="btn ghost sm" @click="confirmingId = item.id">
            彻底删除…
          </button>
        </div>
      </li>
    </ul>

    <div v-else-if="!loading && !error" class="kn-empty">
      回收站是空的
    </div>
  </section>
</template>

<script setup>
/**
 * 回收站。
 *
 * ⚠️ 三个口径：
 * 1. **删除 = 进回收站**（后端 `deleted_at` 软删），所以这里列表走 `?trashed=1`；
 * 2. **恢复**调 `POST /api/tasks/{id}/restore`；**彻底删除**调 `DELETE .../purge`，
 *    且后端只接受回收站里的任务（两步确认是产品要求，不是摆设）；
 * 3. 彻底删除**不可恢复**，所以二次确认的按钮写"确认彻底删除"，不用含糊的"确定"。
 */
import { onMounted, ref } from 'vue'

import { apiJson, authFetch } from '../auth'
import { humanizeError, humanizeStatus } from '../userError'
import { loadTasksAndSync } from '../stores/useLibrary'

const rows = ref([])
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const toast = ref('')
const confirmingId = ref(null)

function messageOf(err, fallback) {
  return err?.message || fallback
}

/** 删除时间：人话（"3 分钟前"这种要另写一套，这里给准确的日期时间）。 */
function fmtDeleted(value) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value).slice(0, 16)
  return date.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await authFetch('/api/tasks?trashed=1')
    if (!res.ok) {
      const body = await res.json().catch(() => ({}))
      error.value = humanizeStatus(res.status, body.detail, '回收站加载失败，请稍后重试')
      rows.value = []
      return
    }
    const data = await res.json()
    rows.value = Array.isArray(data) ? data : []
  } catch (err) {
    error.value = humanizeError(err, '回收站加载失败，请稍后重试')
    rows.value = []
  } finally {
    loading.value = false
  }
}

async function restore(item) {
  busy.value = true
  error.value = ''
  try {
    await apiJson(`/api/tasks/${item.id}/restore`, { method: 'POST' })
    toast.value = `已恢复「${item.filename}」——它回到「历史记录」里了`
    await load()
    await loadTasksAndSync()
  } catch (err) {
    error.value = `没恢复成（${messageOf(err, '网络或服务异常')}）`
  } finally {
    busy.value = false
  }
}

async function purge(item) {
  busy.value = true
  error.value = ''
  try {
    await apiJson(`/api/tasks/${item.id}/purge`, { method: 'DELETE' })
    confirmingId.value = null
    toast.value = `已彻底删除「${item.filename}」——这一步不可恢复`
    await load()
  } catch (err) {
    error.value = `没删成（${messageOf(err, '网络或服务异常')}）`
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<style scoped>
/* 仅桌面宽屏（≥1100px）：窄屏沿用既有样式，不做改动 */
@media (min-width: 1100px) {
  :global(.dw-main:has(.kn-trash)) {
    background: #F7F6F3;
  }

  .dw .kn-trash {
    --lib-accent: #8B83C9;
    --lib-accent-ink: #655DB0;
    --lib-soft: #EEEBFA;
    --lib-ink: #34343D;
    --lib-muted: #777782;
    --lib-line: #E7E5E1;
    --lib-shadow: 0 1px 2px rgba(52, 52, 61, 0.04), 0 6px 16px rgba(52, 52, 61, 0.04);
    max-width: 1080px;
    margin: 0 auto;
    padding: 24px 24px 40px;
    color: var(--lib-ink);
  }

  .dw .kn-trash .kn-top {
    align-items: center;
    gap: 12px;
  }

  .dw .kn-trash .kn-t {
    margin: 0;
    color: var(--lib-ink);
    font-size: 27px;
    font-weight: 600;
    line-height: 1.3;
    letter-spacing: -0.01em;
  }

  .dw .kn-trash .kn-count {
    color: var(--lib-muted);
    font-size: 13px;
    font-variant-numeric: tabular-nums;
  }

  .dw .kn-trash .kn-note {
    margin: 12px 0 0;
    color: var(--lib-muted);
    font-size: 13px;
  }

  .dw .kn-trash .kn-note-err {
    color: #B5473F;
  }

  .dw .kn-trash .kn-retry {
    margin-left: 8px;
  }

  .dw .kn-trash .kn-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin: 18px 0 0;
    padding: 0;
    list-style: none;
  }

  .dw .kn-trash .kn-row {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px 10px;
    padding: 10px 16px;
    border: 1px solid var(--lib-line);
    border-radius: 12px;
    background: #fff;
    box-shadow: var(--lib-shadow);
    transition: border-color 0.15s ease;
  }

  .dw .kn-trash .kn-row:hover {
    border-color: #D5CFEE;
  }

  .dw .kn-trash .trash-main {
    display: flex;
    align-items: baseline;
    flex: 1;
    flex-wrap: wrap;
    gap: 4px 12px;
    min-width: 0;
    padding: 4px 2px;
  }

  .dw .kn-trash .kn-name {
    min-width: 0;
    overflow: hidden;
    color: var(--lib-ink);
    font-size: 15px;
    font-weight: 600;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .dw .kn-trash .kn-num {
    flex: none;
    color: var(--lib-muted);
    font-size: 13px;
    font-variant-numeric: tabular-nums;
  }

  .dw .kn-trash .kn-row-ops {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 4px;
  }

  .dw .kn-trash .kn-empty {
    margin-top: 20px;
    padding: 36px 16px;
    border: 0;
    background: transparent;
    color: var(--lib-muted);
    font-size: 16px;
    line-height: 1.6;
    text-align: center;
  }
}
</style>
