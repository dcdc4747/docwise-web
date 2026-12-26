<template>
  <!-- 自跑模式：不登录取数也能把三种状态看全（`:demo="true"` 或 URL 带 `demo=mock`）。
       组件不许变成"必须接真接口才看得见"的东西 —— 那样样式评审与截图验收都没法做。 -->
  <div v-if="showDemo" class="mat-demo">
    <MaterialCard v-for="sample in DEMO_MATERIALS" :key="sample.id" :material="sample" />
  </div>

  <article v-else-if="material" class="mat-card" :class="stateClass">
    <!-- 软删态：状态钉在最上面一行，一眼可辨（不隐藏 —— 7 天撤销窗口要靠它） -->
    <p v-if="isDeleted" class="mat-badge">已删除 · 7 天内可撤销</p>

    <!-- 出处：轻量一行（来源名 · 第 X 页），点它回跳原文；不再在卡底把引文重复一遍。
         ⭐ 全站唯一形态仍是 `CiteChip`；这里只传来源与页码，引文由卡身自己展示。 -->
    <div v-if="canJump" class="mat-cite">
      <CiteChip :cites="cite" @locate="emit('locate', material)" />
    </div>
    <div v-else class="mat-cite mat-frozen" inert>
      <CiteChip :cites="cite" />
    </div>

    <!-- 备注当作这张卡的一句话摘要（有才显示） -->
    <p v-if="noteText" class="mat-note">{{ noteText }}</p>

    <!-- 正文：有译文时译文为主、原文收进「原文」展开；没有译文就直接显示原文 -->
    <p class="mat-quote">{{ primaryText }}</p>
    <button
      v-if="hasTranslation"
      type="button"
      class="mat-orig-toggle"
      :aria-expanded="showOriginal ? 'true' : 'false'"
      @click="showOriginal = !showOriginal"
    >
      {{ showOriginal ? '收起原文' : '原文' }}
    </button>
    <p v-if="hasTranslation && showOriginal" class="mat-orig">{{ originalText }}</p>

    <HonestNote
      v-if="isOrphan"
      text="源文献已删除，仅存快照（出处为创建时深拷贝，引用照常成立）"
    />

    <div v-if="isDeleted" class="mat-ops">
      <button type="button" class="btn mat-restore" @click="emit('restore', material)">
        撤销删除
      </button>
    </div>
  </article>
</template>

<script setup>
/**
 * 素材卡 —— M2 的"证据快照"卡片（issue #110 / 任务卡：卡②）。
 *
 * 交付物是**一个组件**，不是素材库页：页面装配（"素材从哪来"）归外壳负责人。
 *
 * 三条不能改的东西：
 * ① ⚠️ **快照就是快照**：`text_quote` / `translated_quote` / `page` / `source_name` 全是
 *    创建时深拷贝进 `Material` 的（契约 §2.4）。组件**只显示服务端给的值，不自己拼、不 JOIN
 *    `tasks` 拿名字** —— 那样"删掉源任务后素材卡仍显示出处"这条 M2 判据当场失效。
 * ② ⚠️ **三个状态必须一眼可辨**：正常 / **源文献已删（`task_id` 为 null）** / 软删（`deleted_at` 非空）。
 *    中间那一态是本卡的原始判据，用的是统一形态 `HonestNote`（中性灰，不是红黄）。
 * ③ ⚠️ **卡片本身不是按钮**：整卡做 `<button>` 会与里面的 `CiteChip`（真 `<button>`）
 *    套成非法嵌套、读屏也念不清。所以根是 `<article>`，**可交互的只有两个原生 `<button>`**：
 *    出处芯片（回跳）与撤销删除 —— 键盘可达、`div + @click` 一个都不用。
 *
 * 出处口径照全站硬约定：**只说「第 X 页 ·「这一句的开头…」」，永远不说"第 Y 段"**
 * （`CiteChip` 已经钉住，本组件不碰页码、不补段号）。
 */
import { materialNoteText, mathText } from '../materialsText'
import { computed, ref } from 'vue'

import CiteChip from './CiteChip.vue'
import HonestNote from './HonestNote.vue'

const props = defineProps({
  /** 契约 §2.4 的 `Material` 对象（**服务端快照**）。自跑模式下可不传。 */
  material: { type: Object, default: null },
  /** 自跑模式：渲染三种状态的示例数据（等价于 URL 带 `demo=mock`）。 */
  demo: { type: Boolean, default: false },
})

/** `locate` 带出**整份 material**（页面拿 `task_id` + `block_id` + `text_quote` 去走现有 `traceTo`）；
 *  `restore` 是软删态的"撤销删除"，真正的撤销请求归素材库页发。 */
const emit = defineEmits(['locate', 'restore'])

/** URL 里的 `demo=mock`（哈希路由下 query 可能落在 hash 里，两处都看）。 */
function demoFromUrl() {
  if (typeof window === 'undefined' || !window.location) return false
  const target = `${window.location.search || ''}&${window.location.hash || ''}`
  return /(?:^|[?&])demo=mock(?:&|$)/.test(target)
}

const showDemo = computed(() => props.demo || demoFromUrl())

/** 空白压平 + 数学字体归一化：PDF 块里带换行，卡片上按一行文字摆；数学字母（𝐴/𝑚/𝜅）NFKC 回普通字母避免缺字形。 */
function flat(value) {
  return mathText(value)
}

