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
        <div v-if="uploading" class="drop-hint">正在上传…（扫描件走本地 OCR，可能有错字）</div>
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
      还没有文献
      <button class="btn ghost sm lib-go-read" @click="goReadHome">去读懂 →</button>
    </div>

    <!-- ⚠️ 筛选后为 0 条时，空态只由筛选条里的 EmptyState（带「清除筛选」）说一次；
         这里再出一张卡就是同一屏两个空态（返工 P2）。库里有文献但筛空 → 本卡不出。 -->
    <div v-else-if="!taskCards.length && !(hasFilters && libraryTotal > 0)" class="card muted">
      <template v-if="activeTasks.length && !hasFilters">
        仅有进行中文献
      </template>
      <template v-else>
        没有可读文献
      </template>
    </div>

    <div v-else-if="taskCards.length" class="paper-list">
      <div
        v-for="card in taskCards"
        :key="card.task.id"
        class="card paper-card"
        :class="'is-' + card.task.status"
        role="link"
        tabindex="0"
        :aria-label="`打开 ${card.displayName}`"
        @click="openTask(card.task)"
        @keydown.enter.self="openTask(card.task)"
      >
        <!-- 封面：与「最近读过」同一套真实 PDF 首页缩略图；整卡可点，这里 stop 避免重复触发 -->
        <button
          type="button"
          class="paper-cover-btn"
          :aria-label="`打开 ${card.displayName}`"
          @click.stop="openTask(card.task)"
        >
          <PaperCover :task="card.task" :title="card.displayName" />
        </button>

        <div class="paper-main">
          <div class="paper-head">
            <button
              type="button"
              class="fname paper-title"
              :title="card.task.filename"
              @click.stop="openTask(card.task)"
            >
              {{ card.displayName }}
            </button>
            <div class="paper-ops">
              <button
                v-if="card.retryable"
                class="btn primary sm"
                :disabled="taskActionBusy"
                @click.stop="retryTask(card.task)"
              >
                {{ card.primary }}
              </button>
              <button v-else class="btn primary sm" @click.stop="openTask(card.task)">
                {{ card.primary }}
              </button>
              <button
                type="button"
                class="btn ghost sm paper-more"
                title="更多操作"
                aria-label="更多操作"
                :aria-expanded="menuTaskId === card.task.id ? 'true' : 'false'"
                @click.stop="toggleCardMenu(card.task)"
              >
                <Icon name="more" class="sm" />
              </button>
            </div>
          </div>

          <!-- 一行极简信息：状态用色点（tooltip 说人话），页码用小图标，其余是标签/集合名 -->
          <div class="paper-meta">
            <span
              class="paper-dot"
              :class="card.chip"
              role="img"
              :title="statusTextMap[card.task.status] || card.task.status"
              :aria-label="statusTextMap[card.task.status] || card.task.status"
            />
            <span v-if="card.task.last_read_page" class="paper-page" title="上次读到的页码">
              <Icon name="bookmark" class="sm" />第 {{ card.task.last_read_page }} 页
            </span>
            <span v-if="card.task.native" class="paper-native">中文</span>
            <span v-if="collectionNameFor(card.task)" class="paper-col">
              <Icon name="folder" class="sm" />{{ collectionNameFor(card.task) }}
            </span>
            <span v-for="name in card.task.tags || []" :key="name" class="paper-tag">
              {{ name }}
            </span>
          </div>

          <p v-if="card.task.status === 'failed'" class="paper-hint">
            翻译没有完成，重新翻译通常可解决
          </p>

          <!-- 低频管理动作收进「···」：归集 / 标签 / 详情 / 删除，不再占满卡片 -->
          <div v-if="menuTaskId === card.task.id" class="paper-menu" @click.stop>
            <label v-if="collections.length" class="paper-menu-row">
              <span>集合</span>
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
            <div class="paper-menu-row">
              <span>标签</span>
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
            </div>
            <div class="paper-menu-foot">
              <button
                type="button"
                class="paper-menu-item"
                @click="openPanel('blocks', card.task); closeCardMenu()"
              >
                详情
              </button>
              <template v-if="deleteConfirmId === card.task.id">
                <button
                  type="button"
                  class="paper-menu-item danger"
                  :disabled="taskActionBusy"
                  @click="deleteTask(card.task)"
                >
                  确认删除
                </button>
                <button type="button" class="paper-menu-item" @click="deleteConfirmId = null">
                  再想想
                </button>
              </template>
              <button
                v-else
                type="button"
                class="paper-menu-item danger"
                @click="deleteConfirmId = card.task.id"
              >
                删除
              </button>
            </div>
          </div>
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
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'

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
  showUpload,
  taskActionBusy,
  taskActionError,
  taskCards,
  uploading,
  uploadError,
} from '../stores/useLibrary'
import LibFilters from '../components/LibFilters.vue'
import LibOverview from '../components/LibOverview.vue'
import Icon from '../components/Icon.vue'
import PaperCover from '../components/PaperCover.vue'
import { navigate } from '../router'
import { openTask } from '../stores/useReader'
import { historyError, statusTextMap, tasks } from '../stores/useTasks'
import { collectionNameOf, collections, loadKnowledge, overview, smartCollections, tags } from '../stores/useKnowledge'
import { apiJson } from '../auth'

