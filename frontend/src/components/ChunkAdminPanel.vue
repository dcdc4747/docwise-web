<template>
  <section class="wk-panel" aria-label="块管理">
    <div class="wk-panel-head">
      <div>
        <h2 class="wk-panel-title">块管理</h2>
        <p class="wk-panel-sub">
          按文档查看切块代、块类型与修订历史；非表格块可编辑、回滚、锁定、归档与恢复。
        </p>
      </div>
      <button type="button" class="btn ghost sm" :disabled="loading" @click="reloadAll">
        {{ loading ? '加载中…' : '刷新' }}
      </button>
    </div>

    <p v-if="!hasDocument" class="wk-hint" data-role="chunk-need-document">
      请先在上方输入文档编号并点「应用文档编号」，再查看块列表。
    </p>

    <template v-else>
      <HonestNote
        v-if="switchOff"
        class="wk-note"
        data-role="chunk-blocked"
        text="分块管理功能暂时关闭，请联系管理员开启后再试。"
      />
      <HonestNote
        v-else-if="notMigrated"
        class="wk-note"
        data-role="chunk-blocked"
        text="分块数据还没准备好（需要管理员完成初始化）——当前不能查看或修改分块。"
      />
      <HonestNote
        v-else-if="listError && !showLegacy"
        class="wk-note"
        data-role="chunk-list-error"
        :text="listError"
      />

      <!-- P0 返工：演示库未迁移 WeKnora v2（documents 为空）→ /api/chunks 报 document_not_found；
           但同一篇在任务详情里有旧版 task_blocks（如 183 块）。这里用同一份旧版块只读展示，
           数量与「详情」一致，不再出现「文档不存在 / 0 块」与「详情 183 块」互相打架。 -->
      <section v-if="listError && showLegacy" class="wk-legacy" data-role="chunk-legacy">
        <HonestNote class="wk-note" data-role="chunk-legacy-note" :text="legacyNote" />
        <p v-if="legacyError" class="wk-error">{{ legacyError }}</p>
        <p v-else-if="legacyLoading" class="wk-state">正在读取分块…</p>
        <template v-else>
          <div class="wk-list-meta">
            <span data-role="chunk-legacy-count">分块列表 {{ legacyCount }} 块（只读）</span>
            <span>与「详情」同源</span>
          </div>
          <ul class="wk-list wk-legacy-list" aria-label="只读分块列表">
            <li
              v-for="block in legacyBlocks"
              :key="block.block_id"
              class="wk-legacy-row"
              data-role="chunk-legacy-row"
            >
              <div class="wk-row-top">
                <span class="wk-badge">{{ legacyTypeLabel(block.type) }}</span>
                <span class="wk-row-key">{{ legacyPositionLabel(block.block_id) }}</span>
              </div>
              <div class="wk-row-text">{{ previewText(block.text, block) }}</div>
              <div v-if="block.translated" class="wk-row-text wk-legacy-zh">
                {{ previewText(block.translated, { source: 'engine' }) }}
              </div>
              <div v-if="block.error" class="wk-error">{{ safeBlockError(block.error) }}</div>
            </li>
          </ul>
        </template>
      </section>

      <div v-if="!blocked" class="wk-filters" role="search" aria-label="块列表筛选">
        <label class="wk-field">
          <span>切块代</span>
          <input
            v-model="generationInput"
            class="wk-input"
            type="text"
            placeholder="留空用当前代"
            aria-label="切块代"
            @keydown.enter="applyFilters"
          />
        </label>
        <label class="wk-field">
          <span>块类型</span>
          <select v-model="chunkType" class="wk-input" aria-label="块类型" @change="applyFilters">
            <option value="">全部类型</option>
            <option v-for="opt in CHUNK_TYPES" :key="opt" :value="opt">
              {{ chunkTypeLabel(opt) }}
            </option>
          </select>
        </label>
        <label class="wk-field">
          <span>状态</span>
          <select v-model="statusFilter" class="wk-input" aria-label="块状态" @change="applyFilters">
            <option value="">全部状态</option>
            <option value="active">生效中</option>
            <option value="archived">已归档</option>
          </select>
        </label>
        <button type="button" class="btn sm wk-apply" :disabled="loading" @click="applyFilters">
          应用筛选
        </button>
      </div>

      <div v-if="!blocked" class="wk-layout">
        <div class="wk-list-col">
          <div class="wk-list-meta">
            <span data-role="chunk-generation">
              当前代：{{ generation || '未返回' }}
            </span>
            <!-- W1 / F-09：接口只返回当前页（limit 20）与 next_cursor，没有 total；
                 写「共 N 块」会把本页数说成总数——改为「本页 N 块」并说明还有没有下一页 -->
            <span data-role="chunk-count">
              本页 {{ items.length }} 块<template v-if="nextCursor">（还有下一页）</template><template v-else-if="items.length">（已到末页）</template>
            </span>
          </div>

          <p v-if="loading && !items.length" class="wk-state" data-role="chunk-loading">
            正在读取块列表…
          </p>
          <p
            v-else-if="!items.length && !listError && !switchOff && !notMigrated"
            class="wk-state"
            data-role="chunk-empty"
          >
            这个文档在当前代下没有符合条件的块。
          </p>

          <ul v-if="items.length" class="wk-list" aria-label="块列表">
            <li v-for="item in items" :key="item.chunk_key">
              <button
                type="button"
                class="wk-row"
                :class="{ on: selectedKey === item.chunk_key }"
                data-role="chunk-row"
                :aria-pressed="selectedKey === item.chunk_key ? 'true' : 'false'"
                @click="openChunk(item)"
              >
                <span class="wk-row-top">
                  <span class="wk-badge">{{ chunkTypeLabel(item.chunk_type) }}</span>
                  <span class="wk-row-key" :title="item.chunk_key">{{ item.chunk_key }}</span>
                </span>
                <span class="wk-row-text">{{ previewText(item.text) }}</span>
                <span class="wk-row-meta">
                  <span>{{ pageLabel(item.page) || '页码未知' }}</span>
                  <span>修订 {{ item.revision ?? '?' }}</span>
                  <span>索引 {{ indexStateLabel(item.index_state) }}</span>
                  <span>{{ chunkStatusLabel(item.status) }}</span>
                  <span v-if="item.locked" class="wk-lock-tag">已锁定</span>
                </span>
              </button>
            </li>
          </ul>

          <div class="wk-pager" aria-label="分页">
            <button
              type="button"
              class="btn ghost sm"
              data-role="chunk-prev"
              :disabled="!cursorStack.length || loading"
              @click="prevPage"
            >
              上一页
            </button>
            <button
              type="button"
              class="btn ghost sm"
              data-role="chunk-next"
              :disabled="!nextCursor || loading"
              @click="nextPage"
            >
              下一页
            </button>
          </div>
        </div>

        <div class="wk-detail-col" aria-live="polite">
          <p v-if="detailLoading" class="wk-state" data-role="chunk-detail-loading">
            正在读取块详情…
          </p>
          <p v-else-if="!detail && !detailError" class="wk-state" data-role="chunk-detail-empty">
            从左侧选一个块查看详情、编辑或回滚。
          </p>
          <p v-if="detailError" class="wk-error" role="alert" data-role="chunk-detail-error">
            {{ detailError }}
          </p>

          <template v-if="detail">
            <div class="wk-detail-head">
              <h3 class="wk-detail-title">块详情</h3>
              <span class="wk-badge">{{ chunkTypeLabel(detail.chunk_type) }}</span>
              <span class="wk-badge">{{ chunkStatusLabel(detail.status) }}</span>
              <span v-if="detail.locked" class="wk-badge wk-lock-tag">已锁定</span>
            </div>

            <dl class="wk-meta-grid">
              <div>
                <dt>块键</dt>
                <dd class="wk-mono" data-role="chunk-detail-key">{{ detail.chunk_key }}</dd>
              </div>
              <div>
                <dt>切块代</dt>
                <dd>{{ detail.generation || '未返回' }}</dd>
              </div>
              <div>
                <dt>页码 / 修订</dt>
                <dd>{{ pageLabel(detail.page) || '页码未知' }} · 修订 {{ detail.revision ?? '未返回' }}</dd>
              </div>
              <div>
                <dt>索引状态</dt>
                <dd data-role="chunk-index-state">{{ indexStateLabel(detail.index_state) }}</dd>
              </div>
              <div v-if="detail.table_number || detail.table_key">
                <dt>表格</dt>
                <dd>{{ detail.table_number || detail.table_key }}</dd>
              </div>
            </dl>

            <div class="wk-actions" aria-label="块操作">
              <button
                type="button"
                class="btn ghost sm"
                data-role="chunk-lock"
                :disabled="busy"
                @click="toggleLock"
              >
                {{ detail.locked ? '解锁' : '锁定' }}
              </button>
              <button
                v-if="detail.status !== 'archived'"
                type="button"
                class="btn ghost sm"
                data-role="chunk-archive"
                :disabled="busy || !canArchiveChunk(detail)"
                :title="canArchiveChunk(detail) ? '' : '表格 / 受保护块不可归档'"
                @click="archiveCurrent"
              >
                归档
              </button>
              <button
                v-else
                type="button"
                class="btn ghost sm"
                data-role="chunk-restore"
                :disabled="busy"
                @click="restoreCurrent"
              >
                恢复归档
              </button>
            </div>

            <p v-if="actionError" class="wk-error" role="alert" data-role="chunk-error">
              {{ actionError }}
            </p>
            <p v-if="actionNotice" class="wk-notice" data-role="chunk-notice">
              {{ actionNotice }}
            </p>
            <p
              v-if="reindexText"
              class="wk-notice"
              data-role="reindex-result"
            >
              {{ reindexText }}
            </p>

            <section class="wk-section" aria-label="块文本">
              <h4 class="wk-h">块文本</h4>
              <p class="wk-text" data-role="chunk-detail-text">{{ cleanText(detail.text, detail) }}</p>
              <p
                v-if="cleanText(detail.markdown, detail) && cleanText(detail.markdown, detail) !== cleanText(detail.text, detail)"
                class="wk-text-sub"
              >
                格式预览：{{ cleanText(detail.markdown, detail) }}
              </p>
            </section>

            <p v-if="editBlockedReason" class="wk-hint" data-role="readonly-hint">
              {{ editBlockedReason }}
            </p>

            <form
              v-else
              class="wk-edit-form"
              data-role="chunk-edit-form"
              @submit.prevent="submitEdit"
            >
              <h4 class="wk-h">编辑此块</h4>
              <label class="wk-field">
                <span>新文本</span>
                <textarea
                  v-model="editText"
                  class="wk-input wk-textarea"
                  rows="5"
                  aria-label="新文本"
                />
              </label>
              <label class="wk-field">
                <span>备注（可选，最多 500 字）</span>
                <input
                  v-model="editNote"
                  class="wk-input"
                  type="text"
                  maxlength="500"
                  aria-label="编辑备注"
                  placeholder="为什么改这一段"
                />
              </label>
              <label class="wk-check">
                <input v-model="editReindex" type="checkbox" />
                <span>保存后同步更新检索</span>
              </label>
              <button
                type="submit"
                class="btn primary sm"
                data-role="chunk-save"
                :disabled="busy"
              >
                {{ busy ? '保存中…' : '保存修改' }}
              </button>
            </form>

            <section class="wk-section" aria-label="修订历史">
              <div class="wk-section-head">
                <h4 class="wk-h">修订历史</h4>
                <button
                  type="button"
                  class="btn ghost sm"
                  data-role="chunk-revisions-refresh"
                  :disabled="revisionsLoading"
                  @click="loadRevisions"
                >
                  {{ revisionsLoading ? '读取中…' : '刷新修订' }}
                </button>
              </div>
              <p v-if="revisionsLoading && !revisions.length" class="wk-state">
                正在读取修订历史…
              </p>
              <p v-else-if="!revisions.length" class="wk-state" data-role="chunk-revisions-empty">
                还没有修订记录。
              </p>
              <ol v-else class="wk-revisions" data-role="chunk-revisions">
                <li
                  v-for="rev in viewRevisions"
                  :key="rev.revision_id || rev.revision"
                  class="wk-rev"
                  data-role="chunk-revision"
                >
                  <div class="wk-rev-head">
                    <strong>修订 {{ rev.revision }}</strong>
                    <span class="wk-badge">{{ actionLabel(rev.action) }}</span>
                    <span class="wk-muted">{{ rev.actorText }}</span>
                    <time v-if="rev.created_at" class="wk-muted">{{ rev.created_at }}</time>
                  </div>
                  <p v-if="rev.noteText" class="wk-rev-note">说明：{{ rev.noteText }}</p>
                  <p class="wk-rev-text">{{ rev.preview }}</p>
                  <button
                    type="button"
                    class="btn ghost sm"
                    data-role="chunk-rollback"
                    :disabled="busy || !canRollbackRevision(detail, rev)"
                    :title="
                      canRollbackRevision(detail, rev)
                        ? '回滚到此修订'
                        : '只能回滚到更早的修订；表格块 / 已归档块不可回滚'
                    "
                    @click="rollbackTo(rev)"
                  >
                    回滚到此修订
                  </button>
                </li>
              </ol>
            </section>
          </template>
        </div>
      </div>
    </template>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'

