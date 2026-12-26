<template>
  <section class="wk-page" aria-label="块与视觉任务">
    <header class="wk-page-head">
      <div class="wk-page-title-row">
        <button type="button" class="btn ghost sm" data-role="wk-back" @click="goBack">
          {{ readerCtx ? '← 返回阅读' : '← 我的论文' }}
        </button>
        <div>
          <h1 class="wk-page-title">块与视觉任务</h1>
          <p class="wk-page-sub">
            按文献查看分块内容，补读扫描页与图表。
          </p>
        </div>
      </div>
    </header>

    <div class="wk-doc-bar">
      <label class="wk-doc-field">
        <span>文档编号</span>
        <input
          v-model="documentInput"
          class="wk-doc-input"
          type="text"
          inputmode="numeric"
          aria-label="文档编号"
          placeholder="正整数"
          @keydown.enter="applyDocument"
        />
      </label>
      <button
        type="button"
        class="btn sm"
        data-role="wk-apply-document"
        @click="applyDocument"
      >
        应用文档编号
      </button>
      <span v-if="documentError" class="wk-doc-error" role="alert" data-role="wk-document-error">
        {{ documentError }}
      </span>
      <span v-else-if="appliedDocumentId" class="wk-doc-current" data-role="wk-current-document">
        当前文献：<template v-if="readerCtx && readerCtx.filename">{{ readerCtx.filename }} · </template>文档编号 {{ appliedDocumentId }}
      </span>
      <span v-else class="wk-doc-current">
        未指定文献（查看分块需先填编号）
      </span>
    </div>

    <!-- W1 / F-08：没带上下文也没填编号时，给一条真能走的出口，而不是只留一行灰字 -->
    <EmptyState
      v-if="!appliedDocumentId && readerCtx"
      class="wk-ctx-empty"
      title="已带入当前文献"
      :description="`文档编号 ${readerCtx.taskId}${readerCtx.filename ? '（' + readerCtx.filename + '）' : ''}`"
      action-text="打开当前文献的块管理"
      @action="applyReaderContext"
    />

    <div class="wk-tabs" role="tablist" aria-label="块与视觉任务切换">
      <button
        type="button"
        role="tab"
        class="wk-tab"
        :class="{ on: tab === 'chunks' }"
        data-role="wk-tab-chunks"
        :aria-selected="tab === 'chunks' ? 'true' : 'false'"
        @click="tab = 'chunks'"
      >
        块管理
      </button>
      <button
        type="button"
        role="tab"
        class="wk-tab"
        :class="{ on: tab === 'vision' }"
        data-role="wk-tab-vision"
        :aria-selected="tab === 'vision' ? 'true' : 'false'"
        @click="tab = 'vision'"
      >
        视觉任务
      </button>
    </div>

    <div v-if="tab === 'chunks'" class="wk-tab-panel" role="tabpanel" aria-label="块管理面板">
      <ChunkAdminPanel
        :document-id="appliedDocumentId"
        :legacy-blocks="legacyBlocks"
        :legacy-filename="legacyFilename"
        :legacy-loading="legacyLoading"
        :legacy-error="legacyError"
        :legacy-document-id="legacyDocumentId"
      />
    </div>
    <div v-else class="wk-tab-panel" role="tabpanel" aria-label="视觉任务面板">
      <VisionJobsPanel :document-id="appliedDocumentId" />
    </div>
  </section>
</template>

<script setup>
import { ref, watch } from 'vue'

import ChunkAdminPanel from '../components/ChunkAdminPanel.vue'
import EmptyState from '../components/EmptyState.vue'
import VisionJobsPanel from '../components/VisionJobsPanel.vue'
import { apiJson } from '../auth'
import { navigate } from '../router'
import { readReaderContext } from '../upgradeContext'
import { humanizeError } from '../userError'

/** W1 / F-07：从阅读页进来时带的当前文献上下文（sessionStorage；没有就是 null）。 */
const readerCtx = readReaderContext()

const documentInput = ref(readerCtx ? String(readerCtx.taskId) : '')
const appliedDocumentId = ref(readerCtx ? String(readerCtx.taskId) : '')
const documentError = ref('')
const tab = ref('chunks')

