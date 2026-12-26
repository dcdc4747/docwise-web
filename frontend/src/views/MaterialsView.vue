<template>
  <!-- 「素材库」一屏（E2 · 契约 N13）。
       这一屏存在的理由：素材卡**已经能存**（三处入口），但除了写作页左栏没有地方能**按集合/标签找**——
       聚合了却查不了，等于资产只剩一半。
       ⚠️ 三条口径：筛选靠后端（N13 的 `?collection_id?`/`&tag?`，按**源文献**所属筛，前端不重算）；
       空态分"真空"与"筛空"两种；出错**如实说、不拿假数据顶**。 -->
  <section class="mats">
    <header class="mats-top">
      <div>
        <h1 class="mats-t">素材库</h1>
        <p class="mats-sub">
          从文献存下的段落；按<strong>源文献</strong>的集合 / 标签筛选。
        </p>
      </div>
      <div class="mats-ops">
        <span class="mats-count">{{ countsText(items.length, { hasFilters }) }}</span>
        <button type="button" class="btn ghost sm mats-reload" @click="load">刷新</button>
      </div>
    </header>

    <div class="mats-filters">
      <label class="mats-field">
        <span>集合</span>
        <select v-model="collectionId" class="mats-select mats-collection" @change="load">
          <option value="">全部集合</option>
          <option v-for="c in collections" :key="c.id" :value="String(c.id)">
            {{ c.name }}（{{ c.doc_count }}）
          </option>
        </select>
      </label>
      <label class="mats-field">
        <span>标签</span>
        <select v-model="tag" class="mats-select mats-tag" @change="load">
          <option value="">全部标签</option>
          <option v-for="t in tags" :key="t.id" :value="t.name">
            {{ t.name }}（{{ t.doc_count }}）
          </option>
        </select>
      </label>
      <button
        v-if="hasFilters"
        type="button"
        class="btn ghost sm mats-clear"
        @click="clearFilters"
      >
        清空筛选
      </button>
      <span class="mats-current" :class="{ 'is-on': hasFilters }">{{ filtersText({ collectionName, tag }) }}</span>
    </div>

    <!-- 筛选项取不到：不影响看素材，但**要说清为什么下拉是空的**（不假装"你还没有集合"） -->
    <HonestNote v-if="filtersNote" class="mats-filters-note" :text="filtersNote" />
    <div v-if="materialsError" class="mats-error-row">
      <HonestNote class="mats-error" :text="materialsError" />
      <button type="button" class="btn sm mats-retry" @click="load">重试</button>
    </div>

    <p v-if="loading" class="mats-loading">正在读素材卡…</p>

    <p v-else-if="!items.length && !materialsError" class="mats-empty">{{ emptyCopy }}</p>

    <ul v-else-if="items.length" class="mats-grid">
      <li v-for="m in items" :key="m.id" class="mats-cell">
        <MaterialCard :material="m" @locate="locate(m)" />
      </li>
    </ul>
  </section>
</template>

<script setup>
/**
 * 「素材库」一屏（E2）。
 *
 * 三条口径（都有用例盯着）：
 * 1. ⭐ **筛选走后端**：`?collection_id?` / `&tag?` 是 N13 的契约参数，筛的是**源文献**所属；
 *    **不在前端过滤**——前端再筛一遍会与后端口径（`task_id` 为 null 的卡不属于任何集合）
 *    悄悄不一致。筛选变化 = 重新请求。
 * 2. ⭐ **点出处复用 `useWrite.jumpToMaterial`**：滚到原文 + 高亮那一句是阅读区 `traceTo` 的活，
 *    这里**不另写一套定位**（契约 §2.7）；素材缺 `block_id` 时它自己会如实说"只打开文献"。
 * 3. ⭐ **空态两种、错误如实**：筛空给出口，真空给"怎么产生第一条"；接口失败照实说。
 */
import { computed, onMounted, ref } from 'vue'

import { apiJson } from '../auth'
import HonestNote from '../components/HonestNote.vue'
import MaterialCard from '../components/MaterialCard.vue'
import {
  collectionNameOf,
  countsText,
  filtersText,
} from '../materialsText'
import { loadMaterials, materials, materialsError, materialsLoading } from '../stores/useMaterials'
import { jumpToMaterial } from '../stores/useWrite'