import HonestNote from './HonestNote.vue'
import { pageLabel } from '../pageLabel'
import { safeDetail } from '../userError'
import { parseBlockId } from '../blockLabel'
import { cleanBlockText } from '../textClean'
import {
  archiveChunk,
  getChunk,
  listChunkRevisions,
  listChunks,
  lockChunk,
  restoreChunk,
  rollbackChunk,
  updateChunk,
} from '../weknoraApi'
import {
  actionLabel,
  canArchiveChunk,
  canRollbackRevision,
  chunkStatusLabel,
  chunkTypeLabel,
  errorText,
  indexStateLabel,
  isReadOnlyChunk,
  readOnlyReason,
  reindexSummary,
  revisionActorText,
  revisionNoteText,
  revisionPreview,
} from '../weknoraText'

const CHUNK_TYPES = ['paragraph', 'table', 'table_row', 'caption', 'heading', 'formula']

const props = defineProps({
  documentId: { type: [Number, String], default: '' },
  /** P0 返工：旧版块（与任务详情同源），仅在 v2 块库不可用（document_not_found 等）时只读兜底展示。 */
  legacyBlocks: { type: Array, default: () => [] },
  legacyFilename: { type: String, default: '' },
  legacyLoading: { type: Boolean, default: false },
  legacyError: { type: String, default: '' },
  /** 旧版块所属的 taskId（只有它等于当前查看的文档编号时才允许兜底，避免改编号后串显旧块）。 */
  legacyDocumentId: { type: [Number, String], default: '' },
})