/**
 * 旧版块兜底（P0 返工）：演示库没有迁移 WeKnora v2（documents / retrieval_chunks 为空），
 * `/api/chunks` 对旧任务一律 document_not_found；而任务详情里仍有旧版 task_blocks（如 183 块）。
 * 页面不能一边报「文档不存在」一边显示 0 块、而详情说 183 块 —— 这里把同一份旧版块取来只读展示，
 * 口径与「详情」弹层完全一致（同一个 /api/tasks/{id}），并如实说明 v2 块管理需要先迁移/重建。
 */
const legacyBlocks = ref([])
const legacyFilename = ref(readerCtx ? readerCtx.filename : '')
const legacyLoading = ref(false)
const legacyError = ref('')
const legacyDocumentId = ref('')

/**
 * 兜底分块按「当前应用的文档编号」拉取（不再只限阅读上下文那一篇）：
 * 用户在页面上手动输入编号也能看到该编号对应的真实分块，且带序号防竞态串显。
 */
let legacySeq = 0
async function loadLegacyBlocks() {
  const docId = String(appliedDocumentId.value || '').trim()
  if (!docId) {
    legacySeq += 1
    legacyBlocks.value = []
    legacyDocumentId.value = ''
    legacyError.value = ''
    return
  }
  const seq = ++legacySeq
  legacyLoading.value = true
  legacyError.value = ''
  try {
    const data = await apiJson(`/api/tasks/${docId}`)
    if (seq !== legacySeq) return
    legacyBlocks.value = Array.isArray(data && data.blocks) ? data.blocks : []
    legacyDocumentId.value = docId
    if (data && data.filename) legacyFilename.value = data.filename
  } catch (err) {
    if (seq !== legacySeq) return
    legacyBlocks.value = []
    legacyDocumentId.value = ''
    legacyError.value = humanizeError(err, '这篇文献的分块暂时读取不到')
  } finally {
    if (seq === legacySeq) legacyLoading.value = false
  }
}

watch(appliedDocumentId, loadLegacyBlocks, { immediate: true })

function applyReaderContext() {
  if (!readerCtx) return
  documentInput.value = String(readerCtx.taskId)
  documentError.value = ''
  appliedDocumentId.value = String(readerCtx.taskId)
}

function applyDocument() {
  const raw = String(documentInput.value ?? '').trim()
  if (!raw) {
    appliedDocumentId.value = ''
    documentError.value = ''
    return
  }
  if (!/^\d+$/.test(raw) || Number(raw) < 1) {
    documentError.value = '文档编号必须是正整数'
    return
  }
  documentError.value = ''
  appliedDocumentId.value = String(Number(raw))
}

/** W1 / F-08：有阅读上下文就回原文献（#/read/:taskId），没有才回库页。 */
function goBack() {
  if (readerCtx && readerCtx.taskId) navigate('read', { taskId: readerCtx.taskId })
  else navigate('library')
}
</script>

