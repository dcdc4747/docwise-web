<template>
  <section class="wk-page" aria-label="块与视觉任务">
    <header class="wk-page-head">
      <div class="wk-page-title-row">
        <button type="button" class="btn ghost sm" data-role="wk-back" @click="goBack">
          ← 我的论文
        </button>
        <div>
          <h1 class="wk-page-title">块与视觉任务</h1>
          <p class="wk-page-sub">
            WeKnora v2 的块管理与视觉补读任务；按文档编号查看，不改写翻译或 OCR 流程。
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
        当前文档：{{ appliedDocumentId }}
      </span>
      <span v-else class="wk-doc-current">未指定文档（块管理需要文档编号；视觉任务可列出全部任务）</span>
    </div>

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
      <ChunkAdminPanel :document-id="appliedDocumentId" />
    </div>
    <div v-else class="wk-tab-panel" role="tabpanel" aria-label="视觉任务面板">
      <VisionJobsPanel :document-id="appliedDocumentId" />
    </div>
  </section>
</template>

<script setup>
import { ref } from 'vue'

import ChunkAdminPanel from '../components/ChunkAdminPanel.vue'
import VisionJobsPanel from '../components/VisionJobsPanel.vue'
import { navigate } from '../router'

const documentInput = ref('')
const appliedDocumentId = ref('')
const documentError = ref('')
const tab = ref('chunks')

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

function goBack() {
  navigate('library')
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
@media (max-width: 720px) {
  .wk-page {
    padding: 12px 12px 24px;
  }
  .wk-page-title-row {
    flex-direction: column;
  }
}
</style>
