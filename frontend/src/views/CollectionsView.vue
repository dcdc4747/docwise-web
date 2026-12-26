<template>
  <!-- 集合（契约 N1–N4）—— 2026-10-17 新开的一屏。
       为什么必须有：左栏「集合」以前点了只弹一句"还没做"，可**接口和数据一直都在**
       （实测 `/api/collections` 就有"化学组 / 空集合"）；做出来它才有意义。 -->
  <section class="kn kn-coll">
    <header class="kn-top">
      <div>
        <h1 class="kn-t">集合</h1>
      </div>
      <div class="kn-ops">
        <span class="kn-count">{{ countsText }}</span>
        <button type="button" class="btn ghost sm" @click="load">刷新</button>
        <button type="button" class="btn primary sm" @click="startCreate">＋ 新建集合</button>
      </div>
    </header>


    <!-- 两屏：集合是容器，智能集合是规则；同屏并列时整页 15 个操作，密度过高 -->
    <div class="kn-tabs">
      <button type="button" :class="{ on: tab === 'tree' }" @click="tab = 'tree'">集合</button>
      <button type="button" :class="{ on: tab === 'smart' }" @click="tab = 'smart'">智能集合</button>
    </div>

    <p v-if="loadError" class="kn-note kn-note-err">
      {{ loadError }}
      <button type="button" class="btn ghost sm kn-retry" @click="load">重试</button>
    </p>

    <template v-if="tab === 'tree'">
    <!-- 新建 / 改名：就地一个输入行，不做弹窗（少一层，键盘也能用） -->
    <form v-if="editing" class="kn-editor" @submit.prevent="submitEditor">
      <input
        v-model="draftName"
        class="kn-input"
        type="text"
        maxlength="60"
        :placeholder="editing === 'new' ? '新集合的名字，例如：毕业论文' : '改个名字'"
        autofocus
      />
      <select
        v-if="editing === 'new'"
        v-model="draftParent"
        class="kn-input kn-select"
        title="放在哪个集合下面（默认顶层）"
      >
        <option value="">放在顶层</option>
        <option v-for="target in parentOptionsFor(null)" :key="target.id" :value="String(target.id)">
          {{ target.indent }}{{ target.name }}
        </option>
      </select>
      <button type="submit" class="btn primary sm" :disabled="busy || !draftName.trim()">
        {{ editing === 'new' ? '建' : '保存' }}
      </button>
      <button type="button" class="btn ghost sm" @click="cancelEditor">取消</button>
    </form>

    <ul v-if="treeRows.length" class="kn-list">
      <li
        v-for="item in treeRows"
        :key="item.id"
        class="card kn-row"
        :style="{ marginLeft: `${Math.min(item.depth, 6) * 18}px` }"
      >
        <button type="button" class="kn-row-main" @click="openCollection(item)">
          <span v-if="item.depth" class="kn-branch" aria-hidden="true">↳</span>
          <span class="kn-name">{{ item.name }}</span>
          <span class="kn-num">
            {{ item.count ?? 0 }} 篇<template v-if="showDeep(item)"
              >（含子 {{ item.deepCount }} 篇）</template
            >
          </span>
        </button>
        <div class="kn-row-ops">
          <button type="button" class="btn ghost sm" @click="startRename(item)">改名</button>
          <!-- 排序（N3 的 sort）：与同一个父下面的邻居交换；到边界就不给点 -->
          <span class="kn-order">
            <button
              type="button"
              class="btn ghost sm kn-order-btn"
              :disabled="busy || !canMoveOrder(item, -1)"
              title="上移一位"
              @click="moveOrder(item, -1)"
            >
              ↑
            </button>
            <button
              type="button"
              class="btn ghost sm kn-order-btn"
              :disabled="busy || !canMoveOrder(item, 1)"
              title="下移一位"
              @click="moveOrder(item, 1)"
            >
              ↓
            </button>
          </span>
          <!-- 移父级（N3 的 `parent_id`）：不许移到自己或自己的子集合，所以选项里先排除 -->
          <select
            class="kn-move"
            :value="String(item.parentId ?? '')"
            :disabled="busy"
            title="把整个集合移到别的集合下面（也可以移回顶层）"
            @change="moveTo(item, $event.target.value)"
          >
            <option value="">移到顶层</option>
            <option v-for="target in parentOptionsFor(item)" :key="target.id" :value="String(target.id)">
              {{ target.indent }}{{ target.name }}
            </option>
          </select>
          <template v-if="confirmingId === item.id">
            <span class="kn-confirm-note">只删集合，文献保留并回到「未归类」</span>
            <button type="button" class="btn danger sm" :disabled="busy" @click="remove(item)">
              确认删除
            </button>
            <button type="button" class="btn ghost sm" @click="confirmingId = null">再想想</button>
          </template>
          <button v-else type="button" class="btn ghost sm" @click="confirmingId = item.id">
            删除
          </button>
        </div>
      </li>
    </ul>

    <!-- 未归类：不是一个"集合"（集合是手建的容器），而是一条**固定规则**；
         所以它单独摆一行、并说清它是什么，不混进上面的列表。 -->
    <div v-if="unfiledCount !== null" class="card kn-unfiled">
      <button type="button" class="kn-row-main" @click="openUnfiled">
        <span class="kn-name">未归类</span>
        <span class="kn-num">{{ unfiledCount }} 篇</span>
      </button>
    </div>

    <div v-if="!treeRows.length && !loading && !loadError" class="kn-empty">
      还没有集合
    </div>

    </template>
    <template v-if="tab === 'smart'">
    <!-- ==================== 智能集合（契约 N9–N11） ====================
         与"集合"的区别：集合是**手建的容器**，智能集合是**一条规则**
         （"状态 = 待读"），文献自己进进出出，不用手动搬。
         ⚠️ **内置的那几条不许删**（契约 N11 回 400），所以按钮就不给它。 -->
    <section class="kn-smart">
      <div class="kn-top">
        <div>
          <h2 class="kn-h2">智能集合</h2>
        </div>
      </div>

      <ul v-if="smart.length" class="kn-list">
        <li v-for="item in smart" :key="item.id" class="card kn-row">
          <button type="button" class="kn-row-main" @click="openSmart(item)">
            <span class="kn-name">{{ item.name }}</span>
            <span class="kn-num">{{ item.count ?? 0 }} 篇</span>
          </button>
          <span class="chip kn-kind">{{ ruleText(item.query) }}</span>
          <span v-if="item.builtin" class="kn-hint">内置</span>
          <button v-else type="button" class="btn ghost sm" @click="removeSmart(item)">删除</button>
        </li>
      </ul>
      <p v-else-if="!loadError" class="kn-empty">还没有智能集合</p>

      <form class="kn-editor" @submit.prevent="createSmart">
        <input
          v-model="smartName"
          class="kn-input"
          type="text"
          maxlength="40"
          placeholder="新智能集合的名字，例如：还没读的方法类"
        />
        <select v-model="smartStatus" class="kn-input kn-select">
          <option value="todo">规则：状态 = 待读</option>
          <option value="reading">规则：状态 = 在读</option>
          <option value="done">规则：状态 = 已读</option>
        </select>
        <button type="submit" class="btn primary sm" :disabled="smartBusy || !smartName.trim()">
          建
        </button>
      </form>
      <p v-if="smartError" class="kn-note kn-note-err">{{ smartError }}</p>
    </section>

    </template>
    <p v-if="toast" class="kn-note">{{ toast }}</p>
  </section>
