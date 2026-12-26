<template>
  <!-- 「读懂」开工页（2026-10-17 知识库重构）。
       ⭐ 以前这一屏只在"库里一篇都没有"时出现（`libraryEmpty`），所以你有 6 篇论文时
       **永远看不到上传入口**——那正是"点读懂却是清单"的根因。
       现在它是一张**常驻的页**：上传 / 示例 / 继续读 / 最近三篇，跟"有几篇论文"无关。 -->
  <section class="rh">
    <header class="rh-hero">
      <h1 class="rh-h1">精读文献，理清关键</h1>
      <p class="rh-lede">上传 PDF，逐段对照、提问并追溯原文。</p>
    </header>

    <!-- 上传卡（空库/已有文献都摆着——这是"开始做事"的地方） -->
    <div class="card upload-card rh-upload">
      <div
        class="drop"
        :class="{ 'drop-over': uploading || dropHinting }"
        @click="pickFile()"
        @dragover.prevent
        @drop.prevent="onDrop"
      >
        <div class="big">点击或拖拽 PDF 到此处</div>
        <div v-if="uploading" class="drop-hint">正在上传…（扫描件走本地 OCR，可能有错字）</div>
        <div v-if="uploadError" class="drop-hint rh-err">{{ uploadError }}</div>
      </div>

      <div>
        <div class="tier-label">文献语言</div>
        <div class="seg">
          <span
            v-for="lang in langOptions"
            :key="lang.value"
            :class="{ on: selectedLang === lang.value }"
            @click="selectedLang = lang.value"
          >
            {{ lang.label }}
          </span>
        </div>

        <template v-if="selectedLang !== 'zh'">
          <div class="tier-label rh-tier-gap">翻译档位</div>
          <div class="seg">
            <span
              v-for="tier in tierOptions"
              :key="tier.value"
              :class="{ on: selectedTier === tier.value }"
              :title="tier.note"
              @click="selectedTier = tier.value"
            >
              {{ tier.label }}
            </span>
          </div>
        </template>
      </div>
    </div>

    <!-- 最近三篇：**只放进阅读区的门**，不做筛选、不做删除（管理在「历史记录」） -->
    <div v-if="recent.length" class="rh-recent">
      <div class="rh-recent-head">
        <h2 class="rh-h2">最近读过</h2>
        <button type="button" class="btn ghost sm" @click="goHistory">全部 {{ total }} 篇 →</button>
      </div>
      <div class="rh-recent-grid rh-recent-list">
        <button
          v-for="task in recent"
          :key="task.id"
          type="button"
          class="card rh-paper"
          :aria-label="`打开 ${displayName(task)}`"
          @click="openTask(task)"
        >
          <PaperCover :task="task" :title="displayName(task)" />
          <span class="rh-paper-body">
            <span class="rh-paper-title">{{ displayName(task) }}</span>
            <span class="rh-paper-meta">
              <template v-if="task.status === 'in_progress' || task.status === 'pending'">
                <span class="rh-paper-state">{{ task.status === 'pending' ? '排队中' : '翻译中' }}</span>
                <span class="rh-paper-bar" aria-hidden="true">
                  <i :style="{ width: progressWidth(task) + '%' }" />
                </span>
              </template>
              <span v-else-if="task.status === 'failed'" class="rh-paper-state is-fail">处理失败</span>
              <span v-else-if="task.last_read_page" class="rh-paper-page">
                上次读到第 {{ task.last_read_page }} 页
              </span>
              <span v-else class="rh-paper-page">尚未阅读</span>
            </span>
          </span>
          <span class="rh-paper-go" aria-hidden="true">→</span>
        </button>
      </div>
    </div>

    <div v-if="historyError" class="card rh-error">
      <span>文献列表暂时取不到：{{ historyError }}</span>
      <button type="button" class="btn sm rh-retry" @click="retryLoad">重试</button>
    </div>

    <div v-else-if="!historyLoading && !tasks.length" class="rh-empty">
      还没有文献
    </div>

    <div class="rh-pills">
      <button type="button" class="pill" @click="openExample('guide')">示例导读</button>
      <button type="button" class="pill" @click="openExample('terms')">示例术语</button>
      <button type="button" class="pill" @click="openExample('ask')">示例问答</button>
    </div>
  </section>
</template>

