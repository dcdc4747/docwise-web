<template>
  <!-- 一轮回答的展示态：证据状态 / 出处页码 / 检索降级（D5，契约 §10） -->
  <div class="st1-answer" :data-answer-kind="view.answer.kind">
    <div :class="['st1-status', 'st1-status--' + view.answer.tone]">
      <span class="st1-status-label">{{ view.answer.label }}</span>
      <span v-if="view.answer.hint" class="st1-status-hint">{{ view.answer.hint }}</span>
    </div>

    <div
      v-if="view.retrieval.degraded"
      class="st1-degraded"
      data-role="retrieval-degraded"
    >
      <b>{{ view.retrieval.label }}</b>
      <span>{{ view.retrieval.detail }}</span>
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
  </div>
</template>

<script setup>
import { computed } from 'vue'

import { buildAnswerView } from '../stage1Status'

const props = defineProps({
  /** 一轮回答（`useAgent` 的 turn 对象；缺字段时按未核验/无出处推导）。 */
  turn: { type: Object, default: () => ({}) },
  /** 当前文献的取字方式：`text_source="ocr"` 时出处按 `ocr_unverified` 展示。 */
  textSource: { type: String, default: '' },
})

const view = computed(() => buildAnswerView(props.turn, { textSource: props.textSource }))
</script>
