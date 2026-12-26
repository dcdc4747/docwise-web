<template>
  <!-- 「历史记录」= 全部文献 + 筛选 + 管理（2026-10-17 知识库重构后的定位）。
       ⚠️ **开工的事（上传 / 示例 / 继续读）搬去了「读懂」工作台**：
       以前这一页既是入口又是清单，于是"点读懂看到的是清单"——那正是用户报的问题。
       这一页只做一件事：**我读过什么、怎么找回来**。 -->
  <div class="lib-wrap">
    <div class="title-row">
      <h2>{{ countsText }}</h2>
      <span class="spacer" />
      <button class="btn primary" @click="showUpload = !showUpload">
        {{ showUpload ? '收起上传' : '＋ 上传 PDF' }}
      </button>
    </div>

    <!-- ==================== 筛选区（卡③ + 契约 N8） ====================
         ⭐ 2026-10-17：**集合 / 标签 / 智能集合三条列表接上了**（N1 / N6 / N9）。
         在此之前这里传的是三个空数组（那三条接口早就活着，只是没人接），
         于是筛选条上永远只有「状态」一行——看着像"没做"，其实是"没接"。 -->
    <LibFilters
      :filters="filters"
      :total="libraryTotal"
      :shown="tasks.length"
      :collections="collections"
      :tags="tags"
      :smart-collections="smartCollections"
      @change="applyFilters"
      @clear="clearFilters"
    />

    <!-- 归集/未归类这类**筛选条没画出来的条件**，在这里如实说一句（否则"筛空了"没头没尾） -->
    <p v-if="extraFilterText" class="lib-extra-filter">
      {{ extraFilterText }}
      <button type="button" class="btn ghost sm" @click="clearFilters">清除筛选</button>
    </p>

    <!-- 上传卡：**空库时直接摆出来**（库里一篇都没有，这一页唯一有用的事就是上传）；
         有历史时由标题行的「＋ 上传 PDF」按需展开（那一页的主角是清单）。 -->
    <div v-if="(libraryEmpty && !hasFilters) || showUpload" class="card upload-card">
      <div class="drop" :class="{ 'drop-over': uploading || dropHinting }" @click="pickFile()" @dragover.prevent @drop.prevent="onDrop">
        <div class="big">点击或拖拽 PDF 到此处</div>
        <div class="tiny">
          {{
            selectedLang === 'zh'
              ? '自动抽取文字并生成导读'
              : '自动翻译，生成双语稿与导读'
          }}
        </div>
        <div class="drop-hint">支持电子版与扫描件（扫描件 OCR 可能有错字）</div>
        <div v-if="uploading" class="drop-hint">正在上传…</div>
        <div v-if="uploadError" class="drop-hint drop-error">{{ uploadError }}</div>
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
          <div class="tier-label tier-gap">翻译档位</div>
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
          <div class="tier-note">精档（多一道审校的那一档）还没做</div>
        </template>
        <div v-else class="tier-note">中文文献不翻译，直接生成导读、术语与带出处的问答</div>
      </div>
    </div>

    <!-- 进行中任务条：只留 3 段信息 + 队列数 -->
    <div v-for="bar in activeBars" :key="bar.task.id" class="card running">
      <!-- 文件名本身是进阅读工作区的入口（原型这里只有取消 / 详情，但"看翻译中的进度"
           总得有个门；做成文件名可点，不新增控件、不动信息密度） -->
      <span class="name name-link" title="打开阅读工作区" @click="openTask(bar.task)">
        {{ bar.task.filename }}
      </span>
      <div class="bar" :class="{ striped: bar.striped }"><i :style="{ width: bar.percent + '%' }" /></div>
      <span class="tiny muted">{{ bar.line }}</span>
      <span v-if="bar.queue" class="queue">{{ bar.queue }}</span>
      <button class="btn sm" :disabled="taskActionBusy" @click="cancelTask(bar.task)">取消</button>
      <button class="btn ghost sm" @click="openPanel('blocks', bar.task)">详情</button>
    </div>

    <!-- 翻译完成后任务条不静默消失：变绿给下一步动作，可手动关掉 -->
    <div v-if="completedBannerTask" class="card taskbar-ok">
      <span class="ok-text">翻译完成</span>
      <span class="tiny muted">{{ bannerMeta }}</span>
      <span class="spacer" />
      <button class="btn primary sm" @click="openTask(completedBannerTask)">开始阅读</button>
      <button class="btn ghost sm" @click="dismissBanner(completedBannerTask)">关闭</button>
    </div>

    <div v-if="historyError" class="card lib-error-card">
      历史任务加载失败：{{ historyError }}
      <button class="btn sm lib-retry" @click="loadTasksAndSync">重试</button>
    </div>

    <!-- 真空态：一份文献都没有。**说清"下面就能传" + 给去"读懂"的出口**。
         ⚠️ 只在「没加筛选」时出现：筛空了由筛选条里的 EmptyState（带清除筛选出口）说一次，
         这里再说一遍「还没有文献」会让同一屏出现两个空态、还谎称库是空的。 -->
    <div v-else-if="libraryEmpty && !hasFilters" class="card muted">
      还没有文献，拖一份 PDF 到这里即可
      <button class="btn ghost sm lib-go-read" @click="goReadHome">去读懂 →</button>
    </div>

    <!-- ⚠️ 筛选后为 0 条时，空态只由筛选条里的 EmptyState（带「清除筛选」）说一次；
         这里再出一张卡就是同一屏两个空态（返工 P2）。库里有文献但筛空 → 本卡不出。 -->
    <div v-else-if="!taskCards.length && !(hasFilters && libraryTotal > 0)" class="card muted">
      <template v-if="activeTasks.length && !hasFilters">
        目前只有进行中的文献，完成后会出现在这里。
      </template>
      <template v-else>
        这个筛选下没有可读的文献，请清除筛选。
      </template>
    </div>

    <div v-else-if="taskCards.length" class="grid3">
      <div v-for="card in taskCards" :key="card.task.id" class="card paper-card">
        <div class="row">
          <span class="fname" :title="card.task.filename">{{ card.displayName }}</span>
          <span class="chip" :class="card.chip">{{ statusTextMap[card.task.status] || card.task.status }}</span>
          <span v-if="card.task.native" class="chip">中文文献</span>
        </div>
        <div class="meta">{{ card.meta }}</div>
        <div v-if="card.task.last_read_page" class="lastpos">
          上次读到第 {{ card.task.last_read_page }} 页
        </div>

        <!-- ⭐ 归集（N5）：**只有"不在集合里 / 只在一个集合里"的才给下拉**。
             在多个集合里的直接禁用并说明——N5 是**全量替换**，给下拉就等于
             "改一个、悄悄抹掉另一个"，宁可少给一个操作。 -->
        <label v-if="collections.length" class="lib-assign">
          <span>归到</span>
          <select
            class="lib-assign-select"
            :value="primaryCollectionId(card.task)"
            :disabled="taskActionBusy || (card.task.collection_ids || []).length > 1"
            :title="
              (card.task.collection_ids || []).length > 1
                ? '多个集合中，改归属请去「集合」页'
                : undefined
            "
            @change="assignCollection(card.task, $event.target.value)"
          >
            <option value="">未归类</option>
            <option v-for="item in collections" :key="item.id" :value="String(item.id)">
              {{ item.name }}
            </option>
          </select>
        </label>

        <!-- ⭐ 标签（N7）：在卡片上直接贴，不跳页。N7 是全量替换，
             所以每次发的是"当前这组 + 新加的一个"。 -->
        <div class="lib-tags">
          <button
            v-for="name in card.task.tags || []"
            :key="name"
            type="button"
            class="lib-tag-chip"
            title="移除标签"
            :disabled="taskActionBusy"
            @click="removeTag(card.task, name)"
          >
            {{ name }}<span class="lib-tag-x">×</span>
          </button>

          <template v-if="tagEditingId === card.task.id">
            <input
              ref="tagInputEl"
              v-model="tagDraft"
              class="lib-tag-input"
              type="text"
              maxlength="24"
              list="lib-tag-suggest"
              placeholder="标签名，回车加上"
              @keydown.enter.prevent="commitTag(card.task)"
              @keydown.esc.prevent="cancelTag"
              @blur="commitTag(card.task)"
            />
          </template>
          <button
            v-else
            type="button"
            class="lib-tag-add"
            :disabled="taskActionBusy"
            @click="startTag(card.task)"
          >
            ＋ 标签
          </button>
        </div>

        <div class="actions">
          <button
            v-if="card.retryable"
            class="btn primary sm"
            :disabled="taskActionBusy"
            @click="retryTask(card.task)"
          >
            {{ card.primary }}
          </button>
          <button v-else class="btn primary sm" @click="openTask(card.task)">
            {{ card.primary }}
          </button>
          <button class="btn ghost sm" @click="openPanel('blocks', card.task)">详情</button>
          <template v-if="deleteConfirmId === card.task.id">
            <button class="btn danger sm" :disabled="taskActionBusy" @click="deleteTask(card.task)">
              确认删除
            </button>
            <button class="btn ghost sm" @click="deleteConfirmId = null">再想想</button>
          </template>
          <button v-else class="btn ghost sm" @click="deleteConfirmId = card.task.id">删除</button>
        </div>
      </div>
    </div>

    <!-- 概况底行（卡③）：四段数**现在真的有数了**（N42 `GET /api/me/overview`）。
         ⚠️ 拿不到整块就仍走诚实档（不摆一排 0 冒充"统计好了"）。 -->
    <LibOverview :stats="overviewStats" :tags="tags" @pick-tag="pickTag" />

    <!-- 已有标签做输入建议：贴过的名字不该让人再手打一遍（打错就是新标签） -->
    <datalist id="lib-tag-suggest">
      <option v-for="item in tags" :key="item.id" :value="item.name" />
    </datalist>

    <div class="footline">
      <span v-if="taskActionError">{{ taskActionError }}</span>
      <span v-if="tagError">{{ tagError }}</span>
    </div>
  </div>