<script setup>
/**
 * 「读懂」开工页 = **开始做事的地方**（2026-10-17）。
 *
 * 与「历史记录」的分工（这是本次重构的核心，别混回去）：
 * - **读懂（这一页）**：上传 / 示例 / 继续读 / 最近三篇 —— 只放**入口**，不放筛选、不放删除；
 * - **历史记录（`#/library`）**：全部文献 + 筛选 + 排序 + 删除 —— 只做**管理**。
 *
 * 数据全部来自既有 store（`useLibrary` 的上传态、`useTasks` 的列表），
 * 这一页**不自己取数**，所以不会出现"两处各拉一份、口径不一致"。
 */
import { computed } from 'vue'

import {
  dropHinting,
  langOptions,
  loadTasksAndSync,
  onDrop,
  openExample,
  pickFile,
  selectedLang,
  selectedTier,
  tierOptions,
  uploading,
  uploadError,
} from '../stores/useLibrary'
import PaperCover from '../components/PaperCover.vue'
import { openTask } from '../stores/useReader'
import { historyError, historyLoading, tasks } from '../stores/useTasks'
import { navigate } from '../router'

const total = computed(() => tasks.value.length)

/** 最近三篇：列表前三条（同样是新的在前）。 */
const recent = computed(() => tasks.value.slice(0, 3))

/** 展示用标题：去掉目录、32 位存储前缀与 .pdf 后缀。 */
function displayName(task) {
  let name = String(task?.filename || '').replace(/^.*[\\/]/, '').replace(/\.pdf$/i, '')
  name = name.replace(/^[0-9a-f]{32}_/i, '')
  return name.trim() || String(task?.filename || '未命名文献')
}

function progressWidth(task) {
  const n = Number(task?.progress) || 0
  return Math.max(4, Math.min(100, Math.round(n * 100)))
}

function goHistory() {
  navigate('library')
}

/** W4 / F-20：列表失败时给重试（以前这里只显示「还没有文献」，把「取不到」说成「没有」）。 */
function retryLoad() {
  loadTasksAndSync()
}
</script>

<style scoped>
/* 保留窄屏原有间距（与原行内样式等价），不做响应式改造 */
.dw .rh .rh-retry {
  margin-left: 10px;
}