</template>

<script setup>
/**
 * 集合整页（N1–N4 + N8 的 `unfiled`）。**只做这一件事**：看出我有哪些集合、增删改、点进去筛。
 *
 * 三条口径：
 * 1. ⭐ **删集合不删文献**（契约 N4 的 `moved_to_parent`）——所以删除确认里必须这么说，
 *    用户才敢点；
 * 2. ⭐ **"未归类"是规则不是集合**：它由 `?unfiled=1` 现算，不落库、不许改名；
 * 3. ⭐ 收藏都在后端：建/改名/删都**先请求成功再改本地**，失败如实说（不乐观更新，
 *    否则失败后界面是个骗子）。
 */
import { computed, onMounted, ref } from 'vue'

import { apiJson } from '../auth'
import { navigate } from '../router'
import { loadTasksAndSync } from '../stores/useLibrary'
import { collections, errors as knowledgeErrors, loadKnowledge, smartCollections } from '../stores/useKnowledge'

const loading = ref(false)
const tab = ref('tree')
const busy = ref(false)
const error = ref('')
const toast = ref('')

/** W4 / F-20：初始加载失败落在 useKnowledge.errors（allSettled 不抛），以前页面只读本地 error → 显示成「还没有集合」。 */
const loadError = computed(() => {
  if (error.value) return error.value
  if (tab.value === 'smart') return knowledgeErrors.value.smart || knowledgeErrors.value.collections || ''
  return knowledgeErrors.value.collections || ''
})