const hasDocument = computed(() => {
  const raw = String(props.documentId ?? '').trim()
  return /^\d+$/.test(raw) && Number(raw) >= 1
})
const normalizedDocumentId = computed(() => Number(String(props.documentId).trim()))

const legacyCount = computed(() => props.legacyBlocks.length)
const showLegacy = computed(() => {
  if (!listError.value || !legacyCount.value) return false
  // 只在「确实是 v2 文档不存在」且「当前文档就是读者上下文那篇」时兜底；
  // 别的错误（5xx/断网）或用户改了文档编号 → 不串显旧块，照常显示错误。
  if (listErrorCode.value !== 'document_not_found') return false
  const wanted = String(props.documentId ?? '').trim()
  const own = String(props.legacyDocumentId ?? '').trim()
  return !own || wanted === own
})
const blocked = computed(() => Boolean(switchOff.value || notMigrated.value || listError.value))

const LEGACY_TYPE_LABELS = {
  title: '题名',
  heading: '标题',
  caption: '图注',
  body: '正文',
  paragraph: '段落',
  table: '表格',
  formula: '公式',
  list: '列表',
}
function legacyTypeLabel(type) {
  return LEGACY_TYPE_LABELS[type] || '正文'
}
/** 块编号 → 人话位置（第 X 页 · 第 N 块）：界面不裸露 p0_b0 这类内部编号。 */
function legacyPositionLabel(blockId) {
  const parsed = parseBlockId(blockId)
  if (!parsed) return '位置待定'
  const samePage = props.legacyBlocks.filter((item) => {
    const p = parseBlockId(item && item.block_id)
    return p && p.page === parsed.page
  })
  const pos = samePage.findIndex((item) => item.block_id === blockId)
  return `${pageLabel(parsed.page + 1)} · 第 ${pos >= 0 ? pos + 1 : 1} 块`
}
function legacyPageLabel(blockId) {
  const parsed = parseBlockId(blockId)
  return (parsed && pageLabel(parsed.page + 1)) || '页码未知'
}
function safeBlockError(text) {
  return safeDetail(text) || '这一段处理出错（可重试翻译或提交问题反馈）'
}
const legacyNote = computed(() => {
  const name = props.legacyFilename ? `《${props.legacyFilename}》` : '这篇文献'
  return `${name}共 ${legacyCount.value} 块（与「详情」数量一致），当前为只读查看，暂不支持在这里直接修改。`
})

