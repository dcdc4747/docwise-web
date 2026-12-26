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
            按文献查看分块内容、提交扫描页与图表的补读任务。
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
          placeholder="输入正整数文档编号"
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
        未指定文献（查看分块需先填文献编号；补读任务可直接列出全部）
      </span>
    </div>

    <!-- W1 / F-08：没带上下文也没填编号时，给一条真能走的出口，而不是只留一行灰字 -->
    <EmptyState
      v-if="!appliedDocumentId && readerCtx"
      class="wk-ctx-empty"
      title="已带入当前文献"
      :description="`文档编号 ${readerCtx.taskId}${readerCtx.filename ? '（' + readerCtx.filename + '）' : ''}——点下面按钮打开块管理。`"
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
.wk-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 18px 20px 28px;
  max-width: 1200px;
  margin: 0 auto;
}
.wk-page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.wk-page-title-row {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}
.wk-page-title {
  margin: 0;
  font-size: 21px;
}
.wk-page-sub {
  margin: 4px 0 0;
  color: var(--muted, #6b7280);
  font-size: 13px;
}
.wk-doc-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 10px;
  padding: 12px;
  border: 1px solid var(--line, #e5e7eb);
  border-radius: var(--r-md, 10px);
  background: var(--surface, #fff);
}
.wk-doc-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12.5px;
  color: var(--muted, #6b7280);
}
.wk-doc-input {
  min-height: 32px;
  width: 180px;
  padding: 5px 8px;
  border: 1px solid var(--line, #e5e7eb);
  border-radius: var(--r-sm, 6px);
  background: var(--surface, #fff);
  color: var(--ink, #1f2329);
  font: inherit;
  font-size: 13px;
}
.wk-doc-error {
  color: var(--danger-ink, #a01f1f);
  font-size: 12.5px;
}
.wk-doc-current {
  color: var(--muted, #6b7280);
  font-size: 12.5px;
}
.wk-tabs {
  display: flex;
  gap: 4px;
  border-bottom: 1px solid var(--line, #e5e7eb);
}
.wk-tab {
  appearance: none;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  padding: 8px 12px;
  color: var(--muted, #6b7280);
  font: inherit;
  font-size: 14px;
  cursor: pointer;
}
.wk-tab.on {
  color: var(--accent, #3d5296);
  border-bottom-color: var(--accent, #3d5296);
  font-weight: 600;
}
.wk-tab-panel {
  padding: 14px;
  border: 1px solid var(--line, #e5e7eb);
  border-radius: var(--r-md, 10px);
  background: var(--surface, #fff);
}
.wk-ctx-empty {
  margin: 0;
}
@media (max-width: 720px) {
  .wk-page {
    padding: 12px 12px 24px;
  }
  .wk-page-title-row {
    flex-direction: column;
  }
}
</style>