</template>

<script setup>
/**
 * 「历史记录」整页（原「L1 我的论文」库页）：全部文献 + 筛选 + 归集 + 删除。
 *
 * ⭐ 2026-10-17 知识库重构：
 * - **开工入口搬去「读懂」工作台**（上传 / 示例 / 继续读），这一页只做"回顾与管理"；
 * - **筛选条接上真选项**（集合 N1 / 标签 N6 / 智能集合 N9）——此前传的是空数组；
 * - **卡片上加「归集」**（N5）。⚠️ N5 是**全量替换**，所以只在"0 或 1 个集合"时给下拉：
 *   在多个集合里的禁用，宁少一个操作也不悄悄抹掉归属。
 *
 * ⚠️ 筛选状态的主人是这一页：`LibFilters` 走"`filters` 进、`change`/`clear` 出"，
 * 这里把条件交给 `loadTasksAndSync()`（**服务端筛**，契约 N8）。
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue'

import {
  activeBars,
  activeTaskQuery,
  activeTasks,
  bannerMeta,
  cancelTask,
  completedBannerTask,
  deleteConfirmId,
  deleteTask,
  dismissBanner,
  dropHinting,
  langOptions,
  libraryEmpty,
  libraryTotal,
  loadTasksAndSync,
  onDrop,
  openPanel,
  pickFile,
  retryTask,
  selectedLang,
  selectedTier,
  showUpload,
  taskActionBusy,
  taskActionError,
  taskCards,
  tierOptions,
  uploading,
  uploadError,
} from '../stores/useLibrary'
import LibFilters from '../components/LibFilters.vue'
import LibOverview from '../components/LibOverview.vue'
import { navigate } from '../router'
import { openTask } from '../stores/useReader'
import { historyError, statusTextMap, tasks } from '../stores/useTasks'
import { collectionNameOf, collections, loadKnowledge, overview, smartCollections, tags } from '../stores/useKnowledge'
import { apiJson } from '../auth'

const filters = ref({ ...(activeTaskQuery.value || {}) })

watch(activeTaskQuery, (query) => {
  filters.value = { ...(query || {}) }
})

onMounted(() => {
  // 筛选条的可选项（集合 / 标签 / 智能集合）：一个挂了只影响一行，各自容错
  loadKnowledge()
})

/** 当前有没有筛选条件（与 countsText / 空态共用同一判据）。 */
const hasFilters = computed(() => Object.keys(activeTaskQuery.value || {}).length > 0)