const items = ref([])
const generation = ref('')
const nextCursor = ref(null)
const cursorStack = ref([])
const currentCursor = ref(null)
const loading = ref(false)
const listError = ref('')
const listErrorCode = ref('')
const switchOff = ref(false)
const notMigrated = ref(false)

const generationInput = ref('')
const chunkType = ref('')
const statusFilter = ref('')

const selectedKey = ref('')
const detail = ref(null)
const detailLoading = ref(false)
const detailError = ref('')
const actionError = ref('')
const actionNotice = ref('')
const reindexText = ref('')
const busy = ref(false)

const editText = ref('')
const editNote = ref('')
const editReindex = ref(true)

const revisions = ref([])
const revisionsLoading = ref(false)

const editBlockedReason = computed(() => {
  if (!detail.value) return ''
  if (isReadOnlyChunk(detail.value)) return readOnlyReason(detail.value)
  if (detail.value.status === 'archived') return '该块已归档，恢复后才能编辑。'
  return ''
})

function previewText(text, block = null) {
  const value = cleanBlockText(text, { texFont: block ? block.source !== 'engine' : true })
  if (!value) return '（空文本）'
  return value.length > 80 ? `${value.slice(0, 80)}…` : value
}

function cleanText(text, block = null) {
  return cleanBlockText(text, { texFont: block ? block.source !== 'engine' : true })
}

