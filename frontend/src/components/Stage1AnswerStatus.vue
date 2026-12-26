<template>
  <!-- 一轮回答的展示态：证据状态 / 出处页码 / 检索降级（D5，契约 §10） -->
  <div class="st1-answer" :class="{ 'st1-answer--compact': compact }" :data-answer-kind="view.answer.kind">
    <!-- 默认紧凑态：一行状态 + 去重页码；完整明细折叠在下方，不把 12 张「未核验」卡片铺满回答区 -->
    <div v-if="compact" class="st1-compact">
      <span :class="['st1-status', 'st1-status--' + view.answer.tone]">
        <span class="st1-status-label">{{ view.answer.label }}</span>
      </span>
      <span v-if="compactPages.length" class="st1-pages">
        <span v-for="p in compactPages" :key="p" class="st1-page">{{ p }}</span>
        <span v-if="morePages" class="st1-pages-more">共 {{ view.evidence.length }} 处</span>
      </span>
    </div>

    <details class="st1-details" :open="!compact">
      <summary v-if="compact" class="st1-details-sum">出处明细</summary>
      <div class="st1-details-body">
        <div :class="['st1-status', 'st1-status--' + view.answer.tone]">
          <span class="st1-status-label">{{ view.answer.label }}</span>
          <span v-if="view.answer.hint" class="st1-status-hint">{{ view.answer.hint }}</span>
        </div>

        <div
          v-if="view.verification"
          class="st1-verification"
          :class="'st1-verification--' + view.verification.tone"
          :data-status="view.verification.status"
          data-role="table-verification"
        >
          <b class="st1-verification-label">{{ view.verification.label }}</b>
          <span class="st1-verification-hint">{{ view.verification.hint }}</span>
          <span
            v-if="view.verification.requestedTables.length"
            class="st1-verification-tables"
          >指定：{{ tableList(view.verification.requestedTables) }}</span>
          <span
            v-if="view.verification.citedTables.length"
            class="st1-verification-tables"
          >引用：{{ tableList(view.verification.citedTables) }}</span>
          <span
            v-if="view.verification.matchedBodyTables.length"
            class="st1-verification-tables"
          >命中表体：{{ tableList(view.verification.matchedBodyTables) }}</span>
        </div>

        <div
          v-if="view.retrieval.degraded"
          class="st1-degraded"
          data-role="retrieval-degraded"
        >
          <b>{{ view.retrieval.label }}</b>
          <span>{{ view.retrieval.detail }}</span>
        </div>
        <div
          v-else-if="view.retrieval.usedLabel"
          class="st1-retrieval"
          data-role="retrieval-status"
          :data-used="view.retrieval.used"
        >
          <span class="st1-retrieval-label">{{ view.retrieval.usedLabel }}</span>
        </div>

        <ul v-if="view.evidence.length" class="st1-evidence">
          <li
            v-for="(ev, idx) in view.evidence"
            :key="ev.blockId + '-' + idx"
            :class="['st1-evidence-item', 'st1-evidence-item--' + ev.tone]"
            :data-status="ev.status"
          >
            <span class="st1-evidence-page">{{ ev.pageLabel }}</span>
            <span class="st1-evidence-status">{{ ev.statusLabel }}</span>
            <span v-if="ev.sourceLabel" class="st1-evidence-source">{{ ev.sourceLabel }}</span>
          </li>
        </ul>

        <ul
          v-if="view.chunkStatuses.length"
          class="st1-chunks"
          data-role="chunk-status"
        >
          <li
            v-for="(chunk, idx) in view.chunkStatuses"
            :key="chunk.chunkKey || chunk.blockId + '-' + idx"
            class="st1-chunk-item"
            :data-chunk-type="chunk.chunkType || ''"
          >
            <span v-if="chunk.chunkType" class="st1-chunk-type">{{ chunk.chunkType }}</span>
            <span v-if="chunk.tableNumber" class="st1-chunk-table">Table {{ chunk.tableNumber }}</span>
            <span v-if="chunk.page" class="st1-chunk-page">第 {{ chunk.page }} 页</span>
            <span v-if="chunk.evidenceStatus" class="st1-chunk-status">{{ chunkStatusLabel(chunk.evidenceStatus) }}</span>
            <span v-if="'locked' in chunk" class="st1-chunk-lock">{{ chunk.locked ? '已锁定' : '未锁定' }}</span>
            <span v-if="'revision' in chunk" class="st1-chunk-rev">修订 {{ chunk.revision }}</span>
            <span v-if="chunk.indexState" class="st1-chunk-index">索引 {{ chunk.indexState }}</span>
          </li>
        </ul>
      </div>
    </details>
  </div>
</template>

<script setup>
import { computed } from 'vue'

import { buildAnswerView, evidenceStatusLabel } from '../stage1Status'

function tableList(values) {
  return values.map((item) => `Table ${item}`).join(' / ')
}

function chunkStatusLabel(status) {
  return evidenceStatusLabel(status) || String(status || '')
}

const props = defineProps({
  /** 一轮回答（`useAgent` 的 turn 对象；缺字段时按未核验/无出处推导）。 */
  turn: { type: Object, default: () => ({}) },
  /** 当前文献的取字方式：`text_source="ocr"` 时出处按 `ocr_unverified` 展示。 */
  textSource: { type: String, default: '' },
  /** 紧凑态：主回答区只展示一行状态 + 去重页码，完整明细折叠。 */
  compact: { type: Boolean, default: false },
})

const view = computed(() => buildAnswerView(props.turn, { textSource: props.textSource }))

const compactPages = computed(() => {
  const seen = []
  for (const ev of view.value.evidence || []) {
    const label = ev.pageLabel || ''
    if (label && !seen.includes(label)) seen.push(label)
  }
  return seen.slice(0, 5)
})

const morePages = computed(() => {
  const all = new Set((view.value.evidence || []).map((ev) => ev.pageLabel || ''))
  all.delete('')
  return all.size > compactPages.value.length
})
</script>

<style scoped>
.st1-compact {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 10px;
  margin-top: 4px;
}
.st1-compact .st1-status {
  margin: 0;
  padding: 0;
  border: 0;
  background: transparent;
}
.st1-compact .st1-status-label {
  font-size: 12.5px;
  font-weight: 500;
  color: #777782;
}
.st1-pages {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.st1-page {
  padding: 2px 8px;
  border: 1px solid #E7E5E1;
  border-radius: 6px;
  background: #FBFAF8;
  color: #5E569E;
  font-size: 12.5px;
  line-height: 1.5;
}
.st1-pages-more {
  color: #8A8A93;
  font-size: 12px;
}
.st1-details-sum {
  margin-top: 6px;
  color: #777782;
  font-size: 12.5px;
  cursor: pointer;
}
.st1-details-body {
  margin-top: 8px;
}
</style>