/**
 * 标题：没筛 = 共 N 篇（全部任务，含进行中）；筛了 = 本筛选 N 篇。
 * ⚠️ 既有用例逐字断言「我的文献 · 3 篇」（2 篇已完成 + 1 篇进行中），所以这里不改口径；
 * F-12 的矛盾点在**网格空态**：只有进行中任务时以前仍提示「点清除筛选」——
 * 现在按「有进行中 / 筛空」分开说（见模板 v-else-if="!taskCards.length"）。
 */
const countsText = computed(() => {
  const n = tasks.value.length
  if (!n && !hasFilters.value) return '我的文献'
  return hasFilters.value ? `本筛选 ${n} 篇` : `我的文献 · ${n} 篇`
})

/** 筛选条没画出来的条件（`unfiled`），在这里补一句人话。 */
const extraFilterText = computed(() => {
  if (activeTaskQuery.value?.unfiled) return '只看「未归类」'
  return ''
})

/** 概况四段数（N42）：`LibOverview` 要的就是这四个键；整块没拿到就传 null（走诚实档）。 */
const overviewStats = computed(() => {
  const data = overview.value
  if (!data) return null
  return {
    tasks: data.tasks,
    blocks: data.blocks,
    materials: data.materials,
    citations: data.citations,
  }
})