/** `'new'` = 正在建；数字 = 正在改那条的 id；`null` = 没在编辑 */
const editing = ref(null)
const draftName = ref('')
/** 新建时选的父集合（'' = 顶层） */
const draftParent = ref('')
const confirmingId = ref(null)
const unfiledCount = ref(null)

const countsText = computed(() => {
  if (collections.value.length) return `${collections.value.length} 个集合`
  return knowledgeErrors.value.collections ? '暂时取不到' : '0 个集合'
})

function messageOf(err, fallback) {
  return err && err.message ? String(err.message) : fallback
}

async function load() {
  loading.value = true
  error.value = ''
  await loadKnowledge()
  // 「未归类」的篇数：现查一次（没有专门接口，`?unfiled=1` 就是它的口径）
  try {
    const rows = await apiJson('/api/tasks?unfiled=1')
    unfiledCount.value = Array.isArray(rows) ? rows.length : 0
  } catch {
    unfiledCount.value = null // 拿不到就不显示数字（不编 0）
  }
  loading.value = false
}

// ---------------------------------------------------------------- 树（parent_id）
//
// ⚠️ 后端早就支持嵌套（`parent_id`、防环、同父去重、删除时子集合上提到父级），
// 前端以前只平铺——这里把它画成树。
// 硬约束：父级选项里**不能出现自己和自己的后代**（后端会 400，界面别让人点到）。

/** 扁平 → 树（DFS 展开成带 depth 的行；父级不存在的挂到顶层，不丢行）。 */
const treeRows = computed(() => {
  const byParent = new Map()
  for (const item of collections.value) {
    const key = item.parentId ?? null
    if (!byParent.has(key)) byParent.set(key, [])
    byParent.get(key).push(item)
  }
  const rows = []
  const seen = new Set()
  const walk = (parentId, depth) => {
    for (const item of byParent.get(parentId) || []) {
      if (seen.has(item.id)) continue // 数据里有环也不许无限递归
      seen.add(item.id)
      rows.push({ ...item, depth })
      walk(item.id, depth + 1)
    }
  }
  walk(null, 0)
  // 父级不在列表里的（数据异常）也要显示，否则"消失了"比"位置怪"更糟
  for (const item of collections.value) {
    if (!seen.has(item.id)) rows.push({ ...item, depth: 0 })
  }
  return rows
})

/** 含子集合的篇数比直接成员多时才需要额外说明（否则两个数一样，写了是噪音）。 */
function showDeep(item) {
  return (item.deepCount ?? 0) > (item.count ?? 0)
}

/** 某集合的所有后代 id（移动时要把它们从选项里排除，否则后端 400）。 */
function descendantIdsOf(id) {
  const children = new Map()
  for (const item of collections.value) {
    const key = item.parentId ?? null
    if (!children.has(key)) children.set(key, [])
    children.get(key).push(item)
  }
  const out = new Set()
  const walk = (parentId) => {
    for (const item of children.get(parentId) || []) {
      if (out.has(item.id)) continue
      out.add(item.id)
      walk(item.id)
    }
  }
  walk(id)
  return out
}

/** 父级选项（缩进显示层级）；传了 item 就排除它自己和它的后代。 */
function parentOptionsFor(item) {
  const banned = item ? new Set([item.id, ...descendantIdsOf(item.id)]) : new Set()
  return treeRows.value
    .filter((row) => !banned.has(row.id))
    .map((row) => ({
      id: row.id,
      name: row.name,
      indent: '　'.repeat(row.depth),
    }))
}

/** 同一个父下面的兄弟（按界面显示顺序：后端已按 `sort, id` 排好）。 */
function siblingsOf(item) {
  return treeRows.value.filter((row) => (row.parentId ?? null) === (item.parentId ?? null))
}