<style scoped>
/* 块与视觉任务 · 视觉升级（对话4/4）：只改呈现，不动取数、兜底与页签逻辑。 */
@media (min-width: 1024px) {
  :global(.dw .dw-main > .screen-weknora) { flex: 1 0 auto; display: flex; flex-direction: column; }
}
.wk-page {
  --ax-bg: #F7F6F3;
  --ax-surface: #FFFFFF;
  --ax-accent: #8B83C9;
  --ax-accent-ink: #5E569E;
  --ax-accent-soft: #EEEBFA;
  --ax-accent-line: #D6CFF1;
  --ax-ink: #34343D;
  --ax-ink-2: #777782;
  --ax-line: #E7E5E1;
  --ax-line-soft: #EFEDE9;
  --ax-r-btn: 10px;
  --ax-r-card: 14px;
  --ax-r-input: 9px;
  --ax-shadow-1: 0 1px 2px rgba(52, 52, 61, 0.04);
  --ax-shadow-2: 0 6px 20px rgba(52, 52, 61, 0.06);

  flex: 1 0 auto;
  width: 100%;
  max-width: none;
  margin: 0;
  gap: 14px;
  padding: 24px max(24px, calc((100% - 1120px) / 2)) 40px;
  background: var(--ax-bg);
  color: var(--ax-ink);
}
.wk-page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.wk-page-title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}
.wk-page-title-row .btn {
  display: inline-flex;
  align-items: center;
  height: 32px;
  padding: 0 12px;
  border: 1px solid var(--ax-line);
  border-radius: var(--ax-r-btn);
  background: var(--ax-surface);
  color: #5A5A66;
  font-size: 13px;
  cursor: pointer;
  transition: background-color 120ms ease, border-color 120ms ease, color 120ms ease;
}
.wk-page-title-row .btn:hover { background: #F4F2EE; border-color: #DBD7D0; color: var(--ax-ink); }
.wk-page-title {
  margin: 0;
  font-size: 24px;
  font-weight: 650;
  line-height: 1.3;
  letter-spacing: -0.015em;
  color: var(--ax-ink);
}
.wk-page-sub {
  margin: 6px 0 0;
  font-size: 13px;
  line-height: 1.65;
  color: var(--ax-ink-2);
}

.wk-doc-bar {
  align-items: flex-end;
  gap: 10px;
  padding: 14px 16px;
  background: var(--ax-surface);
  border: 1px solid var(--ax-line);
  border-radius: var(--ax-r-card);
  box-shadow: var(--ax-shadow-1);
}
.wk-doc-field {
  gap: 6px;
  min-width: 0;
  font-size: 12.5px;
  color: var(--ax-ink-2);
}
.wk-doc-input {
  width: 200px;
  min-height: 36px;
  padding: 0 10px;
  border: 1px solid var(--ax-line);
  border-radius: var(--ax-r-input);
  background: var(--ax-surface);
  color: var(--ax-ink);
  font: inherit;
  font-size: 13.5px;
  transition: border-color 120ms ease, box-shadow 120ms ease;
}
.wk-doc-input:hover { border-color: #D6D2CA; }
.wk-doc-input:focus-visible {
  outline: none;
  border-color: var(--ax-accent);
  box-shadow: 0 0 0 3px rgba(139, 131, 201, 0.18);
}
.wk-doc-bar .btn {
  display: inline-flex;
  align-items: center;
  height: 36px;
  padding: 0 14px;
  border: 1px solid var(--ax-accent-line);
  border-radius: var(--ax-r-btn);
  background: var(--ax-accent-soft);
  color: var(--ax-accent-ink);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  transition: background-color 120ms ease, border-color 120ms ease;
}
.wk-doc-bar .btn:hover { background: #E4DFF7; border-color: var(--ax-accent); }
.wk-doc-error { color: #A8443E; font-size: 12.5px; }
.wk-doc-current { color: var(--ax-ink-2); font-size: 12.5px; line-height: 1.6; }

.wk-tabs {
  display: inline-flex;
  align-self: flex-start;
  gap: 2px;
  padding: 3px;
  border: 1px solid var(--ax-line);
  border-radius: 12px;
  background: #F0EFEC;
}
.wk-tab {
  height: 34px;
  padding: 0 16px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: var(--ax-ink-2);
  font-size: 13.5px;
  line-height: 1;
  cursor: pointer;
  transition: background-color 120ms ease, color 120ms ease, box-shadow 120ms ease;
}
.wk-tab:hover { color: var(--ax-ink); }
.wk-tab.on {
  background: var(--ax-surface);
  color: var(--ax-accent-ink);
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(52, 52, 61, 0.08);
}
.wk-tab-panel {
  padding: 16px;
  background: var(--ax-surface);
  border: 1px solid var(--ax-line);
  border-radius: var(--ax-r-card);
  box-shadow: var(--ax-shadow-1);
}
.wk-ctx-empty {
  margin: 0;
  padding: 18px 16px;
  background: var(--ax-surface);
  border: 1px solid var(--ax-line);
  border-radius: var(--ax-r-card);
  box-shadow: var(--ax-shadow-1);
}
.wk-page :deep(.empty-title) { font-size: 16px; color: var(--ax-ink); }
.wk-page :deep(.empty-desc) { font-size: 13px; color: var(--ax-ink-2); }
.wk-page :deep(.empty-action) {
  height: 34px;
  padding: 0 14px;
  border-radius: var(--ax-r-btn);
  background: var(--ax-accent);
  border-color: var(--ax-accent);
  color: #fff;
  font-size: 13px;
  font-weight: 600;
}
</style>