const viewRevisions = computed(() =>
  revisions.value.map((rev) => ({
    ...rev,
    actorText: revisionActorText(rev.actor),
    noteText: revisionNoteText(rev.note),
    preview: revisionPreview(rev),
  })),
)

function clearBlocked() {
  listError.value = ''
  listErrorCode.value = ''
  switchOff.value = false
  notMigrated.value = false
}

function applyListError(err) {
  const code = err && err.errorCode
  if (code === 'feature_disabled') {
    switchOff.value = true
    listError.value = ''
    listErrorCode.value = ''
    return
  }
  if (code === 'not_migrated') {
    notMigrated.value = true
    listError.value = ''
    listErrorCode.value = ''
    return
  }
  listError.value = errorText(err)
  listErrorCode.value = code || ''
}

function resetSelection() {
  selectedKey.value = ''
  detail.value = null
  detailError.value = ''
  actionError.value = ''
  actionNotice.value = ''
  reindexText.value = ''
  revisions.value = []
}

async function loadList({ reset = false } = {}) {
  if (!hasDocument.value) return
  if (reset) {
    cursorStack.value = []
    currentCursor.value = null
    clearBlocked()
  }
  loading.value = true
  try {
    const data = await listChunks({
      documentId: normalizedDocumentId.value,
      generation: generationInput.value.trim() || undefined,
      chunkType: chunkType.value || undefined,
      status: statusFilter.value || undefined,
      limit: 20,
      cursor: currentCursor.value || undefined,
    })
    items.value = Array.isArray(data.items) ? data.items : []
    generation.value = data.generation || ''
    nextCursor.value = data.next_cursor || null
    clearBlocked()
  } catch (err) {
    items.value = []
    generation.value = ''
    nextCursor.value = null
    applyListError(err)
  } finally {
    loading.value = false
  }
}

function applyFilters() {
  resetSelection()
  loadList({ reset: true })
}

function reloadAll() {
  clearBlocked()
  loadList({ reset: true })
  if (selectedKey.value) openChunk({ chunk_key: selectedKey.value, generation: detail.value?.generation })
}

function nextPage() {
  if (!nextCursor.value) return
  cursorStack.value = [...cursorStack.value, currentCursor.value]
  currentCursor.value = nextCursor.value
  loadList()
}

function prevPage() {
  if (!cursorStack.value.length) return
  const stack = [...cursorStack.value]
  currentCursor.value = stack.pop() || null
  cursorStack.value = stack
  loadList()
}

function replaceListItem(chunk) {
  if (!chunk) return
  const index = items.value.findIndex((item) => item.chunk_key === chunk.chunk_key)
  if (index >= 0) {
    items.value = items.value.map((item, i) => (i === index ? chunk : item))
  }
}

async function loadRevisions() {
  if (!detail.value) return
  revisionsLoading.value = true
  try {
    const data = await listChunkRevisions(detail.value.chunk_key, { limit: 50 })
    revisions.value = Array.isArray(data.items) ? data.items : []
  } catch (err) {
    actionError.value = errorText(err)
  } finally {
    revisionsLoading.value = false
  }
}