/** 点标签云 = 按这个标签筛（与筛选条上的标签芯片同一条路）。 */
function pickTag(name) {
  applyFilters({ tag: [name] })
}

// ---------------------------------------------------------------- 标签（N7）
//
// ⚠️ N7 是**全量替换**：`PUT /api/tasks/{id}/tags` 传什么就只剩什么。
// 所以"加一个"= 当前这组 + 新的那一个；"删一个"= 当前这组减掉它。
// 前端绝不能只发新加的那个——那会把别的标签全抹了。

const tagEditingId = ref(null)
const tagDraft = ref('')
const tagInputEl = ref(null)
const tagError = ref('')

/** 已有标签的 kind（新标签沿用同名标签的 kind，没有就 topic）。 */
function tagKindOf(name) {
  const hit = tags.value.find((item) => item.name === name)
  return hit?.kind || 'topic'
}

function startTag(task) {
  tagEditingId.value = task.id
  tagDraft.value = ''
  tagError.value = ''
  nextTick(() => {
    const el = Array.isArray(tagInputEl.value) ? tagInputEl.value[0] : tagInputEl.value
    el?.focus?.()
  })
}

function cancelTag() {
  tagEditingId.value = null
  tagDraft.value = ''
}

/** 发一整组标签（N7），成功后刷新列表与标签计数。 */
async function saveTags(task, names) {
  const unique = [...new Set(names.map((name) => name.trim()).filter(Boolean))]
  try {
    await apiJson(`/api/tasks/${task.id}/tags`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        tags: unique.map((name) => ({ name, kind: tagKindOf(name) })),
      }),
    })
    tagError.value = ''
    await loadTasksAndSync(filters.value)
    await loadKnowledge()
    return true
  } catch (err) {
    tagError.value = `标签没存上（${err.message || '网络或服务异常'}）`
    return false
  }
}

async function commitTag(task) {
  const name = tagDraft.value.trim()
  if (!name) {
    cancelTag()
    return
  }
  const current = task.tags || []
  if (current.includes(name)) {
    cancelTag()
    return
  }
  const ok = await saveTags(task, [...current, name])
  if (ok) cancelTag()
}

async function removeTag(task, name) {
  const current = task.tags || []
  await saveTags(
    task,
    current.filter((item) => item !== name),
  )
}

function applyFilters(next) {
  filters.value = { ...next }
  loadTasksAndSync(filters.value)
}

function clearFilters() {
  applyFilters({})
}

function goReadHome() {
  navigate('readHome')
}

/** 卡片上「归到」下拉显示的当前值（0 个集合 = 未归类 = 空串）。 */
function primaryCollectionId(task) {
  const ids = Array.isArray(task?.collection_ids) ? task.collection_ids : []
  return ids.length === 1 ? String(ids[0]) : ''
}

/**
 * 归集（N5）。传 `[]` = 放回未归类。
 *
 * ⚠️ 成功后**重新拉列表**（不本地改）——归属的真相在服务端，本地改容易与
 * `collection_ids` 失配，而失配的下一步就是"改一个抹掉另一个"。
 */
async function assignCollection(task, value) {
  const ids = value === '' ? [] : [Number(value)]
  try {
    await apiJson(`/api/tasks/${task.id}/collections`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ collection_ids: ids }),
    })
    await Promise.all([loadTasksAndSync(filters.value), loadKnowledge()])
  } catch (err) {
    taskActionError.value = `没归集成功（${err && err.message ? err.message : '网络或服务异常'}）`
  }
}
</script>

