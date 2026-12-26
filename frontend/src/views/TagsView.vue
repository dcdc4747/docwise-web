<template>
  <!-- 标签（契约 N6）—— 2026-10-17 新开的一屏。
       与「集合」的区别要说清：集合是**容器**（一篇可以进多个），标签是**特征**
       （主题 / 方法 / 状态），两者都不复制文献。 -->
  <section class="kn kn-tags">
    <header class="kn-top">
      <div>
        <h1 class="kn-t">标签</h1>
      </div>
      <div class="kn-ops">
        <span class="kn-count">{{ countsText }}</span>
        <button type="button" class="btn ghost sm" @click="load">刷新</button>
      </div>
    </header>

    <p v-if="loadError" class="kn-note kn-note-err">
      {{ loadError }}
      <button type="button" class="btn ghost sm kn-retry" @click="load">重试</button>
    </p>

    <ul v-if="tags.length" class="kn-list">
      <li v-for="item in tags" :key="item.name" class="card kn-row">
        <button type="button" class="kn-row-main" @click="openTag(item)">
          <span class="kn-name">{{ item.name }}</span>
          <span class="kn-num">{{ item.count ?? 0 }} 篇</span>
        </button>
        <span v-if="kindLabel(item.kind)" class="chip kn-kind">{{ kindLabel(item.kind) }}</span>
        <button
          type="button"
          class="btn ghost sm"
          :title="`删除标签「${item.name}」（文献不会被删）`"
          @click="removeTag(item)"
        >删除</button>
      </li>
    </ul>

    <div v-else-if="!loading && !loadError" class="kn-empty">
      <p class="kn-empty-t">还没有标签</p>
      <button type="button" class="btn primary kn-empty-go" @click="goLibrary">
        去文献库添加标签
      </button>
    </div>
  </section>
</template>

<script setup>
/**
 * 标签整页（N6）。**只做"看 + 点进去筛"**，不做编辑——编辑牵扯"N7 是全量替换"，
 * 得配一个能显示当前标签的编辑面板（还差一个读接口），别在这版硬凑。
 */
import { computed, onMounted, ref } from 'vue'

import { apiJson } from '../auth'
import { navigate } from '../router'
import { loadTasksAndSync } from '../stores/useLibrary'
import { errors as knowledgeErrors, loadKnowledge, tags } from '../stores/useKnowledge'

const loading = ref(false)
const error = ref('')

/** W4 / F-20：初始加载失败在 useKnowledge.errors.tags 里（allSettled 不抛），不能显示成「还没有标签」。 */
const loadError = computed(() => error.value || knowledgeErrors.value.tags || '')

const countsText = computed(() => {
  if (tags.value.length) return `${tags.value.length} 个标签`
  return loadError.value ? '暂时取不到' : ''
})

const KIND_LABEL = { topic: '主题', method: '方法', status: '状态' }

function kindLabel(kind) {
  return KIND_LABEL[kind] || ''
}

async function load() {
  loading.value = true
  error.value = ''
  await loadKnowledge()
  loading.value = false
}

onMounted(load)

/** 点标签 = 去历史记录按它筛（契约 N8 的 `tag[]`，多选由筛选条继续做）。 */
async function openTag(item) {
  await loadTasksAndSync({ tag: [item.name] })
  navigate('library')
}

/** 空态主操作：去文献库（历史记录）的卡片上给文献加标签。 */
function goLibrary() {
  navigate('library')
}

/** 删标签：只清标记，不动文献；接口会一并清掉任务上的挂点。 */
async function removeTag(item) {
  if (!window.confirm(`删除标签「${item.name}」？只移除标记，文献不会被删。`)) return
  error.value = ''
  try {
    await apiJson(`/api/tags/${item.id}`, { method: 'DELETE' })
    await load()
  } catch (err) {
    error.value = `没删掉（${err?.message || '网络或服务异常'}）`
  }
}
</script>

<style scoped>
/* 仅桌面宽屏（≥1100px）：窄屏沿用既有样式，不做改动 */
@media (min-width: 1100px) {
  :global(.dw-main:has(.kn-tags)) {
    background: #F7F6F3;
  }

  .dw .kn-tags {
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

  .dw .kn-tags .kn-top {
    align-items: center;
    gap: 12px;
  }

  .dw .kn-tags .kn-t {
    margin: 0;
    color: var(--lib-ink);
    font-size: 27px;
    font-weight: 600;
    line-height: 1.3;
    letter-spacing: -0.01em;
  }

  .dw .kn-tags .kn-count {
    color: var(--lib-muted);
    font-size: 13px;
    font-variant-numeric: tabular-nums;
  }

  .dw .kn-tags .kn-note {
    margin: 12px 0 0;
    color: var(--lib-muted);
    font-size: 13px;
  }

  .dw .kn-tags .kn-note-err {
    color: #B5473F;
  }

  .dw .kn-tags .kn-retry {
    margin-left: 8px;
  }

  .dw .kn-tags .kn-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin: 18px 0 0;
    padding: 0;
    list-style: none;
  }

  .dw .kn-tags .kn-row {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 10px 16px;
    border: 1px solid var(--lib-line);
    border-radius: 12px;
    background: #fff;
    box-shadow: var(--lib-shadow);
    transition: border-color 0.15s ease;
  }

  .dw .kn-tags .kn-row:hover {
    border-color: #D5CFEE;
  }

  .dw .kn-tags .kn-row-main {
    display: flex;
    align-items: baseline;
    flex: 1;
    gap: 10px;
    min-width: 0;
    padding: 6px 8px;
    border: 0;
    border-radius: 8px;
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
  }

  .dw .kn-tags .kn-row-main:hover {
    background: #F7F6F3;
  }

  .dw .kn-tags .kn-row-main:focus-visible {
    outline: 2px solid var(--lib-accent);
    outline-offset: 2px;
  }

  .dw .kn-tags .kn-name {
    min-width: 0;
    overflow: hidden;
    color: var(--lib-ink);
    font-size: 15px;
    font-weight: 600;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .dw .kn-tags .kn-num {
    flex: none;
    color: var(--lib-muted);
    font-size: 13px;
    font-variant-numeric: tabular-nums;
  }

  .dw .kn-tags .kn-kind {
    flex: none;
    padding: 2px 9px;
    border-radius: 999px;
    background: #F0EFEC;
    color: var(--lib-muted);
    font-size: 12px;
    line-height: 1.5;
  }

  .dw .kn-tags .kn-empty {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 14px;
    margin-top: 24px;
    padding: 40px 16px;
    border: 0;
    background: transparent;
    color: var(--lib-muted);
    text-align: center;
  }

  .dw .kn-tags .kn-empty-t {
    margin: 0;
    color: var(--lib-ink);
    font-size: 16px;
    font-weight: 500;
  }

  .dw .kn-tags .kn-empty-go {
    padding: 8px 18px;
    border: 1px solid var(--lib-accent);
    border-radius: 10px;
    background: var(--lib-accent);
    color: #fff;
    font: inherit;
    font-size: 14px;
    line-height: 1.4;
    cursor: pointer;
    transition: background 0.15s ease, border-color 0.15s ease;
  }

  .dw .kn-tags .kn-empty-go:hover {
    border-color: #7D75BE;
    background: #7D75BE;
  }

  .dw .kn-tags .kn-empty-go:focus-visible {
    outline: 2px solid var(--lib-accent);
    outline-offset: 2px;
  }
}
</style>