const collectionId = ref('')
const tag = ref('')
const collections = ref([])
const tags = ref([])
const filtersNote = ref('')

const items = computed(() => materials.value)
const loading = computed(() => materialsLoading.value)
const hasFilters = computed(() => Boolean(collectionId.value || tag.value))
const collectionName = computed(() => collectionNameOf(collections.value, collectionId.value))
/** 本页空态短文案（筛空给出口、真空给产生方式；与 materialsText.emptyText 同义但更短）。 */
const emptyCopy = computed(() =>
  hasFilters.value
    ? '这个筛选下没有素材卡，换个筛选或点「清空筛选」'
    : '还没有素材卡——在读文献时划词或点「存为素材卡」',
)

async function load() {
  await loadMaterials({
    collectionId: collectionId.value || undefined,
    tag: tag.value || undefined,
  })
}

/** 筛选项：取不到就**如实说明下拉为什么是空的**，不阻断素材列表。 */
async function loadFilterOptions() {
  filtersNote.value = ''
  const failures = []
  const [c, t] = await Promise.allSettled([apiJson('/api/collections'), apiJson('/api/tags')])
  if (c.status === 'fulfilled') {
    collections.value = Array.isArray(c.value?.items) ? c.value.items : []
  } else {
    collections.value = []
    failures.push('集合')
  }
  if (t.status === 'fulfilled') {
    tags.value = Array.isArray(t.value?.items) ? t.value.items : []
  } else {
    tags.value = []
    failures.push('标签')
  }
  if (failures.length) {
    filtersNote.value = `${failures.join(' / ')}列表暂时取不到，下拉仅有「全部」`
  }
}

function clearFilters() {
  collectionId.value = ''
  tag.value = ''
  load()
}

/** 点出处：交给 `useWrite.jumpToMaterial`（它会存稿、打开文献、滚到那一段并高亮）。 */
function locate(material) {
  jumpToMaterial(material)
}

onMounted(async () => {
  // 两件事互不依赖：筛选项挂了也要能看素材
  await Promise.all([loadFilterOptions(), load()])
})
</script>

<style scoped>
/* 素材库 · 视觉升级（对话4/4）：只改本页呈现，不动筛选/定位/空态逻辑。 */
@media (min-width: 1024px) {
  :global(.dw .dw-main > .screen-materials) { flex: 1 0 auto; display: flex; flex-direction: column; }
}
.mats.mats {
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
  --ax-r-lg: 18px;
  --ax-r-input: 9px;
  --ax-shadow-1: 0 1px 2px rgba(52, 52, 61, 0.04);
  --ax-shadow-2: 0 6px 20px rgba(52, 52, 61, 0.06);

  flex: 1 0 auto;
  width: 100%;
  max-width: none;
  margin: 0;
  padding: 26px max(28px, calc((100% - 1080px) / 2)) 44px;
  background: var(--ax-bg);
  color: var(--ax-ink);
}