const originalText = computed(() => flat(props.material?.text_quote))
const translatedText = computed(() => flat(props.material?.translated_quote))
/** 有译文 → 译文当主文案、原文折叠；中文文献没有译文 → 原文直接当主文案。 */
const hasTranslation = computed(() => Boolean(translatedText.value))
const primaryText = computed(() => translatedText.value || originalText.value)
const noteText = computed(() => materialNoteText(props.material?.note))
const showOriginal = ref(false)

/** 软删（`deleted_at` 非空）：还在，但已不在正常列表里。 */
const isDeleted = computed(() => Boolean(props.material?.deleted_at))
/** ⭐ 源文献已删（`task_id` 为 null）且自己没被软删 —— M2 判据的那一态。 */
const isOrphan = computed(() => !isDeleted.value && props.material?.task_id == null)
/** 只有拿得到 `task_id` 才谈得上"回跳原文"；否则不装成活链。 */
const canJump = computed(() => props.material?.task_id != null)

const stateClass = computed(() => ({
  'is-orphan': isOrphan.value,
  'is-deleted': isDeleted.value,
}))

/** 出处芯片的输入：**只搬快照字段**，一个都不补。
 *  引文不再塞进芯片（卡身已经完整展示），避免同一句话在卡片里出现两遍。 */
const cite = computed(() => ({
  source_name: props.material?.source_name,
  page: props.material?.page,
  quote: '',
  block_id: props.material?.block_id,
  task_id: props.material?.task_id,
}))

/** 三种状态的示例（形状与 `frontend/src/mock/contract.js` 的 `materials` 一致）。 */
const DEMO_MATERIALS = [
  {
    id: 1,
    text_quote: '（示例）读者信任一个答案，取决于能否跳回它出处的那句话。',
    translated_quote: 'Readers trust an answer when they can jump back to the sentence it came from.',
    page: 3,
    source_name: '示例文献.pdf',
    note: '选题依据',
    task_id: 42,
    block_id: 'p2_b7',
    deleted_at: null,
    created_at: '2026-10-15T02:00:00+00:00',
  },
  {
    id: 2,
    text_quote: '（示例）这条素材卡的源文献已被删除，只剩快照。',
    translated_quote: null,
    page: 11,
    source_name: '已删除的文献.pdf',
    note: null,
    task_id: null,
    block_id: null,
    deleted_at: null,
    created_at: '2026-10-15T02:00:00+00:00',
  },
  {
    id: 3,
    text_quote: '（示例）我删掉的这条还在 7 天撤销窗口里。',
    translated_quote: null,
    page: 5,
    source_name: '示例文献.pdf',
    note: null,
    task_id: 42,
    block_id: 'p4_b2',
    deleted_at: '2026-10-15T03:00:00+00:00',
    created_at: '2026-10-15T02:00:00+00:00',
  },
]
</script>

<style scoped>
/* 素材卡：出处一行（可点回原文）→ 一句话摘要 → 主引文（有译文用译文，原文折叠） */
.mat-card {
  gap: 8px;
  padding: 16px 18px;
  border: 1px solid #E7E5E1;
  border-radius: 14px;
  background: #FFFFFF;
  box-shadow: 0 1px 2px rgba(52, 52, 61, 0.04);
  transition: border-color 140ms ease, box-shadow 140ms ease;
}
.mat-card:hover {
  border-color: #D5CFEE;
  box-shadow: 0 4px 14px rgba(52, 52, 61, 0.06);
}
.mat-badge {
  margin: 0;
  color: #8A5202;
  font-size: 12px;
  font-weight: 600;
}
.mat-cite {
  display: flex;
  min-width: 0;
}
.mat-card .mat-cite :deep(.cite-stack) {
  min-width: 0;
  max-width: 100%;
}
.mat-card .mat-cite :deep(.cite-chip) {
  display: inline-flex;
  align-items: center;
  gap: 0;
  max-width: 100%;
  padding: 0;
  border: 0;
  border-radius: 0;
  background: transparent;
  color: #777782;
  font-size: 12.5px;
  line-height: 1.5;
  box-shadow: none;
  cursor: pointer;
}
.mat-card .mat-cite :deep(.cite-chip:hover) {
  color: #5E569E;
}
.mat-card .mat-cite :deep(.cite-chip .cite-src) {
  min-width: 0;
  overflow: hidden;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.mat-card .mat-cite :deep(.cite-chip .cite-page) {
  flex: 0 0 auto;
  white-space: nowrap;
}
.mat-card .mat-frozen :deep(.cite-chip),
.mat-card .mat-frozen :deep(.cite-chip:hover) {
  color: #A0A0AA;
  cursor: default;
}
.mat-note {
  margin: 0;
  color: #655CA8;
  font-size: 12.5px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.mat-quote {
  margin: 2px 0 0;
  color: #34343D;
  font-family: inherit;
  font-size: 14.5px;
  line-height: 1.75;
  overflow-wrap: anywhere;
}
.mat-orig-toggle {
  align-self: flex-start;
  margin-top: -2px;
  padding: 2px 0;
  border: 0;
  background: transparent;
  color: #8A8A93;
  font: inherit;
  font-size: 12px;
  line-height: 1.5;
  cursor: pointer;
}
.mat-orig-toggle:hover {
  color: #5E569E;
}
.mat-orig-toggle:focus-visible {
  outline: 2px solid #8B83C9;
  outline-offset: 2px;
  border-radius: 4px;
}
.mat-orig {
  margin: 0;
  padding: 8px 10px;
  border-left: 2px solid #E4E1DB;
  border-radius: 0 6px 6px 0;
  background: #FAF9F7;
  color: #777782;
  font-size: 12.5px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}
.mat-ops {
  display: flex;
  gap: 8px;
}
</style>