/* 仅桌面宽屏（≥1100px）：窄屏沿用既有样式，不做改动 */
@media (min-width: 1100px) {
  :global(.dw-main:has(.rh)) {
    background: #F7F6F3;
  }

  .dw .rh {
    --lib-accent: #8B83C9;
    --lib-accent-ink: #655DB0;
    --lib-soft: #EEEBFA;
    --lib-ink: #34343D;
    --lib-muted: #777782;
    --lib-line: #E7E5E1;
    --lib-shadow: 0 1px 2px rgba(52, 52, 61, 0.04), 0 6px 16px rgba(52, 52, 61, 0.04);
    max-width: 1080px;
    margin: 0 auto;
    padding: 24px 24px 36px;
    color: var(--lib-ink);
  }

  .dw .rh .rh-hero {
    padding: 8px 0 4px;
    text-align: center;
  }

  .dw .rh .rh-h1 {
    margin: 0;
    font-size: 27px;
    font-weight: 600;
    line-height: 1.3;
    letter-spacing: -0.01em;
    color: var(--lib-ink);
  }

  .dw .rh .rh-lede {
    max-width: 40em;
    margin: 8px auto 0;
    color: var(--lib-muted);
    font-size: 14px;
    line-height: 1.65;
  }

  .dw .rh .rh-pills {
    display: flex;
    align-items: center;
    justify-content: center;
    flex-wrap: wrap;
    gap: 6px 18px;
    margin-top: 24px;
    padding-top: 14px;
    border-top: 1px solid var(--lib-line);
  }

  .dw .rh .rh-pills .pill {
    padding: 4px 2px;
    border: 0;
    border-radius: 0;
    background: transparent;
    color: var(--lib-muted);
    font: inherit;
    font-size: 13px;
    line-height: 1.5;
    cursor: pointer;
    transition: color 0.15s ease;
  }

  .dw .rh .rh-pills .pill:hover {
    color: var(--lib-accent-ink);
    text-decoration: underline;
    text-underline-offset: 3px;
  }

  .dw .rh .rh-pills .pill:focus-visible {
    outline: 2px solid var(--lib-accent);
    outline-offset: 2px;
  }

  .dw .rh .btn {
    padding: 7px 14px;
    border: 1px solid var(--lib-line);
    border-radius: 10px;
    background: #fff;
    color: var(--lib-ink);
    font: inherit;
    font-size: 14px;
    line-height: 1.4;
    cursor: pointer;
    transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
  }

  .dw .rh .btn:hover {
    border-color: #D3CEEB;
    background: #FBFAF8;
  }

  .dw .rh .btn.primary {
    background: var(--lib-accent);
    border-color: var(--lib-accent);
    color: #fff;
  }

  .dw .rh .btn.primary:hover {
    background: #7D75BE;
    border-color: #7D75BE;
  }

  .dw .rh .btn.ghost {
    background: transparent;
    border-color: transparent;
    color: var(--lib-muted);
  }

  .dw .rh .btn.ghost:hover {
    background: #F0EFEC;
    color: var(--lib-ink);
  }

  .dw .rh .btn.sm {
    padding: 5px 12px;
    font-size: 13px;
  }

  .dw .rh .btn:focus-visible {
    outline: 2px solid var(--lib-accent);
    outline-offset: 2px;
  }

  .dw .rh .rh-continue {
    display: flex;
    align-items: center;
    gap: 12px;
    margin-top: 16px;
    padding: 12px 16px;
    border: 1px solid var(--lib-line);
    border-radius: 14px;
    background: #fff;
    box-shadow: var(--lib-shadow);
  }

  .dw .rh .rh-continue-main {
    display: flex;
    align-items: baseline;
    flex: 1;
    gap: 10px;
    min-width: 0;
  }

  .dw .rh .rh-continue-k {
    flex: none;
    padding: 2px 8px;
    border-radius: 6px;
    background: var(--lib-soft);
    color: var(--lib-accent-ink);
    font-size: 12px;
    font-weight: 600;
  }

  .dw .rh .rh-continue-name {
    min-width: 0;
    overflow: hidden;
    color: var(--lib-ink);
    font-size: 14px;
    font-weight: 600;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .dw .rh .rh-continue-page {
    flex: none;
    color: var(--lib-muted);
    font-size: 12px;
    white-space: nowrap;
  }

  .dw .rh .rh-upload {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 240px;
    align-items: start;
    gap: 20px;
    margin-top: 16px;
    padding: 20px;
    border: 1px solid var(--lib-line);
    border-radius: 14px;
    background: #fff;
    box-shadow: var(--lib-shadow);
  }

  .dw .rh .drop {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    min-height: 200px;
    padding: 48px 24px;
    border: 1.5px dashed #D6D2CC;
    border-radius: 12px;
    background: #FAF9F7;
    color: var(--lib-muted);
    cursor: pointer;
    transition: border-color 0.15s ease, background 0.15s ease;
  }

  .dw .rh .drop:hover {
    border-color: #B9B1E6;
    background: #F7F5FC;
  }

  .dw .rh .drop-over {
    border-color: var(--lib-accent);
    background: var(--lib-soft);
  }

  .dw .rh .drop .big {
    margin-bottom: 4px;
    color: var(--lib-ink);
    font-size: 16px;
    font-weight: 600;
  }

  .dw .rh .drop .tiny {
    color: var(--lib-muted);
    font-size: 13px;
    line-height: 1.6;
  }

  .dw .rh .drop-hint {
    margin-top: 6px;
    color: var(--lib-muted);
    font-size: 12px;
    line-height: 1.6;
  }

  .dw .rh .rh-err {
    color: #B5473F;
  }

  .dw .rh .tier-label {
    margin-bottom: 8px;
    color: var(--lib-ink);
    font-size: 13px;
    font-weight: 600;
  }

  .dw .rh .rh-tier-gap {
    margin-top: 14px;
  }

  .dw .rh .seg {
    display: flex;
    width: fit-content;
    max-width: 100%;
    overflow: hidden;
    border: 1px solid var(--lib-line);
    border-radius: 10px;
    background: #fff;
  }

  .dw .rh .seg span {
    padding: 7px 14px;
    border-right: 1px solid var(--lib-line);
    color: var(--lib-muted);
    font-size: 13px;
    white-space: nowrap;
  }

  .dw .rh .seg span:last-child {
    border-right: 0;
  }

  .dw .rh .seg span:hover {
    background: #F7F6F3;
    color: var(--lib-ink);
  }

  .dw .rh .seg span.on {
    background: var(--lib-soft);
    color: var(--lib-accent-ink);
    font-weight: 600;
  }

  .dw .rh .rh-recent {
    margin-top: 24px;
  }

  .dw .rh .rh-recent-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 10px;
  }

  .dw .rh .rh-h2 {
    margin: 0;
    color: var(--lib-ink);
    font-size: 22px;
    font-weight: 600;
  }

  .dw .rh .rh-recent-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 12px;
  }

  .dw .rh .rh-card {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 14px 16px;
    border: 1px solid var(--lib-line);
    border-radius: 14px;
    background: #fff;
    color: var(--lib-ink);
    box-shadow: var(--lib-shadow);
    text-align: left;
    font: inherit;
    cursor: pointer;
    transition: border-color 0.15s ease, box-shadow 0.15s ease;
  }

  .dw .rh .rh-card:hover {
    border-color: #C9C2EE;
    box-shadow: 0 4px 14px rgba(52, 52, 61, 0.08);
  }

  .dw .rh .rh-card:focus-visible {
    outline: 2px solid var(--lib-accent);
    outline-offset: 2px;
  }

  .dw .rh .rh-card-name {
    min-height: 2.9em;
    display: -webkit-box;
    overflow: hidden;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    color: var(--lib-ink);
    font-size: 14px;
    font-weight: 600;
    line-height: 1.45;
    overflow-wrap: anywhere;
    white-space: normal;
  }

  .dw .rh .rh-card-meta {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }

  .dw .rh .rh-card .chip {
    flex: none;
    padding: 2px 9px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 500;
    line-height: 1.5;
    white-space: nowrap;
  }

  .dw .rh .rh-card .chip:not(.ok):not(.fail):not(.warn):not(.blue) {
    background: #F0EFEC;
    color: var(--lib-muted);
  }

  /* 最近读过：纵向大卡（封面 + 标题 + 一行核心状态） */
  .dw .rh .rh-recent-list {
    display: flex;
    flex-direction: column;
    gap: 12px;
  }

  .dw .rh .rh-paper {
    display: flex;
    align-items: center;
    gap: 18px;
    width: 100%;
    padding: 14px 20px 14px 14px;
    border: 1px solid var(--lib-line);
    border-radius: 14px;
    background: #fff;
    color: var(--lib-ink);
    box-shadow: var(--lib-shadow);
    text-align: left;
    font: inherit;
    cursor: pointer;
    transition: border-color 0.15s ease, box-shadow 0.15s ease;
  }

  .dw .rh .rh-paper:hover {
    border-color: #C9C2EE;
    box-shadow: 0 4px 14px rgba(52, 52, 61, 0.08);
  }

  .dw .rh .rh-paper:focus-visible {
    outline: 2px solid var(--lib-accent);
    outline-offset: 2px;
  }

  .dw .rh .rh-paper-body {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: 8px;
    min-width: 0;
  }

  .dw .rh .rh-paper-title {
    display: -webkit-box;
    overflow: hidden;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    color: var(--lib-ink);
    font-size: 18px;
    font-weight: 600;
    line-height: 1.45;
    overflow-wrap: anywhere;
  }

  .dw .rh .rh-paper-meta {
    display: flex;
    align-items: center;
    gap: 10px;
    min-height: 20px;
    color: var(--lib-muted);
    font-size: 13px;
    line-height: 1.5;
  }

  .dw .rh .rh-paper-page {
    color: var(--lib-muted);
  }

  .dw .rh .rh-paper-state {
    flex: none;
    color: var(--lib-accent-ink);
    font-weight: 500;
  }

  .dw .rh .rh-paper-state.is-fail {
    color: #B5473F;
  }

  .dw .rh .rh-paper-bar {
    flex: none;
    width: 120px;
    height: 4px;
    overflow: hidden;
    border-radius: 999px;
    background: var(--lib-soft);
  }

  .dw .rh .rh-paper-bar i {
    display: block;
    height: 100%;
    border-radius: 999px;
    background: var(--lib-accent);
  }

  .dw .rh .rh-paper-go {
    flex: none;
    color: #B6B2C0;
    font-size: 18px;
    line-height: 1;
  }

  .dw .rh .rh-paper:hover .rh-paper-go {
    color: var(--lib-accent-ink);
  }

  .dw .rh .rh-error {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px 12px;
    margin: 16px 0 0;
    padding: 12px 16px;
    border: 1px solid #F0D5D2;
    border-radius: 14px;
    background: #FDF6F5;
    color: #B5473F;
    font-size: 13px;
  }

  .dw .rh .rh-error .btn {
    margin-left: auto;
  }

  .dw .rh .rh-empty {
    margin-top: 16px;
    padding: 20px 16px;
    border: 0;
    border-radius: 0;
    background: transparent;
    color: var(--lib-muted);
    font-size: 16px;
    line-height: 1.6;
    text-align: center;
  }
}
</style>