const filters = ref({ ...(activeTaskQuery.value || {}) })

watch(activeTaskQuery, (query) => {
  filters.value = { ...(query || {}) }
})

// 卡片「···」管理面板：同一时刻只开一张卡；点页面别处 / 按 Esc 关闭
const menuTaskId = ref(null)
function toggleCardMenu(task) {
  deleteConfirmId.value = null
  menuTaskId.value = menuTaskId.value === task.id ? null : task.id
}
function closeCardMenu() {
  menuTaskId.value = null
  deleteConfirmId.value = null
}
function onCardMenuKey(event) {
  if (event.key === 'Escape') closeCardMenu()
}

onMounted(() => {
  // 筛选条的可选项（集合 / 标签 / 智能集合）：一个挂了只影响一行，各自容错
  loadKnowledge()
  document.addEventListener('click', closeCardMenu)
  window.addEventListener('keydown', onCardMenuKey)
})

onUnmounted(() => {
  document.removeEventListener('click', closeCardMenu)
  window.removeEventListener('keydown', onCardMenuKey)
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

/** 卡片信息行只显示所属集合名；多个集合或查不到名字时就不显示（不印 id）。 */
function collectionNameFor(task) {
  const id = primaryCollectionId(task)
  return id ? collectionNameOf(collections.value, id) : ''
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
    font-size: 27px;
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
    grid-template-columns: minmax(0, 1fr) 240px;
    align-items: center;
    gap: 20px;
    padding: 20px;
  }

  .dw .lib-wrap .drop {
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
    font-size: 13px;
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
    gap: 8px 12px;
    padding: 18px 20px;
    border: 1px dashed #DDDAD4;
    background: #FAF9F7;
    box-shadow: none;
    color: var(--lib-muted);
    font-size: 16px;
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

  .dw .lib-wrap .paper-list {
    display: flex;
    flex-direction: column;
    gap: 12px;
  }

  .dw .lib-wrap .paper-card {
    position: relative;
    display: flex;
    flex-direction: row;
    align-items: center;
    gap: 16px;
    padding: 16px;
    background: #fff;
    cursor: pointer;
    transition: border-color 0.15s ease, box-shadow 0.15s ease;
  }
  .dw .lib-wrap .paper-card:focus-visible {
    outline: 2px solid var(--lib-accent);
    outline-offset: 2px;
  }

  .dw .lib-wrap .paper-card:hover {
    border-color: #D5CFEE;
    box-shadow: 0 4px 14px rgba(52, 52, 61, 0.08);
  }

  .dw .lib-wrap .paper-cover-btn {
    flex: 0 0 auto;
    padding: 0;
    border: 0;
    border-radius: 7px;
    background: transparent;
    line-height: 0;
    cursor: pointer;
  }

  /* 紧凑横向卡：缩略图只做"认得出是哪篇"的辅助，不抢标题与状态的主位 */
  .dw .lib-wrap .paper-cover-btn :deep(.pc) {
    flex-basis: 68px;
    width: 68px;
    height: 90px;
  }
  .dw .lib-wrap .paper-cover-btn :deep(.pc-canvas) {
    object-fit: contain;
  }
  .dw .lib-wrap .paper-cover-btn :deep(.pc-fallback) {
    gap: 5px;
    padding: 8px 6px 6px;
  }
  .dw .lib-wrap .paper-cover-btn :deep(.pc-title) {
    font-size: 9px;
    line-height: 1.35;
    -webkit-line-clamp: 3;
  }
  .dw .lib-wrap .paper-cover-btn :deep(.pc-rule) {
    width: 14px;
    height: 2px;
  }
  .dw .lib-wrap .paper-cover-btn :deep(.pc-foot) {
    font-size: 7px;
  }

  .dw .lib-wrap .paper-cover-btn:focus-visible {
    outline: 2px solid var(--lib-accent);
    outline-offset: 2px;
  }

  .dw .lib-wrap .paper-main {
    display: flex;
    flex: 1 1 auto;
    flex-direction: column;
    gap: 8px;
    min-width: 0;
  }

  .dw .lib-wrap .paper-head {
    display: flex;
    align-items: flex-start;
    gap: 12px;
    min-width: 0;
  }

  .dw .lib-wrap .paper-card .fname.paper-title {
    flex: 1 1 auto;
    min-width: 0;
    display: -webkit-box;
    overflow: hidden;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    padding: 0;
    border: 0;
    background: transparent;
    color: var(--lib-ink);
    font: inherit;
    font-size: 16px;
    font-weight: 600;
    line-height: 1.45;
    text-align: left;
    overflow-wrap: anywhere;
    cursor: pointer;
  }

  .dw .lib-wrap .paper-title:hover {
    color: var(--lib-accent-ink);
  }

  .dw .lib-wrap .paper-title:focus-visible {
    outline: 2px solid var(--lib-accent);
    outline-offset: 3px;
    border-radius: 4px;
  }

  .dw .lib-wrap .paper-ops {
    display: flex;
    flex: 0 0 auto;
    align-items: center;
    gap: 4px;
  }

  .dw .lib-wrap .paper-ops .btn {
    min-height: 32px;
  }

  .dw .lib-wrap .paper-more {
    width: 32px;
    padding: 0;
  }

  .dw .lib-wrap .paper-meta {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px 10px;
    min-height: 20px;
    color: var(--lib-muted);
    font-size: 13px;
    line-height: 1.5;
  }

  .dw .lib-wrap .paper-dot {
    flex: none;
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: #B9B6C0;
  }

  .dw .lib-wrap .paper-dot.ok { background: #3F9B6B; }
  .dw .lib-wrap .paper-dot.fail { background: #C0564F; }
  .dw .lib-wrap .paper-dot.warn { background: #C58A3C; }

  .dw .lib-wrap .paper-page,
  .dw .lib-wrap .paper-col {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    color: var(--lib-muted);
    font-size: 13px;
    white-space: nowrap;
  }

  .dw .lib-wrap .paper-page .ic,
  .dw .lib-wrap .paper-col .ic {
    width: 14px;
    height: 14px;
    color: #A09DA8;
  }

  .dw .lib-wrap .paper-native {
    padding: 0 6px;
    border-radius: 5px;
    background: #F0EFEC;
    color: var(--lib-muted);
    font-size: 11.5px;
    line-height: 1.7;
  }

  .dw .lib-wrap .paper-tag {
    padding: 0 7px;
    border-radius: 999px;
    background: var(--lib-soft);
    color: var(--lib-accent-ink);
    font-size: 12px;
    line-height: 1.7;
  }

  .dw .lib-wrap .paper-hint {
    margin: 0;
    color: #B5473F;
    font-size: 12.5px;
    line-height: 1.5;
  }

  /* 卡片「···」管理面板：低频动作（归集/标签/详情/删除）不占卡片主视觉 */
  .dw .lib-wrap .paper-menu {
    position: absolute;
    top: 58px;
    right: 18px;
    z-index: 30;
    display: flex;
    flex-direction: column;
    gap: 10px;
    width: 280px;
    padding: 12px;
    border: 1px solid var(--lib-line);
    border-radius: 12px;
    background: #fff;
    box-shadow: 0 12px 30px rgba(52, 52, 61, 0.14);
  }

  .dw .lib-wrap .paper-menu-row {
    display: flex;
    align-items: flex-start;
    gap: 8px;
    color: var(--lib-muted);
    font-size: 12px;
  }

  .dw .lib-wrap .paper-menu-row > span {
    flex: 0 0 30px;
    padding-top: 6px;
  }

  .dw .lib-wrap .paper-menu-row .lib-assign-select {
    flex: 1;
  }

  .dw .lib-wrap .paper-menu-row .lib-tags {
    flex: 1;
  }

  .dw .lib-wrap .paper-menu-foot {
    display: flex;
    gap: 4px;
    padding-top: 8px;
    border-top: 1px solid #F0EFEC;
  }

  .dw .lib-wrap .paper-menu-item {
    padding: 5px 8px;
    border: 0;
    border-radius: 8px;
    background: transparent;
    color: var(--lib-ink);
    font: inherit;
    font-size: 12.5px;
    cursor: pointer;
  }

  .dw .lib-wrap .paper-menu-item:hover {
    background: #F3F1ED;
  }

  .dw .lib-wrap .paper-menu-item.danger {
    color: #B5473F;
  }

  .dw .lib-wrap .paper-menu-item.danger:hover {
    background: #FDF0F0;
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