/** 能不能往那个方向移（边界不给点，别让人点了没反应）。 */
function canMoveOrder(item, delta) {
  const siblings = siblingsOf(item)
  const index = siblings.findIndex((row) => row.id === item.id)
  if (index < 0) return false
  return index + delta >= 0 && index + delta < siblings.length
}

/**
 * 上移 / 下移：与同父邻居**交换 `sort`**。
 *
 * ⚠️ 两个坑：
 * 1. 后端排序键是 `sort, id`——`sort` 全相等时就退化成按 id 排，交换看不出来。
 *    所以这里**整组重排成 10/20/30…**，保证顺序是显式的；
 * 2. 只 PATCH 变了的那两个（别为了排序把整组都写一遍）。
 */
async function moveOrder(item, delta) {
  if (!canMoveOrder(item, delta)) return
  const siblings = siblingsOf(item)
  const index = siblings.findIndex((row) => row.id === item.id)
  const target = index + delta
  const reordered = [...siblings]
  ;[reordered[index], reordered[target]] = [reordered[target], reordered[index]]

  busy.value = true
  error.value = ''
  try {
    const changed = []
    for (const [position, row] of reordered.entries()) {
      const nextSort = (position + 1) * 10
      if ((row.sort ?? 0) === nextSort) continue
      changed.push(
        apiJson(`/api/collections/${row.id}`, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sort: nextSort }),
        }),
      )
    }
    await Promise.all(changed)
    toast.value = delta < 0 ? `「${item.name}」上移了一位` : `「${item.name}」下移了一位`
    await load()
  } catch (err) {
    error.value = `没调整成（${messageOf(err, '网络或服务异常')}）`
    await load() // 失败要把顺序弹回真实值，别停在假顺序上
  } finally {
    busy.value = false
  }
}

/** 移动（N3 的 `parent_id`；传空 = 移到顶层）。 */
async function moveTo(item, rawParent) {
  const parentId = rawParent === '' ? null : Number(rawParent)
  if ((item.parentId ?? null) === parentId) return
  busy.value = true
  error.value = ''
  try {
    await apiJson(`/api/collections/${item.id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ parent_id: parentId }),
    })
    toast.value = parentId
      ? `已把「${item.name}」移到「${collections.value.find((c) => c.id === parentId)?.name || '上级'}」下面`
      : `已把「${item.name}」移到顶层`
    await load()
  } catch (err) {
    error.value = `没移成（${messageOf(err, '网络或服务异常')}）`
    await load() // 失败要把下拉弹回真实父级，别停在用户选的那项
  } finally {
    busy.value = false
  }
}

onMounted(load)

function startCreate() {
  editing.value = 'new'
  draftName.value = ''
  draftParent.value = ''
  error.value = ''
}

function startRename(item) {
  editing.value = item.id
  draftName.value = item.name
  error.value = ''
}

function cancelEditor() {
  editing.value = null
  draftName.value = ''
}

async function submitEditor() {
  const name = draftName.value.trim()
  if (!name || busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (editing.value === 'new') {
      await apiJson('/api/collections', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name,
          parent_id: draftParent.value === '' ? null : Number(draftParent.value),
        }),
      })
      toast.value = `已建集合「${name}」`
    } else {
      await apiJson(`/api/collections/${editing.value}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name }),
      })
      toast.value = `已改名为「${name}」`
    }
    cancelEditor()
    await load()
  } catch (err) {
    error.value = `没保存成功（${messageOf(err, '网络或服务异常')}）`
  } finally {
    busy.value = false
  }
}

async function remove(item) {
  busy.value = true
  error.value = ''
  try {
    // ⚠️ 子集合的数量要在删之前数（删完就查不到了）
    const childCount = collections.value.filter(
      (row) => (row.parentId ?? null) === item.id,
    ).length
    await apiJson(`/api/collections/${item.id}`, { method: 'DELETE' })
    confirmingId.value = null
    // ⭐ 说清三件事：文献没删、子集合去哪了、能不能找回
    const childNote =
      childCount > 0
        ? `它的 ${childCount} 个子集合已挂到上一级（${item.parentId ? '原父集合' : '顶层'}），不会跟着消失；`
        : ''
    toast.value = `已删除集合「${item.name}」——${childNote}里面的文献还在，只是回到了「未归类」`
    await load()
  } catch (err) {
    error.value = `没删掉（${messageOf(err, '网络或服务异常')}）`
  } finally {
    busy.value = false
  }
}