async function openChunk(row) {
  if (!row || !row.chunk_key) return
  selectedKey.value = row.chunk_key
  detailError.value = ''
  actionError.value = ''
  actionNotice.value = ''
  reindexText.value = ''
  detailLoading.value = true
  try {
    const chunk = await getChunk(row.chunk_key, {
      generation: row.generation || generation.value || undefined,
    })
    detail.value = chunk
    editText.value = chunk.text || ''
    editNote.value = ''
    editReindex.value = true
    await loadRevisions()
  } catch (err) {
    detail.value = null
    revisions.value = []
    detailError.value = errorText(err)
  } finally {
    detailLoading.value = false
  }
}

async function submitEdit() {
  if (!detail.value || busy.value) return
  actionError.value = ''
  actionNotice.value = ''
  reindexText.value = ''
  if (!editText.value || !editText.value.trim()) {
    actionError.value = '块文本不能为空（invalid_text）'
    return
  }
  busy.value = true
  try {
    const result = await updateChunk(detail.value.chunk_key, {
      text: editText.value,
      note: editNote.value.trim() || undefined,
      expectedRevision: detail.value.revision,
      reindex: editReindex.value,
      generation: detail.value.generation || undefined,
    })
    detail.value = result.chunk
    replaceListItem(result.chunk)
    editText.value = result.chunk.text || ''
    reindexText.value = reindexSummary(result.reindex)
    actionNotice.value = '已保存修改。'
    await loadRevisions()
  } catch (err) {
    actionError.value = errorText(err)
  } finally {
    busy.value = false
  }
}

async function rollbackTo(rev) {
  if (!detail.value || busy.value) return
  actionError.value = ''
  actionNotice.value = ''
  reindexText.value = ''
  busy.value = true
  try {
    const result = await rollbackChunk(detail.value.chunk_key, {
      revision: rev.revision,
      expectedRevision: detail.value.revision,
      generation: detail.value.generation || undefined,
    })
    detail.value = result.chunk
    replaceListItem(result.chunk)
    editText.value = result.chunk.text || ''
    reindexText.value = reindexSummary(result.reindex)
    actionNotice.value = `已回滚到修订 ${rev.revision}。`
    await loadRevisions()
  } catch (err) {
    actionError.value = errorText(err)
  } finally {
    busy.value = false
  }
}

async function toggleLock() {
  if (!detail.value || busy.value) return
  actionError.value = ''
  actionNotice.value = ''
  busy.value = true
  try {
    const chunk = await lockChunk(detail.value.chunk_key, !detail.value.locked, {
      generation: detail.value.generation || undefined,
    })
    detail.value = chunk
    replaceListItem(chunk)
    actionNotice.value = chunk.locked ? '已锁定该块。' : '已解锁该块。'
  } catch (err) {
    actionError.value = errorText(err)
  } finally {
    busy.value = false
  }
}

async function archiveCurrent() {
  if (!detail.value || busy.value) return
  actionError.value = ''
  actionNotice.value = ''
  busy.value = true
  try {
    const chunk = await archiveChunk(detail.value.chunk_key, {
      generation: detail.value.generation || undefined,
    })
    detail.value = chunk
    replaceListItem(chunk)
    actionNotice.value = '已归档该块。'
  } catch (err) {
    actionError.value = errorText(err)
  } finally {
    busy.value = false
  }
}

async function restoreCurrent() {
  if (!detail.value || busy.value) return
  actionError.value = ''
  actionNotice.value = ''
  busy.value = true
  try {
    const chunk = await restoreChunk(detail.value.chunk_key, {
      generation: detail.value.generation || undefined,
    })
    detail.value = chunk
    replaceListItem(chunk)
    actionNotice.value = '已恢复该块。'
  } catch (err) {
    actionError.value = errorText(err)
  } finally {
    busy.value = false
  }
}

watch(
  () => props.documentId,
  (value) => {
    resetSelection()
    items.value = []
    generation.value = ''
    nextCursor.value = null
    cursorStack.value = []
    currentCursor.value = null
    clearBlocked()
    if (value && hasDocument.value) loadList({ reset: true })
  },
  { immediate: true },
)
</script>