<style scoped>
/* 保留窄屏原有颜色 / 间距（与原行内样式等价），不做响应式改造 */
.dw .lib-wrap .drop-error,
.dw .lib-wrap .lib-error-card,
.dw .lib-wrap .footline {
  color: var(--danger);
}

.dw .lib-wrap .lib-retry {
  margin-left: 10px;
}

.dw .lib-wrap .tier-gap {
  margin-top: 16px;
}

/* 仅桌面宽屏（≥1100px）：窄屏沿用既有样式，不做改动 */
@media (min-width: 1100px) {
  :global(.dw-main:has(.lib-wrap)) {
    background: #F7F6F3;
  }

  .dw .lib-wrap {
    --lib-accent: #8B83C9;
    --lib-accent-ink: #655DB0;
    --lib-soft: #EEEBFA;
    --lib-ink: #34343D;
    --lib-muted: #777782;
    --lib-line: #E7E5E1;
    --lib-shadow: 0 1px 2px rgba(52, 52, 61, 0.04), 0 6px 16px rgba(52, 52, 61, 0.04);
    display: flex;
    flex-direction: column;
    gap: 16px;
    padding: 24px 24px 40px;
    background: #F7F6F3;
    color: var(--lib-ink);
  }

  .dw .lib-wrap > * {
    margin-top: 0;
    margin-bottom: 0;
  }

  .dw .lib-wrap .title-row {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px 12px;
    margin: 0;
  }

  .dw .lib-wrap .title-row h2 {
    margin: 0;
    font-size: 24px;
    font-weight: 600;
    line-height: 1.3;
    letter-spacing: -0.01em;
    color: var(--lib-ink);
  }

  .dw .lib-wrap .title-row .btn {
    flex: none;
    white-space: nowrap;
  }

  .dw .lib-wrap .btn {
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

  .dw .lib-wrap .btn:hover {
    border-color: #D3CEEB;
    background: #FBFAF8;
  }

  .dw .lib-wrap .btn.primary {
    background: var(--lib-accent);
    border-color: var(--lib-accent);
    color: #fff;
  }

  .dw .lib-wrap .btn.primary:hover {
    background: #7D75BE;
    border-color: #7D75BE;
  }

  .dw .lib-wrap .btn.ghost {
    background: transparent;
    border-color: transparent;
    color: var(--lib-muted);
  }

  .dw .lib-wrap .btn.ghost:hover {
    background: #F0EFEC;
    color: var(--lib-ink);
  }

  .dw .lib-wrap .btn.sm {
    padding: 5px 10px;
    font-size: 13px;
  }

  .dw .lib-wrap .btn.danger {
    background: #C0564F;
    border-color: #C0564F;
    color: #fff;
  }

  .dw .lib-wrap .btn:focus-visible {
    outline: 2px solid var(--lib-accent);
    outline-offset: 2px;
  }

  .dw .lib-wrap .card {
    padding: 20px;
    border: 1px solid var(--lib-line);
    border-radius: 14px;
    background: #fff;
    box-shadow: var(--lib-shadow);
  }

  .dw .lib-wrap .upload-card {
    display: grid;
    grid-template-columns: minmax(0, 1.35fr) minmax(260px, 1fr);
    align-items: start;
    gap: 20px;
    padding: 20px;
  }

  .dw .lib-wrap .drop {
    padding: 30px 16px;
    border: 1.5px dashed #D6D2CC;
    border-radius: 12px;
    background: #FAF9F7;
    color: var(--lib-muted);
    cursor: pointer;
    transition: border-color 0.15s ease, background 0.15s ease;
  }

  .dw .lib-wrap .drop:hover {
    border-color: #B9B1E6;
    background: #F7F5FC;
  }

  .dw .lib-wrap .drop-over {
    border-color: var(--lib-accent);
    background: var(--lib-soft);
  }

  .dw .lib-wrap .drop .big {
    margin-bottom: 4px;
    font-size: 16px;
    font-weight: 600;
    color: var(--lib-ink);
  }

  .dw .lib-wrap .drop .tiny {
    font-size: 13px;
    line-height: 1.6;
    color: var(--lib-muted);
  }

  .dw .lib-wrap .drop-hint {
    margin-top: 6px;
    font-size: 12px;
    line-height: 1.6;
    color: var(--lib-muted);
  }

  .dw .lib-wrap .drop-error {
    color: #B5473F;
  }

  .dw .lib-wrap .tier-label {
    margin-bottom: 8px;
    font-size: 13px;
    font-weight: 600;
    color: var(--lib-ink);
  }

  .dw .lib-wrap .tier-gap {
    margin-top: 16px;
  }

  .dw .lib-wrap .seg {
    display: flex;
    width: fit-content;
    max-width: 100%;
    overflow: hidden;
    border: 1px solid var(--lib-line);
    border-radius: 10px;
    background: #fff;
  }

  .dw .lib-wrap .seg span {
    padding: 7px 14px;
    border-right: 1px solid var(--lib-line);
    font-size: 13px;
    color: var(--lib-muted);
    white-space: nowrap;
  }

  .dw .lib-wrap .seg span:last-child {
    border-right: 0;
  }

  .dw .lib-wrap .seg span:hover {
    background: #F7F6F3;
    color: var(--lib-ink);
  }

  .dw .lib-wrap .seg span.on {
    background: var(--lib-soft);
    color: var(--lib-accent-ink);
    font-weight: 600;
  }

  .dw .lib-wrap .tier-note {
    margin-top: 10px;
    font-size: 12px;
    line-height: 1.6;
    color: var(--lib-muted);
  }

  .dw .lib-wrap .running {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 12px 16px;
  }

  .dw .lib-wrap .running .name {
    min-width: 0;
    max-width: 34%;
    overflow: hidden;
    font-weight: 600;
    text-overflow: ellipsis;
    white-space: nowrap;
    cursor: pointer;
  }

  .dw .lib-wrap .running .name:hover {
    color: var(--lib-accent-ink);
  }

  .dw .lib-wrap .running .tiny,
  .dw .lib-wrap .running .queue {
    font-size: 12px;
    color: var(--lib-muted);
    white-space: nowrap;
  }

  .dw .lib-wrap .running .bar {
    flex: 1;
    height: 6px;
    overflow: hidden;
    border-radius: 999px;
    background: #F0EFEC;
  }

  .dw .lib-wrap .running .bar > i {
    display: block;
    height: 100%;
    border-radius: inherit;
    background: var(--lib-accent);
  }

  .dw .lib-wrap .running .bar.striped > i {
    background-image: none;
  }

  .dw .lib-wrap .taskbar-ok {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px 12px;
    padding: 12px 16px;
    border-color: #CFE3D6;
    background: #F4F9F5;
  }

  .dw .lib-wrap .taskbar-ok .ok-text {
    color: #15803D;
    font-weight: 600;
  }

  .dw .lib-wrap .taskbar-ok .spacer {
    display: none;
  }

  .dw .lib-wrap .taskbar-ok .tiny {
    flex: 1 1 160px;
    min-width: 0;
    overflow: hidden;
    font-size: 12px;
    color: var(--lib-muted);
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .dw .lib-wrap .lib-error-card {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px 10px;
    padding: 12px 16px;
    border-color: #F0D5D2;
    background: #FDF6F5;
    color: #B5473F;
    font-size: 13px;
  }

  .dw .lib-wrap .lib-error-card .btn {
    margin-left: auto;
  }

  .dw .lib-wrap .card.muted {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px 10px;
    padding: 14px 16px;
    border: 1px dashed #DDDAD4;
    background: #FAF9F7;
    box-shadow: none;
    color: var(--lib-muted);
    font-size: 13px;
    line-height: 1.6;
  }

  .dw .lib-wrap .card.muted .lib-go-read {
    margin-left: auto;
  }

  .dw .lib-wrap .lib-extra-filter {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px 10px;
    margin: 0;
    color: var(--lib-muted);
    font-size: 13px;
  }

  .dw .lib-wrap .lib-extra-filter .btn {
    margin-left: auto;
  }

  .dw .lib-wrap .grid3 {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 16px;
  }

  .dw .lib-wrap .paper-card {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 18px;
    background: #fff;
    transition: border-color 0.15s ease, box-shadow 0.15s ease;
  }

  .dw .lib-wrap .paper-card:hover {
    border-color: #D5CFEE;
    box-shadow: 0 4px 14px rgba(52, 52, 61, 0.08);
  }

  .dw .lib-wrap .paper-card .row {
    display: flex;
    align-items: flex-start;
    flex-wrap: wrap;
    gap: 8px;
    min-height: 0;
  }

  .dw .lib-wrap .paper-card .fname {
    flex: 1 1 120px;
    min-width: 0;
    display: -webkit-box;
    overflow: hidden;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    color: var(--lib-ink);
    font-size: 14px;
    font-weight: 600;
    line-height: 1.45;
    overflow-wrap: anywhere;
  }

  .dw .lib-wrap .paper-card .chip {
    flex: none;
    padding: 2px 9px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 500;
    line-height: 1.5;
    white-space: nowrap;
  }

  .dw .lib-wrap .paper-card .chip:not(.ok):not(.fail):not(.warn):not(.blue) {
    background: #F0EFEC;
    color: var(--lib-muted);
  }

  .dw .lib-wrap .paper-card .meta {
    color: var(--lib-muted);
    font-size: 12px;
    line-height: 1.6;
  }

  .dw .lib-wrap .paper-card .lastpos {
    align-self: flex-start;
    padding: 2px 8px;
    border-radius: 6px;
    background: var(--lib-soft);
    color: var(--lib-accent-ink);
    font-size: 12px;
  }

  .dw .lib-wrap .lib-assign {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-top: 2px;
    color: var(--lib-muted);
    font-size: 12px;
  }

  .dw .lib-wrap .lib-assign-select {
    min-width: 0;
    min-height: 30px;
    max-width: 100%;
    padding: 4px 8px;
    border: 1px solid var(--lib-line);
    border-radius: 9px;
    background: #fff;
    color: var(--lib-ink);
    font: inherit;
    font-size: 12px;
  }

  .dw .lib-wrap .lib-assign-select:focus {
    outline: none;
    border-color: var(--lib-accent);
    box-shadow: 0 0 0 3px rgba(139, 131, 201, 0.18);
  }

  .dw .lib-wrap .lib-assign-select:disabled {
    background: #F7F6F3;
    opacity: 0.7;
  }

  .dw .lib-wrap .lib-tags {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 5px;
    margin-top: 0;
  }

  .dw .lib-wrap .lib-tag-chip {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 3px 9px;
    border: 1px solid var(--lib-line);
    border-radius: 999px;
    background: #F7F6F3;
    color: var(--lib-ink);
    font: inherit;
    font-size: 12px;
    cursor: pointer;
  }

  .dw .lib-wrap .lib-tag-chip:hover {
    border-color: #E3B4B0;
    background: #FDF0F0;
    color: #B5473F;
  }

  .dw .lib-wrap .lib-tag-x {
    color: var(--lib-muted);
    font-size: 12px;
  }

  .dw .lib-wrap .lib-tag-chip:hover .lib-tag-x {
    color: #B5473F;
  }

  .dw .lib-wrap .lib-tag-add {
    padding: 3px 9px;
    border: 1px dashed #D5D2CC;
    border-radius: 999px;
    background: transparent;
    color: var(--lib-muted);
    font: inherit;
    font-size: 12px;
    cursor: pointer;
  }

  .dw .lib-wrap .lib-tag-add:hover {
    border-color: var(--lib-accent);
    background: var(--lib-soft);
    color: var(--lib-accent-ink);
  }

  .dw .lib-wrap .lib-tag-input {
    width: 132px;
    padding: 3px 9px;
    border: 1px solid var(--lib-accent);
    border-radius: 999px;
    background: #fff;
    color: var(--lib-ink);
    font: inherit;
    font-size: 12px;
  }

  .dw .lib-wrap .lib-tag-input:focus {
    outline: none;
    box-shadow: 0 0 0 3px rgba(139, 131, 201, 0.18);
  }

  .dw .lib-wrap .lib-tag-chip:focus-visible,
  .dw .lib-wrap .lib-tag-add:focus-visible {
    outline: 2px solid var(--lib-accent);
    outline-offset: 2px;
  }

  .dw .lib-wrap .paper-card .actions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: auto;
    padding-top: 12px;
    border-top: 1px solid #F0EFEC;
  }

  .dw .lib-wrap .paper-card .actions .btn {
    min-height: 32px;
  }

  .dw .lib-wrap .footline {
    display: flex;
    flex-wrap: wrap;
    gap: 8px 16px;
    margin-top: 4px;
    color: #B5473F;
    font-size: 12px;
  }

  .dw .lib-wrap .footline:empty {
    display: none;
  }
}
</style>