/** 点集合 = 去历史记录看它里面的文献（筛的是**直接成员**，与集合计数同一口径）。 */
async function openCollection(item) {
  await loadTasksAndSync({ collection_id: item.id })
  navigate('library')
}

async function openUnfiled() {
  await loadTasksAndSync({ unfiled: 1 })
  navigate('library')
}

// ---------------------------------------------------------------- 智能集合（N9–N11）
const smart = smartCollections
const smartName = ref('')
const smartStatus = ref('todo')
const smartBusy = ref(false)
const smartError = ref('')

const STATUS_TEXT = { todo: '状态 = 待读', reading: '状态 = 在读', done: '状态 = 已读' }

/** 规则 → 人话（"规则即数据"：不能只显示名字，用户要看得见它凭什么收文献）。 */
function ruleText(query) {
  const parts = query?.all
  if (!Array.isArray(parts) || !parts.length) return '规则未给出'
  return parts
    .map((part) => {
      const field = part?.field === 'reading_status' ? '状态' : String(part?.field ?? '?')
      const value = STATUS_TEXT[part?.value] || String(part?.value ?? '?')
      return part?.field === 'reading_status' ? `状态 = ${value.replace('状态 = ', '')}` : `${field} ${part?.op ?? '?'} ${value}`
    })
    .join('，')
}

async function createSmart() {
  const name = smartName.value.trim()
  if (!name || smartBusy.value) return
  smartBusy.value = true
  smartError.value = ''
  try {
    await apiJson('/api/smart-collections', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        name,
        query: { all: [{ field: 'reading_status', op: 'eq', value: smartStatus.value }] },
      }),
    })
    smartName.value = ''
    toast.value = `已建智能集合「${name}」`
    await load()
  } catch (err) {
    smartError.value = `没建成（${messageOf(err, '网络或服务异常')}）`
  } finally {
    smartBusy.value = false
  }
}

async function removeSmart(item) {
  smartError.value = ''
  try {
    await apiJson(`/api/smart-collections/${item.id}`, { method: 'DELETE' })
    toast.value = `已删除智能集合「${item.name}」——文献一篇都没动`
    await load()
  } catch (err) {
    smartError.value = `没删掉（${messageOf(err, '网络或服务异常')}）`
  }
}

async function openSmart(item) {
  await loadTasksAndSync({ smart_id: item.id })
  navigate('library')
}
</script>