.mats .mats-top { align-items: center; gap: 12px 16px; }
.mats .mats-t {
  margin: 0;
  font-size: 24px;
  font-weight: 650;
  line-height: 1.3;
  letter-spacing: -0.015em;
  color: var(--ax-ink);
}
.mats .mats-sub {
  margin: 6px 0 0;
  max-width: 62ch;
  font-size: 13px;
  line-height: 1.65;
  color: var(--ax-ink-2);
}
.mats .mats-sub strong { color: #5A5A66; font-weight: 600; }
.mats .mats-ops { gap: 8px; }
.mats .mats-count { font-size: 12.5px; color: var(--ax-ink-2); font-variant-numeric: tabular-nums; }

.mats .btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 32px;
  padding: 0 12px;
  border: 1px solid var(--ax-line);
  border-radius: var(--ax-r-btn);
  background: var(--ax-surface);
  color: var(--ax-ink);
  font-size: 13px;
  line-height: 1;
  cursor: pointer;
  transition: background-color 120ms ease, border-color 120ms ease, color 120ms ease;
}
.mats .btn:hover { background: #F4F2EE; border-color: #DBD7D0; }
.mats .btn.ghost { border-color: transparent; background: transparent; color: var(--ax-ink-2); }
.mats .btn.ghost:hover { background: #F0EFEC; color: var(--ax-ink); }
.mats .btn.ghost.mats-clear { border-color: var(--ax-accent-line); background: var(--ax-accent-soft); color: var(--ax-accent-ink); }
.mats .btn.ghost.mats-clear:hover { background: #E4DFF7; border-color: var(--ax-accent); color: var(--ax-accent-ink); }
.mats .mats-retry { border-color: var(--ax-accent-line); background: var(--ax-accent-soft); color: var(--ax-accent-ink); }

.mats .mats-filters {
  gap: 10px 14px;
  margin: 16px 0 18px;
  padding: 12px 14px;
  background: var(--ax-surface);
  border: 1px solid var(--ax-line);
  border-radius: var(--ax-r-card);
  box-shadow: var(--ax-shadow-1);
}
.mats .mats-field {
  gap: 8px;
  font-size: 12.5px;
  color: var(--ax-ink-2);
}
.mats .mats-select {
  flex: 0 1 200px;
  height: 34px;
  min-width: 0;
  max-width: 100%;
  padding: 0 10px;
  border: 1px solid var(--ax-line);
  border-radius: var(--ax-r-input);
  background: var(--ax-surface);
  color: var(--ax-ink);
  font: inherit;
  font-size: 13px;
  transition: border-color 120ms ease, box-shadow 120ms ease;
}
.mats .mats-select:hover { border-color: #D6D2CA; }
.mats .mats-select:focus-visible {
  outline: none;
  border-color: var(--ax-accent);
  box-shadow: 0 0 0 3px rgba(139, 131, 201, 0.18);
}
.mats .mats-current {
  margin-left: auto;
  padding: 4px 10px;
  border-radius: 999px;
  background: #F0EFEC;
  color: var(--ax-ink-2);
  font-size: 12px;
  line-height: 1.5;
  white-space: nowrap;
}
.mats .mats-current.is-on { background: var(--ax-accent-soft); color: var(--ax-accent-ink); }

.mats .mats-grid {
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 14px;
  margin: 0;
}
.mats .mats-cell { min-width: 0; }
.mats :deep(.mat-card) {
  gap: 10px;
  padding: 16px 18px;
  border: 1px solid var(--ax-line);
  border-radius: var(--ax-r-card);
  background: var(--ax-surface);
  box-shadow: var(--ax-shadow-1);
  transition: border-color 140ms ease, box-shadow 140ms ease;
}
.mats :deep(.mat-card:hover) { border-color: #D6D0EA; box-shadow: 0 4px 14px rgba(52, 52, 61, 0.06); }
.mats :deep(.mat-card.is-orphan) { border-color: var(--ax-line); background: #FBFAF8; }
.mats :deep(.mat-card.is-deleted) { background: var(--ax-bg); }
.mats :deep(.mat-quote) { font-size: 14.5px; line-height: 1.75; color: var(--ax-ink); }
.mats :deep(.mat-trans) { font-size: 13px; line-height: 1.7; color: var(--ax-ink-2); }
.mats :deep(.mat-note) { font-size: 12.5px; color: var(--ax-accent-ink); }
.mats :deep(.mat-card .hnote) { font-size: 12px; color: var(--ax-ink-2); }
.mats :deep(.cite-stack) { min-width: 0; max-width: 100%; }
.mats :deep(.cite-chip) {
  min-width: 0;
  max-width: 100%;
  flex-wrap: wrap;
  border-radius: var(--ax-r-input);
  background: var(--ax-accent-soft);
  border-color: var(--ax-accent-line);
  color: var(--ax-accent-ink);
}
.mats :deep(.cite-chip .cite-src),
.mats :deep(.cite-chip .cite-page),
.mats :deep(.cite-chip .cite-quote) {
  min-width: 0;
  max-width: 100%;
  white-space: normal;
  overflow: visible;
  text-overflow: clip;
  overflow-wrap: anywhere;
}

.mats .mats-empty {
  margin: 0;
  padding: 28px 20px;
  border: 1px dashed #DCD8D2;
  border-radius: var(--ax-r-card);
  background: var(--ax-surface);
  color: var(--ax-ink-2);
  font-size: 13.5px;
  line-height: 1.75;
  text-align: center;
}
.mats .mats-loading { margin: 0; padding: 20px 0; font-size: 13px; color: var(--ax-ink-2); }
.mats .mats-filters-note,
.mats .mats-error { margin: 10px 0; }
.mats .mats-error-row { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin: 10px 0; }
</style>