<style scoped>
.wk-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.wk-panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}
.wk-panel-title {
  margin: 0;
  font-size: 17px;
}
.wk-panel-sub {
  margin: 4px 0 0;
  color: var(--muted, #6b7280);
  font-size: 13px;
}
.wk-hint,
.wk-state {
  margin: 0;
  color: var(--muted, #6b7280);
  font-size: 13px;
}
.wk-error {
  margin: 0;
  padding: 8px 10px;
  border-radius: var(--r-sm, 6px);
  background: rgba(220, 38, 38, 0.08);
  color: var(--danger-ink, #a01f1f);
  font-size: 13px;
}
.wk-notice {
  margin: 0;
  padding: 8px 10px;
  border-radius: var(--r-sm, 6px);
  background: var(--accent-soft, rgba(61, 82, 150, 0.1));
  color: var(--accent-hi, #31437c);
  font-size: 13px;
}
.wk-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 10px;
}
.wk-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12.5px;
  color: var(--muted, #6b7280);
}
.wk-input {
  min-height: 32px;
  padding: 5px 8px;
  border: 1px solid var(--line, #e5e7eb);
  border-radius: var(--r-sm, 6px);
  background: var(--surface, #fff);
  color: var(--ink, #1f2329);
  font: inherit;
  font-size: 13px;
}
.wk-textarea {
  width: 100%;
  resize: vertical;
  line-height: 1.6;
}
.wk-layout {
  display: grid;
  grid-template-columns: minmax(260px, 1fr) minmax(320px, 1.4fr);
  gap: 14px;
  align-items: start;
}
@media (max-width: 900px) {
  .wk-layout {
    grid-template-columns: 1fr;
  }
}
.wk-list-col,
.wk-detail-col {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}
.wk-list-meta {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  color: var(--muted, #6b7280);
  font-size: 12.5px;
}
.wk-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.wk-row {
  width: 100%;
  text-align: left;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border: 1px solid var(--line, #e5e7eb);
  border-radius: var(--r-md, 10px);
  background: var(--surface, #fff);
  color: var(--ink, #1f2329);
  font: inherit;
  cursor: pointer;
}
.wk-row:hover,
.wk-row:focus-visible {
  border-color: var(--accent-line, rgba(61, 82, 150, 0.36));
}
.wk-row.on {
  border-color: var(--accent, #3d5296);
  background: var(--accent-soft, rgba(61, 82, 150, 0.1));
}
.wk-row-top {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.wk-row-key {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--muted, #6b7280);
  font-size: 11.5px;
}
.wk-row-text {
  font-size: 13px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.wk-row-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
  color: var(--muted, #6b7280);
  font-size: 11.5px;
}
.wk-badge {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--surface-3, #f4f6fa);
  color: var(--accent-hi, #31437c);
  font-size: 11.5px;
  white-space: nowrap;
}
.wk-lock-tag {
  background: rgba(217, 119, 6, 0.12);
  color: var(--warn-ink, #8a5202);
}
.wk-pager {
  display: flex;
  gap: 8px;
}
.wk-detail-col {
  padding: 12px;
  border: 1px solid var(--line, #e5e7eb);
  border-radius: var(--r-md, 10px);
  background: var(--surface, #fff);
}
.wk-detail-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.wk-detail-title {
  margin: 0;
  font-size: 15px;
}
.wk-meta-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 8px 12px;
  margin: 0;
}
.wk-meta-grid dt {
  color: var(--muted, #6b7280);
  font-size: 11.5px;
}
.wk-meta-grid dd {
  margin: 2px 0 0;
  font-size: 12.5px;
  overflow-wrap: anywhere;
}
.wk-mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11.5px;
}
.wk-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.wk-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--line-soft, #f0f2f6);
}
.wk-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.wk-h {
  margin: 0;
  font-size: 13.5px;
}
.wk-text {
  margin: 0;
  padding: 8px 10px;
  border-radius: var(--r-sm, 6px);
  background: var(--surface-2, #fbfcfe);
  font-size: 13px;
  line-height: 1.65;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.wk-text-sub {
  margin: 0;
  color: var(--muted, #6b7280);
  font-size: 12px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.wk-edit-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--line-soft, #f0f2f6);
}
.wk-check {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  color: var(--ink, #1f2329);
}
.wk-revisions {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.wk-rev {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border: 1px solid var(--line-soft, #f0f2f6);
  border-radius: var(--r-sm, 6px);
}
.wk-rev-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
}
.wk-rev-note,
.wk-rev-text,
.wk-muted {
  margin: 0;
  color: var(--muted, #6b7280);
  font-size: 12px;
}
.wk-rev-text {
  color: var(--ink, #1f2329);
  overflow-wrap: anywhere;
}
</style>