<style scoped>
/* 仅桌面宽屏（≥1100px）：窄屏沿用既有样式，不做改动 */
@media (min-width: 1100px) {
  :global(.dw-main:has(.kn-coll)) {
    background: #F7F6F3;
  }

  .dw .kn-coll {
    --lib-accent: #8B83C9;
    --lib-accent-ink: #655DB0;
    --lib-soft: #EEEBFA;
    --lib-ink: #34343D;
    --lib-muted: #777782;
    --lib-line: #E7E5E1;
    --lib-shadow: 0 1px 2px rgba(52, 52, 61, 0.04), 0 6px 16px rgba(52, 52, 61, 0.04);
    max-width: 1080px;
    margin: 0 auto;
    padding: 24px 24px 40px;
    color: var(--lib-ink);
  }

  .dw .kn-coll .kn-top {
    align-items: center;
    gap: 12px;
  }

  .dw .kn-coll .kn-t {
    margin: 0;
    color: var(--lib-ink);
    font-size: 27px;
    font-weight: 600;
    line-height: 1.3;
    letter-spacing: -0.01em;
  }

  .dw .kn-coll .kn-count {
    color: var(--lib-muted);
    font-size: 13px;
    font-variant-numeric: tabular-nums;
  }

  .dw .kn-coll .kn-tabs {
    gap: 4px;
    margin: 16px 0 0;
    border-bottom: 1px solid var(--lib-line);
  }

  .dw .kn-coll .kn-tabs button {
    padding: 8px 12px;
    border: 0;
    border-bottom: 2px solid transparent;
    background: transparent;
    color: var(--lib-muted);
    font: inherit;
    font-size: 14px;
    cursor: pointer;
  }

  .dw .kn-coll .kn-tabs button:hover {
    color: var(--lib-ink);
  }

  .dw .kn-coll .kn-tabs button.on {
    border-bottom-color: var(--lib-accent);
    color: var(--lib-accent-ink);
    font-weight: 600;
  }

  .dw .kn-coll .kn-tabs button:focus-visible {
    outline: 2px solid var(--lib-accent);
    outline-offset: 2px;
  }

  .dw .kn-coll .kn-note {
    margin: 12px 0 0;
    color: var(--lib-muted);
    font-size: 13px;
  }

  .dw .kn-coll .kn-note-err {
    color: #B5473F;
  }

  .dw .kn-coll .kn-retry {
    margin-left: 8px;
  }

  .dw .kn-coll .kn-editor {
    gap: 8px;
    margin-top: 14px;
  }

  .dw .kn-coll .kn-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin: 14px 0 0;
    padding: 0;
    list-style: none;
  }

  .dw .kn-coll .kn-row {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px 10px;
    padding: 10px 16px;
    border: 1px solid var(--lib-line);
    border-radius: 12px;
    background: #fff;
    box-shadow: var(--lib-shadow);
    transition: border-color 0.15s ease;
  }

  .dw .kn-coll .kn-row:hover {
    border-color: #D5CFEE;
  }

  .dw .kn-coll .kn-row-main {
    display: flex;
    align-items: baseline;
    flex: 1;
    gap: 10px;
    min-width: 0;
    padding: 6px 8px;
    border: 0;
    border-radius: 8px;
    background: none;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
  }

  .dw .kn-coll .kn-row-main:hover {
    background: #F7F6F3;
  }

  .dw .kn-coll .kn-row-main:focus-visible {
    outline: 2px solid var(--lib-accent);
    outline-offset: 2px;
  }

  .dw .kn-coll .kn-name {
    min-width: 0;
    overflow: hidden;
    color: var(--lib-ink);
    font-size: 15px;
    font-weight: 600;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .dw .kn-coll .kn-num {
    flex: none;
    color: var(--lib-muted);
    font-size: 13px;
    font-variant-numeric: tabular-nums;
  }

  .dw .kn-coll .kn-branch {
    flex: none;
    color: var(--lib-muted);
  }

  .dw .kn-coll .kn-row-ops {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 4px;
  }

  .dw .kn-coll .kn-order {
    display: inline-flex;
    gap: 2px;
  }

  .dw .kn-coll .kn-order-btn {
    min-width: 28px;
    padding: 4px 6px;
  }

  .dw .kn-coll .kn-move {
    max-width: 150px;
    min-height: 32px;
    padding: 4px 8px;
    border: 1px solid var(--lib-line);
    border-radius: 8px;
    background: #fff;
    color: var(--lib-ink);
    font: inherit;
    font-size: 13px;
  }

  .dw .kn-coll .kn-kind {
    flex: none;
    padding: 2px 9px;
    border-radius: 999px;
    background: #F0EFEC;
    color: var(--lib-muted);
    font-size: 12px;
    line-height: 1.5;
  }

  .dw .kn-coll .kn-hint {
    flex: none;
    margin: 0;
    color: var(--lib-muted);
    font-size: 12px;
  }

  .dw .kn-coll .kn-confirm-note {
    color: var(--lib-muted);
    font-size: 13px;
  }

  .dw .kn-coll .kn-unfiled {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-top: 10px;
    padding: 10px 16px;
    border: 1px solid var(--lib-line);
    border-radius: 12px;
    background: #fff;
    box-shadow: var(--lib-shadow);
  }

  .dw .kn-coll .kn-unfiled .kn-row-main {
    flex: 1;
  }

  .dw .kn-coll .kn-empty {
    margin-top: 20px;
    padding: 36px 16px;
    border: 0;
    background: transparent;
    color: var(--lib-muted);
    font-size: 16px;
    line-height: 1.6;
    text-align: center;
  }

  .dw .kn-coll .kn-smart {
    margin-top: 18px;
    padding-top: 0;
    border-top: 0;
  }

  .dw .kn-coll .kn-smart .kn-top {
    display: block;
  }

  .dw .kn-coll .kn-h2 {
    margin: 0;
    color: var(--lib-ink);
    font-size: 20px;
    font-weight: 600;
  }
}
</style>
