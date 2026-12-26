<template>
  <!-- Agent 对话：模型会自己调工具（查库 / 读段落），每一步都能看见 -->
  <div class="agent-pane">
    <!-- 顶部：模型 + 强度 + 设置 -->

    <!-- ⭐ 对话 / 轨迹：轨迹单独一页，消息流才干净（长对话尤其明显） -->
    <div v-if="turns.length" class="agent-views">
      <button
        type="button"
        :class="{ on: viewMode === 'chat' }"
        @click="viewMode = 'chat'"
      >
        对话
      </button>
      <button
        type="button"
        :class="{ on: viewMode === 'trace' }"
        @click="viewMode = 'trace'"
      >
        轨迹 · {{ totalSteps }}
      </button>
      <span class="agent-views-spacer" />
      <!-- 开新对话：只清当前场景（读懂/写作各一条，互不影响） -->
      <button
        type="button"
        class="agent-new-thread"
        :disabled="busy"
        :title="busy ? '等这轮答完再开新对话' : '清空当前对话'"
        @click="startNewThread"
      >
        ＋ 新对话
      </button>
    </div>

    <!-- 轨迹页：把这一串对话里所有工具调用按顺序列出来 -->
    <div v-if="viewMode === 'trace'" class="agent-trace-view">
      <div v-for="(item, idx) in allSteps" :key="idx" class="agent-trace-item">
        <div class="agent-trace-q">Q{{ item.turnIndex }} · {{ item.question }}</div>
        <ul class="agent-trace-list">
          <li v-for="(step, j) in item.steps" :key="j" :class="{ bad: step.ok === false }">
            <b>{{ step.kind === 'tool_call' ? '调' : step.ok === false ? '失败' : '返回' }}</b>
            <code>{{ step.name }}</code>
            <span class="agent-trace-detail">{{ detailOf(step) }}</span>
            <div
              v-if="step.kind === 'tool_result' && resultCard(step)"
              class="agent-result-card"
            >
              <span
                v-for="(chip, c) in resultCard(step).chips"
                :key="'chip-' + c"
                class="agent-result-chip"
              >{{ chip }}</span>
              <span
                v-for="(line, l) in resultCard(step).lines"
                :key="'line-' + l"
                class="agent-result-line"
              >{{ line }}</span>
            </div>
            <!-- 矩阵结果：直接摆成表（解析不出 / 空表就一行都不多渲染） -->
            <div v-if="matrixOf(step)" class="agent-matrix">
              <MatrixTable :data="matrixOf(step)" />
            </div>
          </li>
        </ul>
      </div>
      <p v-if="!allSteps.length" class="agent-empty">这轮还没调过工具。</p>
    </div>

    <!-- 对话流 -->
    <div v-if="viewMode === 'chat'" class="agent-flow">
      <div v-if="!turns.length" class="agent-empty">
        <p>试试这样问</p>
        <div class="agent-quick">
          <button
            v-for="q in quickPrompts"
            :key="q"
            type="button"
            :disabled="busy"
            @click="askQuick(q)"
          >
            {{ q }}
          </button>
        </div>
      </div>

      <div v-for="(turn, i) in turns" :key="i" class="agent-turn" :class="turn.role">
        <div v-if="turn.role === 'user'" class="agent-bubble user">
          <span v-if="turn.attachments && turn.attachments.length" class="agent-user-files">
            <span
              v-for="(file, k) in turn.attachments"
              :key="'uf' + k"
              class="agent-user-file"
            >
              <img
                v-if="file.kind === 'image' && file.preview"
                :src="file.preview"
                :alt="file.name"
                class="agent-user-file-img"
              />
              <span>{{ file.name }}</span>
            </span>
          </span>
          <span v-if="turn.text">{{ turn.text }}</span>
        </div>
        <template v-else>
          <div v-if="turn.error" class="agent-error">
            <span>{{ turn.error }}</span>
            <button type="button" :disabled="busy" @click="retry(turn)">重试</button>
          </div>
          <!-- 阶段1：出错时明确标「服务不可用」，与「无依据拒答」区分（D5） -->
          <Stage1AnswerStatus
            v-if="turn.error"
            :turn="turn"
            :text-source="textSource"
          />
          <template v-else>
            <!-- 生成中：过程（思考 + 工具调用）**实时可见** -->
            <div
              v-if="!answerSettled(turn, i) && (toolSteps(turn).length || turn.thinking || !turn.text)"
              class="agent-process"
            >
              <div v-if="turn.thinking" class="agent-thinking">{{ thinkingTail(turn) }}</div>
              <TransitionGroup
                v-if="visibleSteps(turn, i).length"
                tag="ul"
                name="step"
                class="agent-trace-list"
              >
                <li
                  v-for="(step, j) in visibleSteps(turn, i)"
                  :key="step.kind + '-' + step.name + '-' + j"
                  :class="{ bad: step.ok === false, running: isRunningStep(turn, j) }"
                >
                  <b>{{ step.kind === 'tool_call' ? '调' : step.ok === false ? '失败' : '返回' }}</b>
                  <code>{{ step.name }}</code>
                  <span v-if="isRunningStep(turn, j)" class="agent-step-dot" aria-label="等待返回" />
                  <span class="agent-step-ms">{{ stepCost(turn, j) }}</span>
                  <span class="agent-trace-detail">{{ detailOf(step) }}</span>
                  <div
                    v-if="step.kind === 'tool_result' && resultCard(step)"
                    class="agent-result-card"
                  >
                    <span
                      v-for="(chip, c) in resultCard(step).chips"
                      :key="'chip-' + c"
                      class="agent-result-chip"
                    >{{ chip }}</span>
                    <span
                      v-for="(line, l) in resultCard(step).lines"
                      :key="'line-' + l"
                      class="agent-result-line"
                    >{{ line }}</span>
                  </div>
                  <!-- 矩阵结果：直接摆成表（解析不出 / 空表就一行都不多渲染） -->
                  <div v-if="matrixOf(step)" class="agent-matrix">
                    <MatrixTable :data="matrixOf(step)" />
                  </div>
                </li>
              </TransitionGroup>
              <div class="agent-live">{{ liveLine(turn) }}</div>
            </div>

            <!-- ⭐ 合规：模型生成的内容要标注（标注跟着内容走，不为省事丢掉） -->
            <div class="ai-badge-row"><AiBadge kind="answer" /></div>
            <!-- 回答：`**加粗**` 转 <strong>，不用 v-html（模板里渲染文本更安全） -->
            <div ref="answerEls" class="agent-bubble answer">
              <template v-for="(seg, k) in segments(shownText(turn, i))" :key="k">
                <strong v-if="seg.bold">{{ seg.text }}</strong>
                <template v-else>{{ seg.text }}</template>
              </template>
              <span v-if="!answerSettled(turn, i)" class="agent-caret" aria-hidden="true" />
            </div>
            <!-- 收尾后：过程收起成一行（默认不看，需要才展开） -->
            <button
              v-if="answerSettled(turn, i) && (toolSteps(turn).length || turn.thinking)"
              class="agent-trace-head"
              type="button"
              @click="toggleTrace(i)"
            >
              {{ traceHeadText(turn) }} · {{ traceOpen[i] ? '收起 ▴' : '展开 ▾' }}
            </button>
            <div v-if="answerSettled(turn, i) && traceOpen[i]" class="agent-process">
              <div v-if="turn.thinking" class="agent-thinking">{{ turn.thinking }}</div>
              <ul class="agent-trace-list">
                <li v-for="(step, j) in toolSteps(turn)" :key="j" :class="{ bad: step.ok === false }">
                  <b>{{ step.kind === 'tool_call' ? '调' : step.ok === false ? '失败' : '返回' }}</b>
                  <code>{{ step.name }}</code>
                  <span class="agent-trace-detail">{{ detailOf(step) }}</span>
                  <div
                    v-if="step.kind === 'tool_result' && resultCard(step)"
                    class="agent-result-card"
                  >
                    <span
                      v-for="(chip, c) in resultCard(step).chips"
                      :key="'chip-' + c"
                      class="agent-result-chip"
                    >{{ chip }}</span>
                    <span
                      v-for="(line, l) in resultCard(step).lines"
                      :key="'line-' + l"
                      class="agent-result-line"
                    >{{ line }}</span>
                  </div>
                  <!-- 矩阵结果：直接摆成表（解析不出 / 空表就一行都不多渲染） -->
                  <div v-if="matrixOf(step)" class="agent-matrix">
                    <MatrixTable :data="matrixOf(step)" />
                  </div>
                </li>
              </ul>
            </div>

            <!-- 写作侧：可采用的替换建议（点了才写进稿子） -->
            <div v-if="turn.revisions && turn.revisions.length" class="agent-revisions">
              <!-- 批量：整组采纳 / 忽略。`全部采用（N）` 里的 N 是**还没处置**的条数 -->
              <div class="agent-revs-head">
                <span class="agent-revs-count">{{ turn.revisions.length }} 条建议</span>
                <span class="spacer" />
                <!-- ⭐ 复制全部：只拼**未忽略**的改后文本（已忽略的不算数） -->
                <button
                  type="button"
                  class="agent-revs-copy"
                  :disabled="!copyableCount(i, turn)"
                  @click="copyAll(i, turn)"
                >
                  复制全部改后文本
                </button>
                <button
                  type="button"
                  class="agent-revs-all"
                  :disabled="!pendingCount(i, turn)"
                  @click="applyAll(i, turn)"
                >
                  全部采用（{{ pendingCount(i, turn) }}）
                </button>
                <button
                  type="button"
                  class="agent-revs-ignore"
                  :disabled="!pendingCount(i, turn)"
                  @click="ignoreAll(i, turn)"
                >
                  忽略全部
                </button>
              </div>
              <p
                v-if="copyHints[i + ':all']"
                class="agent-revs-hint"
                :class="{ bad: copyHints[i + ':all'].bad }"
                role="status"
                aria-live="polite"
              >
                {{ copyHints[i + ':all'].text }}
              </p>
              <!--
                ⭐ 段落级建议（`original` 可能是一整段）：正文最多 3 行，超出折起来。
                折叠是**按字数估 + 模板里真的截断**（不靠浏览器量高度——happy-dom 不排版，
                量不出来），再用 CSS 的 3 行钳兜一层。**不用 v-html**：这里全是文本插值。
              -->
              <div
                v-for="(rev, k) in turn.revisions"
                :key="k"
                class="agent-rev"
                :class="[revisionClass(i, k), { 'is-long': isLongRevision(rev) }]"
              >
                <div
                  class="agent-rev-orig"
                  :class="{ 'is-clamped': isClamped(i, k, rev.original) }"
                >{{ bodyText(i, k, rev.original) }}</div>
                <div
                  class="agent-rev-new"
                  :class="{ 'is-clamped': isClamped(i, k, rev.revised) }"
                >{{ bodyText(i, k, rev.revised) }}</div>
                <button
                  v-if="isCollapsible(rev)"
                  type="button"
                  class="agent-rev-expand"
                  :aria-expanded="isExpanded(i, k) ? 'true' : 'false'"
                  @click="toggleExpand(i, k)"
                >
                  {{ isExpanded(i, k) ? '收起' : '展开全文' }}
                </button>
                <div class="agent-rev-foot">
                  <span class="agent-rev-reason">{{ rev.reason }}</span>
                  <span
                    v-if="revisionStatus(i, k)"
                    class="agent-rev-state"
                    :class="revisionClass(i, k)"
                  >
                    {{ revisionStatusText(i, k) }}
                  </span>
                  <button
                    type="button"
                    class="agent-rev-copy"
                    @click="copyOne(i, k, rev)"
                  >
                    复制改后文本
                  </button>
                  <button
                    type="button"
                    class="agent-rev-apply"
                    :disabled="isSettled(i, k)"
                    @click="applyOne(i, k, rev)"
                  >
                    采用
                  </button>
                  <button
                    type="button"
                    class="agent-rev-ignore"
                    :disabled="isSettled(i, k)"
                    @click="ignoreOne(i, k)"
                  >
                    忽略
                  </button>
                </div>
                <p
                  v-if="copyHints[i + ':' + k]"
                  class="agent-rev-hint"
                  :class="{ bad: copyHints[i + ':' + k].bad }"
                  role="status"
                  aria-live="polite"
                >
                  {{ copyHints[i + ':' + k].text }}
                </p>
              </div>
            </div>
            <button
              v-if="hasDetails(turn)"
              type="button"
              class="agent-detail-toggle"
              :aria-expanded="expandedStats.has(turn.id) ? 'true' : 'false'"
              @click="toggleStats(turn.id)"
            >{{ expandedStats.has(turn.id) ? '收起技术详情' : '技术详情' }}</button>
            <div v-if="turn.notes && turn.notes.length" class="agent-notes">
              <!-- 指标：带数字/百分比的先亮出来；「出处可定位率」属于技术指标，收进技术详情 -->
              <span
                v-for="(note, k) in visibleNotes(turn).metrics"
                :key="'m' + k"
                class="agent-note-metric"
              >{{ note }}</span>
              <span
                v-for="(note, k) in visibleNotes(turn).warns"
                :key="'w' + k"
                class="agent-note-warn"
              >{{ note }}</span>
            </div>

            <!-- 阶段1：主回答区只展示紧凑状态 + 去重页码；明细折叠在组件内 -->
            <Stage1AnswerStatus
              v-if="answerSettled(turn, i)"
              compact
              :turn="turn"
              :text-source="textSource"
            />

            <!-- 元信息 / 检索统计 / 诊断信息统一收进「技术详情」，默认不打扰 -->
            <template v-if="expandedStats.has(turn.id)">
              <div v-if="turn.done" class="agent-meta">
                <span v-if="turn.model || modelLabel">{{ turn.model || modelLabel }}</span>
                <span v-if="turn.elapsedMs">{{ (turn.elapsedMs / 1000).toFixed(1) }}s</span>
                <span v-if="toolSteps(turn).length">{{ toolSteps(turn).length }} 步</span>
              </div>
              <div v-if="(turn.sources || []).length || (turn.dropped || []).length" class="agent-src">
                <span v-if="(turn.sources || []).length">出处 {{ turn.sources.length }} 处</span>
                <span v-if="(turn.dropped || []).length" class="agent-src-drop">
                  剔掉 {{ turn.dropped.length }} 个编造出处
                </span>
              </div>
              <div v-if="turn.usage && turn.usage.tool_calls" class="agent-usage">
                本轮调用 {{ turn.usage.tool_calls }} 次工具 · 模型请求 {{ turn.usage.requests }} 次
              </div>
              <div v-if="rateNotes(turn).length" class="agent-notes">
                <span
                  v-for="(note, k) in rateNotes(turn)"
                  :key="'r' + k"
                  class="agent-note-metric"
                >{{ note }}</span>
              </div>
              <AskDiagnostics :turn="turn" />
            </template>
          </template>
          <!-- 错误轮次仍保留诊断入口；正常轮次收进技术详情 -->
          <AskDiagnostics v-if="turn.error" :turn="turn" />
        </template>
      </div>

      <div v-if="error" class="agent-bubble err">{{ error }}</div>
    </div>

    <!-- ⭐ 输入框那一行：模型选择在这里（和 DS Harness 一样，不占消息区顶部） -->
    <div v-if="viewMode === 'chat'" class="agent-composer">
      <div v-if="attachments.length" class="agent-attach-row">
        <span v-for="file in attachments" :key="file.id" class="agent-attach-chip">
          <img
            v-if="file.kind === 'image' && file.preview"
            :src="file.preview"
            :alt="file.name"
            class="agent-attach-thumb"
          />
          <span class="agent-attach-name">{{ file.name }}</span>
          <button
            type="button"
            class="agent-attach-x"
            :title="`移除 ${file.name}`"
            :aria-label="`移除 ${file.name}`"
            @click="removeAttachment(file.id)"
          >
            ×
          </button>
        </span>
      </div>
      <p v-if="attachError" class="agent-attach-err">{{ attachError }}</p>
      <!-- 设置面板 -->
      <textarea
        ref="inputEl"
        v-model="input"
        rows="1"
        placeholder="输入问题…"
        :disabled="busy"
        @input="autoGrow"
        @keydown.enter.exact.prevent="submit"
      />
      <div class="agent-composer-foot">
        <button
          type="button"
          class="agent-attach-btn"
          :disabled="busy || attachments.length >= MAX_ATTACHMENTS"
          title="添加图片或文件"
          aria-label="添加图片或文件"
          @click="pickAttachments"
        >
          ＋
        </button>
        <input
          ref="fileEl"
          class="agent-file-input"
          type="file"
          multiple
          accept="image/png,image/jpeg,image/webp,image/gif,.txt,.md,.csv,.json,.pdf,application/pdf,text/plain,text/markdown"
          @change="onFilesPicked"
        />
        <!-- 页面级作用域入口（例如阅读页的「当前文献 / 全部文献」），默认不渲染 -->
        <slot name="composer-scope" />
        <div class="agent-model-wrap">
          <button
            class="agent-model-btn"
            :class="{ warn: !modelReady }"
            type="button"
            :title="modelReady ? '选模型' : '还没配模型，先去设置里配'"
            @click="toggleModels()"
          >
            {{ modelReady ? modelLabel : '未配置模型' }}
            <span v-if="modelIsSceneOwn" class="agent-model-scene" title="仅本板块使用">本板块</span>
            <span class="agent-model-hint">▾</span>
          </button>
        <!-- 只选模型：按厂商分组，底部给「配置自定义模型」入口（自定义配置在设置弹窗里） -->
          <div v-if="modelOpen" class="agent-models" role="listbox" aria-label="选择模型">
            <div class="agent-models-head">选择模型</div>
            <div v-for="group in modelGroups" :key="group.provider" class="agent-models-group">
              <div class="agent-models-group-name">{{ group.providerName }}</div>
              <button
                v-for="item in group.items"
                :key="item.provider + ':' + item.model"
                type="button"
                class="agent-models-item"
                :class="{ on: item.active }"
                role="option"
                :aria-selected="item.active ? 'true' : 'false'"
                @click="chooseModel(item)"
              >
                <span class="agent-models-main">
                  <span class="agent-models-name">{{ item.model }}</span>
                  <span v-if="item.hint" class="agent-models-hint">{{ item.hint }}</span>
                </span>
                <span v-if="item.active" class="agent-models-check">✓</span>
              </button>
            </div>
            <div class="agent-models-foot">
              <button class="agent-models-more" type="button" @click="openSettingsFromPicker()">
                配置自定义模型
              </button>
            </div>
        </div>
        </div>
        <button
          class="agent-send"
          :class="{ ready: canSend }"
          type="button"
          :disabled="!canSend"
          :title="busy ? '正在回答…' : '发送'"
          @click="submit"
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M12 19V5M6 11l6-6 6 6" fill="none" stroke="currentColor"
                  stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </button>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * Agent 面板（读懂侧）。**一个组件、任何页面都能挂**：
 *   <AgentChat :scope="{ task_id }" />
 * 页面只给上下文，不碰内部状态（状态在 `stores/useAgent`）。
 */
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
const expandedStats = ref(new Set())

import AiBadge from './AiBadge.vue'
import AskDiagnostics from './AskDiagnostics.vue'
import MatrixTable from './MatrixTable.vue'
import Stage1AnswerStatus from './Stage1AnswerStatus.vue'

import { parseMatrix, summarizeToolResult } from '../agentResult'
import { stripBlockRefs } from '../answerText'
import { loadPdfjs } from '../pdfLoader'

import {
  agentBusy,
  agentConfig,
  agentError,
  agentMessages,
  agentSaveNote,
  agentSceneId,
  loadConfig,
  loadScenes,
  openSettings,
  saveAgentConfig,
  retryTurn,
  sendAgentStream,
  newThread,
  setScene,
  toolStepsOf,
} from '../stores/useAgent'

const props = defineProps({
  scope: { type: Object, default: () => ({}) },
  // 场景：读懂 = read_ask（默认），写作 = write_compose
  scene: { type: String, default: 'read_ask' },
  // 当前文献取字方式（`text_source`）：ocr 时出处按未核验展示（D5）
  textSource: { type: String, default: '' },
  // 由页面按当前论文导读生成的推荐问题；为空时用通用论文问题兜底（不再出现无关学科示例）
  suggestions: { type: Array, default: () => [] },
})
const emit = defineEmits(['quick', 'apply-revision', 'apply-ops', 'draft-changed'])

const PAPER_FALLBACK_PROMPTS = [
  '这篇论文的核心问题是什么？',
  '作者用了什么方法？',
  '主要结论和局限是什么？',
]
const LIBRARY_PROMPTS = [
  '这些文献的共同结论是什么？',
  '帮我对比这些文献的方法',
  '哪些文献讨论了同一主题？',
]
const WRITE_PROMPTS = [
  '帮我检查这段论证是否充分',
  '把这段改得更学术一些',
  '根据素材补一段文献综述',
]

const quickPrompts = computed(() => {
  if (props.scene !== 'read_ask') return WRITE_PROMPTS
  if (!props.scope || !props.scope.task_id) return LIBRARY_PROMPTS
  const list = Array.isArray(props.suggestions) ? props.suggestions.filter(Boolean) : []
  return list.length ? list.slice(0, 3) : PAPER_FALLBACK_PROMPTS
})

const turns = computed(() => agentMessages.value)
const busy = agentBusy
const error = agentError
const config = agentConfig
const saveNote = agentSaveNote
const sceneId = agentSceneId
const saving = ref(false)
const traceOpen = reactive({})

const input = ref('')

// 输入框自动长高：一行起步，最多 6 行再滚（避免出现原生滚动条与上下箭头）
const inputEl = ref(null)
const MAX_INPUT_H = 150

function autoGrow() {
  const el = inputEl.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = `${Math.min(el.scrollHeight, MAX_INPUT_H)}px`
}

const MAX_ATTACHMENTS = 4
const MAX_IMAGE_BYTES = 5 * 1024 * 1024
const MAX_TEXT_CHARS = 12000
const attachments = ref([])
const attachError = ref('')
const fileEl = ref(null)
let attachSeq = 0

const canSend = computed(() => !busy.value && (Boolean(input.value.trim()) || attachments.value.length > 0))

function pickAttachments() {
  attachError.value = ''
  if (attachments.value.length >= MAX_ATTACHMENTS) {
    attachError.value = `最多添加 ${MAX_ATTACHMENTS} 个附件`
    return
  }
  if (fileEl.value && typeof fileEl.value.click === 'function') fileEl.value.click()
}

function removeAttachment(id) {
  attachments.value = attachments.value.filter((item) => item.id !== id)
  attachError.value = ''
}

function readFile(file, mode) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result || ''))
    reader.onerror = () => reject(new Error(`${file.name || '文件'} 读取失败`))
    if (mode === 'dataURL') reader.readAsDataURL(file)
    else reader.readAsText(file, 'utf-8')
  })
}

async function extractPdfText(file) {
  const pdfjs = await loadPdfjs()
  const data = new Uint8Array(await file.arrayBuffer())
  const doc = await pdfjs.getDocument({ data }).promise
  try {
    const parts = []
    const maxPages = Math.min(doc.numPages || 0, 10)
    for (let n = 1; n <= maxPages; n += 1) {
      const page = await doc.getPage(n)
      const content = await page.getTextContent()
      parts.push((content.items || []).map((it) => it.str || '').join(' '))
      if (parts.join('\n').length >= MAX_TEXT_CHARS) break
    }
    return parts.join('\n').slice(0, MAX_TEXT_CHARS)
  } finally {
    try { doc.destroy() } catch { /* ignore */ }
  }
}

function bytesToBase64(text) {
  const bytes = new TextEncoder().encode(text)
  let binary = ''
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
  }
  return btoa(binary)
}

async function fileToAttachment(file) {
  const name = file.name || '附件'
  const type = String(file.type || '').toLowerCase()
  const lower = name.toLowerCase()
  const imageTypes = ['image/png', 'image/jpeg', 'image/webp', 'image/gif']
  if (imageTypes.includes(type)) {
    if (file.size > MAX_IMAGE_BYTES) throw new Error(`${name} 超过 5MB`)
    const dataUrl = await readFile(file, 'dataURL')
    return {
      id: ++attachSeq,
      name,
      kind: 'image',
      mime: type,
      data: dataUrl.split(',')[1] || '',
      preview: dataUrl,
      size: file.size,
    }
  }
  const isPdf = type === 'application/pdf' || lower.endsWith('.pdf')
  const isText = type.startsWith('text/') || /\.(txt|md|markdown|csv|json)$/i.test(lower)
  if (isPdf || isText) {
    if (isText && file.size > 2 * 1024 * 1024) throw new Error(`${name} 超过 2MB`)
    const text = isPdf
      ? await extractPdfText(file)
      : (await readFile(file, 'text')).slice(0, MAX_TEXT_CHARS)
    if (!text.trim()) throw new Error(`${name} 没有可读取的文字`)
    return {
      id: ++attachSeq,
      name,
      kind: 'text',
      mime: 'text/plain',
      data: bytesToBase64(text),
      text,
      size: file.size,
    }
  }
  throw new Error(`不支持 ${name}（支持图片、txt、md、csv、json、PDF）`)
}

async function onFilesPicked(event) {
  const files = [...((event.target && event.target.files) || [])]
  if (event.target) event.target.value = ''
  attachError.value = ''
  for (const file of files) {
    if (attachments.value.length >= MAX_ATTACHMENTS) {
      attachError.value = `最多添加 ${MAX_ATTACHMENTS} 个附件`
      break
    }
    try {
      const item = await fileToAttachment(file)
      attachments.value.push(item)
    } catch (err) {
      attachError.value = String((err && err.message) || '附件读取失败')
    }
  }
}

function submit() {
  const text = input.value.trim()
  const files = attachments.value.map((item) => ({
    name: item.name,
    kind: item.kind,
    mime: item.mime,
    data: item.data,
    preview: item.preview || '',
  }))
  if ((!text && !files.length) || busy.value) return
  sendAgentStream(text, props.scope, files)
  input.value = ''
  attachments.value = []
  attachError.value = ''
  nextTick(autoGrow)
}
const viewMode = ref('chat')

/** W2 / F-20：空态快捷问题点了要真的发出去（之前只 $emit('quick')，父组件没监听 = 点了没反应）。 */
function askQuick(q) {
  if (busy.value) return
  sendAgentStream(q, props.scope)
}

/** 详情折叠里真有内容才给入口：出处 / 剔除数 / 工具调用统计至少有一项。 */
function hasDetails(turn) {
  if (!turn) return false
  const sources = Array.isArray(turn.sources) ? turn.sources.length : 0
  const dropped = Array.isArray(turn.dropped) ? turn.dropped.length : 0
  const calls = turn.usage && turn.usage.tool_calls ? Number(turn.usage.tool_calls) : 0
  return Boolean(sources || dropped || calls || turn.done)
}

/** 过程收起行：有工具步骤说「过程 N 步」；只有思考没有工具时说「思考过程」，不显示「0 步」。 */
function traceHeadText(turn) {
  const n = toolSteps(turn).length
  return n ? `过程 ${n} 步` : '思考过程'
}

/** 轨迹页：把每一轮的工具调用摊平，按**用户消息**顺序编号 Q1/Q2…（不再按 messages 下标，避免出现 Q2/Q4）。 */
const allSteps = computed(() => {
  let userNo = 0
  const out = []
  turns.value.forEach((turn, index) => {
    if (!turn) return
    if (turn.role === 'user') {
      userNo += 1
      return
    }
    const steps = toolSteps(turn)
    if (!steps.length) return
    const prev = index > 0 ? turns.value[index - 1] : null
    out.push({
      turnIndex: userNo || 1,
      question: prev && prev.role === 'user' ? prev.text : '',
      steps,
    })
  })
  return out
})

const totalSteps = computed(() =>
  allSteps.value.reduce((sum, item) => sum + item.steps.length, 0),
)

const providers = computed(() => (config.value && config.value.providers) || [])
const currentProvider = computed(() => {
  const hit = providers.value.find((p) => p.base_url === (config.value || {}).base_url)
  return hit ? hit.id : 'deepseek'
})

const MODEL_HINTS = {
  'deepseek-chat': '通用对话，响应快',
  'deepseek-reasoner': '深度推理，适合复杂分析',
  'gpt-4o': '多模态旗舰',
  'gpt-4o-mini': '轻量多模态',
  'o4-mini': '推理模型',
  'qwen-turbo': '极速轻量',
  'qwen-plus': '通用均衡',
  'qwen-max': '旗舰效果',
  'moonshot-v1-8k': '8K 上下文',
  'moonshot-v1-32k': '32K 上下文',
  'moonshot-v1-128k': '128K 上下文',
  'glm-4-flash': '免费快速',
  'glm-4-plus': '旗舰能力',
}

/**
 * 模型列表：按厂商分组，只读后端给的预设；当前生效模型（含板块覆盖）打勾。
 * 自定义模型统一走底部「配置自定义模型」入口，不在下拉里堆表单。
 */
const modelChoices = computed(() => {
  const cfg = config.value || {}
  const tierModels = cfg.tier_models || {}
  const effective = sceneModelOf.value || cfg.model || ''
  const out = []
  const seen = new Set()
  for (const provider of providers.value) {
    const models = []
    for (const model of Object.values(tierModels[provider.id] || {})) {
      if (!model) continue
      const key = `${provider.id}:${model}`
      if (seen.has(key)) continue
      seen.add(key)
      models.push({
        provider: provider.id,
        providerName: provider.name,
        model,
        baseUrl: provider.base_url,
        hint: MODEL_HINTS[model] || '',
        active: effective === model,
      })
    }
    if (models.length) out.push({ provider: provider.id, providerName: provider.name, items: models })
  }
  // 当前模型若不在预设里（如服务端默认 / 自定义手填），也要能看见并打勾
  if (effective && !out.some((g) => g.items.some((item) => item.model === effective))) {
    out.unshift({
      provider: currentProvider.value,
      providerName: '当前使用',
      items: [{
        provider: currentProvider.value,
        providerName: '当前使用',
        model: effective,
        baseUrl: cfg.base_url || '',
        hint: MODEL_HINTS[effective] || '自定义模型',
        active: true,
      }],
    })
  }
  return out
})

const modelGroups = modelChoices

const modelOpen = ref(false)

function toggleModels() {
  modelOpen.value = !modelOpen.value
}

async function chooseModel(item) {
  modelOpen.value = false
  await saveAgentConfig({
    baseUrl: item.baseUrl || (config.value || {}).base_url || '',
    model: item.model,
    tier: (config.value || {}).tier || 'standard',
    apiKey: '',
  })
}

function openSettingsFromPicker() {
  modelOpen.value = false
  openSettings(true)
}

const modelReady = computed(() => Boolean(config.value && (config.value.key_set || config.value.server_default)))
/**
 * 这个板块**实际会用**的模型：板块指定 > 全局。
 *
 * 不显示出来的话，用户在设置里把写作切到 reasoner，输入框旁边还写着 chat，
 * 看着像"改了没生效"（后端 `/chat/stream` 里确实是按板块取的）。
 */
const sceneModelOf = computed(() => {
  const cfg = config.value || {}
  const perScene = cfg.scene_models || {}
  return String(perScene[(agentSceneId.value || '')] || '')
})
const modelLabel = computed(() => {
  if (!config.value) return '未配置模型'
  if (!modelReady.value) return '未配置模型'
  const model = sceneModelOf.value || config.value.model || '默认模型'
  return model
})
/** 是否来自"板块指定"（界面上标一下，免得以为是全局改了） */
const modelIsSceneOwn = computed(() => Boolean(sceneModelOf.value))
const tierLabel = computed(() => {
  const tier = (config.value && config.value.tier) || 'standard'
  return { fast: '快', standard: '标准', strong: '强' }[tier] || tier
})



function thinkingTail(turn) {
  const text = String(turn.thinking || '').trim()
  return text.length > 240 ? `…${text.slice(-240)}` : text
}

function retry(turn) {
  // 用页面给的 scope 重问（撤掉失败那条由 store 负责）
  retryTurn(turn, props.scope)
}

function toggleTrace(i) {
  traceOpen[i] = !traceOpen[i]
}

/**
 * 逐字显示的"已显示长度"（按轮次记）。
 *
 * 为什么自己管而不是直接用 `turn.text`：SSE 到达是一批一批的（网络 + 服务端 flush），
 * 直接把原始文本渲染出来就是"憋一大坨"。这里让界面按帧追，看起来像在写字。
 */
/**
 * 是否做"打字机"动画。测试环境（`MODE === 'test'`）直接全量显示：
 * 没有真实绘制时 rAF 追不上，断言会读到中间态——动画不该决定测试看到什么。
 */
const ANIMATE = import.meta.env.MODE !== 'test'
const revealed = reactive({})
let revealRaf = 0

function shownText(turn, index) {
  const raw = turn.text || ''
  const shown = revealed[index]
  const visible = shown == null || shown >= raw.length ? raw : raw.slice(0, shown)
  // 回答正文里不露内部块编号（p2_b27）与「见 …」列举；出处只走 source_block_ids
  return stripBlockRefs(visible)
}

/**
 * 这一轮"写完了没有"（**显示态**，不是数据状态 `turn.done`）。
 *
 * `turn.done` 一到就显示全文会有"最后一坨"（实测最后 300 字一帧跳出来），
 * 所以让它继续按节奏写完；写完才算 settled：这时才收起过程、藏光标。
 * ⚠️ 名字不能叫 `isSettled`——那是"改写建议是否已处置"的老函数。
 */
function answerSettled(turn, index) {
  if (!turn || turn.role !== 'assistant') return true
  if (!turn.done) return false
  const raw = turn.text || ''
  const shown = revealed[index]
  return shown == null || shown >= raw.length
}

/**
 * 步骤错峰显示：到达的步骤先排队，每 140ms 放一条。
 *
 * 后端经常"调用 + 结果"成对到达（同一帧两条），不错峰就是"啪"地冒出两行。
 */
const stepShown = reactive({})
let stepTimer = 0
function pumpSteps() {
  stepTimer = 0
  let pending = false
  turns.value.forEach((turn, index) => {
    if (!turn || turn.role !== 'assistant') return
    const total = toolSteps(turn).length
    const shown = typeof stepShown[index] === 'number' ? stepShown[index] : 0
    if (shown >= total) return
    stepShown[index] = shown + 1
    pending = true
  })
  if (pending) stepTimer = setTimeout(pumpSteps, 140)
}

/** 模板里用的"现在该显示几条步骤"。 */
function visibleSteps(turn, index) {
  const steps = toolSteps(turn)
  // 写完 / 测试环境：一次给全（动画只为"看起来在推进"，不该延后信息）
  if (!ANIMATE || turn.done) return steps
  const shown = stepShown[index]
  return steps.slice(0, typeof shown === 'number' ? shown : 0)
}

watch(
  () => turns.value.map((turn) => (turn && turn.role === 'assistant' ? toolSteps(turn).length : 0)).join(','),
  () => {
      if (!ANIMATE) return
    if (!stepTimer) stepTimer = setTimeout(pumpSteps, 0)
  },
)

function tickReveal() {
  revealRaf = 0
  let pending = false
  turns.value.forEach((turn, index) => {
    if (!turn || turn.role !== 'assistant') return
    const target = (turn.text || '').length
    const shown = revealed[index] || 0
    if (shown >= target) return
    // 稳速：每帧 2 字（≈120 字/秒）；落后太多（>1200 字）才加速，
    // 避免"一坨里字太多、追不上"和"追太快、还是像一次性"两个极端
    const behind = target - shown
    const step = behind > 1200 ? Math.ceil(behind / 8) : 2
    revealed[index] = Math.min(target, shown + step)
    pending = true
  })
  if (pending) revealRaf = requestAnimationFrame(tickReveal)
}

/** 起一次追击循环（已经在跑就不重复起）。 */
function ensureReveal() {
  if (revealRaf) return
  if (!ANIMATE || typeof requestAnimationFrame !== 'function') {
    // 测试环境没有 rAF：直接显示全文，别让断言读到半截
    turns.value.forEach((turn, index) => {
      if (turn && turn.role === 'assistant') revealed[index] = (turn.text || '').length
    })
    return
  }
  revealRaf = requestAnimationFrame(tickReveal)
}

watch(
  () => turns.value.map((turn) => (turn && turn.role === 'assistant' ? (turn.text || '').length : 0)),
  () => ensureReveal(),
)

/** 这一步是不是"还在等返回"（最后一个调用后面没有结果）。 */
/** 静默期那一行"正在做什么"（带已等待时长）。 */
const busyTick = computed(() => ticker.value)
function liveLine(turn) {
  void busyTick.value // 依赖 ticker，让它每秒重算
  const steps = toolSteps(turn)
  const last = steps[steps.length - 1]
  if (last && last.kind === 'tool_call') {
    const only = String(last.name || '').replace(/^tool[-_]?/, '')
    const cost = stepCost(turn, steps.length - 1)
    return `正在 ${only} · ${cost || '0ms'}`
  }
  if (!steps.length) return '正在思考…'
  return '正在整理答案…'
}

function isRunningStep(turn, index) {
  if (!turn || turn.done) return false
  const steps = toolSteps(turn)
  const step = steps[index]
  if (!step || step.kind !== 'tool_call') return false
  // 后面还有任何 step（尤其结果）就不算在跑
  return index === steps.length - 1
}

/** 这一步花了多久：调用到对应结果的间隔（没有结果就显示已等待时长）。 */
function stepCost(turn, index) {
  const steps = toolSteps(turn)
  const step = steps[index]
  if (!step) return ''
  const start = step.ts || 0
  if (!start) return ''
  // 找它后面的第一个 result
  let end = 0
  for (let k = index + 1; k < steps.length; k += 1) {
    if (steps[k].kind === 'tool_result') {
      end = steps[k].ts || 0
      break
    }
  }
  const stop = end || (turn.done ? start : Date.now())
  const ms = Math.max(0, stop - start)
  if (ms < 1000) return `${ms}ms`
  return `${(ms / 1000).toFixed(1)}s`
}

/** 生成中每秒刷新一次，让"已等待时长"是活的（不会一直显示 0ms）。 */
const ticker = ref(0)
let tickerTimer = 0
watch(
  () => busy.value,
  (nowBusy) => {
    if (tickerTimer) {
      clearInterval(tickerTimer)
      tickerTimer = 0
    }
    if (!nowBusy) return
    tickerTimer = setInterval(() => {
      ticker.value += 1
    }, 500)
  },
  { immediate: true },
)

/** 正文长高时跟到底部；用户手动上滚就不抢。 */
function followScroll() {
  const host = document.querySelector('.agent-messages')
  if (!host) return
  const nearBottom = host.scrollHeight - host.scrollTop - host.clientHeight < 120
  if (nearBottom) host.scrollTop = host.scrollHeight
}

watch(
  () => turns.value.map((turn) => (turn ? (turn.text || '').length : 0)).join(','),
  () => followScroll(),
)

onUnmounted(() => {
  if (revealRaf) cancelAnimationFrame(revealRaf)
  if (tickerTimer) clearInterval(tickerTimer)
  window.removeEventListener('keydown', onAgentKeydown)
  document.removeEventListener('click', onAgentDocClick)
})

/** W0/W2 菜单纪律（F-18）：模型下拉 Esc 关闭、点外面关闭。 */
function onAgentKeydown(event) {
  if (event.key === 'Escape' && modelOpen.value) modelOpen.value = false
}
function onAgentDocClick(event) {
  if (!modelOpen.value) return
  const target = event && event.target
  if (target && typeof target.closest === 'function' && target.closest('.agent-model-wrap')) return
  modelOpen.value = false
}

/**
 * 把 `final.notes` 分成两类：
 * - **指标**（带百分比 / 分数 / 数量）：`出处可定位率 75%（3/4）`、`术语一致率 100%（3/3）`；
 * - **提醒**（其余）：`有 2 个出处编号格式不对，已剔除`、`正文里提到了块号但没登记`。
 *
 * 判据用正则而不是关键词表：以后子 agent 新写的 note 只要带数字就会自动进"指标"这一排。
 */
const METRIC_RE = /\d+\s*%|\d+\s*\/\s*\d+|率|共\s*\d+\s*(?:处|条|个)/

function classifiedNotes(turn) {
  const metrics = []
  const warns = []
  for (const note of turn.notes || []) {
    const text = String(note || '').trim()
    if (!text) continue
    if (METRIC_RE.test(text)) metrics.push(text)
    else warns.push(text)
  }
  return { metrics, warns }
}

function visibleNotes(turn) {
  const { metrics, warns } = classifiedNotes(turn)
  return { metrics: metrics.filter((n) => !n.includes('出处可定位率')), warns }
}

function rateNotes(turn) {
  return classifiedNotes(turn).metrics.filter((n) => n.includes('出处可定位率'))
}

function toolSteps(turn) {
  return toolStepsOf(turn)
}

// ============================================================ 改写建议：采用 / 忽略（单条与批量）

/**
 * 每条建议的处置：`applied`（已采用）/ `ignored`（已忽略）/ `missing`（正文里找不到原句）。
 *
 * 键用「第几轮 : 第几条」——**同一条建议不能重复采用**，批量也不会把已经处置过的再带上。
 * 对话清空时一并清掉（否则新一轮的第 0 条会继承上一轮的状态）。
 */
const revStates = reactive({})

function revisionStatus(turnIndex, revIndex) {
  return revStates[`${turnIndex}:${revIndex}`] || ''
}

function setRevisionStatus(turnIndex, revIndex, status) {
  revStates[`${turnIndex}:${revIndex}`] = status
}

/** 已处置（采用 / 忽略）的不能再点；`missing` 不算处置过——正文改一下还能再试。 */
function isSettled(turnIndex, revIndex) {
  const status = revisionStatus(turnIndex, revIndex)
  return status === 'applied' || status === 'ignored'
}

/** 卡片左侧的状态色（绿 = 已采用、灰 = 已忽略、琥珀 = 正文里没找到）。 */
function revisionClass(turnIndex, revIndex) {
  const status = revisionStatus(turnIndex, revIndex)
  return status ? `is-${status}` : ''
}

function revisionStatusText(turnIndex, revIndex) {
  const status = revisionStatus(turnIndex, revIndex)
  if (status === 'applied') return '已采用'
  if (status === 'ignored') return '已忽略'
  if (status === 'missing') return '没采用 · 原文没找到'
  return ''
}

/** 还没处置的条数（「全部采用（N）」的 N，也是「忽略全部」的作用范围）。 */
function pendingCount(turnIndex, turn) {
  const revisions = (turn && turn.revisions) || []
  let count = 0
  revisions.forEach((_, revIndex) => {
    if (!isSettled(turnIndex, revIndex)) count += 1
  })
  return count
}

/**
 * 采用一条：只把 `apply-revision` 抛给页面——**正文的替换由页面做**，组件不碰稿子。
 *
 * `report` 是页面回报结果的通道：页面的 `applyRevision` 是同步函数，所以 `emit` 返回时
 * 结果已经拿到了。页面说"正文里找不到原句"时不能标成「已采用」（那是假话），标 `missing`。
 */
function applyOne(turnIndex, revIndex, rev) {
  if (isSettled(turnIndex, revIndex)) return
  let outcome = null
  emit('apply-revision', rev, {
    report: (ok) => {
      outcome = ok
    },
  })
  setRevisionStatus(turnIndex, revIndex, outcome === false ? 'missing' : 'applied')
}

function ignoreOne(turnIndex, revIndex) {
  if (isSettled(turnIndex, revIndex)) return
  setRevisionStatus(turnIndex, revIndex, 'ignored')
}

/**
 * 全部采用：**依次**把每条待处理建议交回页面（同一个 `apply-revision`，与单条点「采用」一致）。
 * `batch = { total, index, last }` 让页面知道这是同一批、哪一条是最后一条（页面的
 * 「采用 N 条，跳过 M 条」汇总与批量撤销都挂在这上面）。
 */
function applyAll(turnIndex, turn) {
  const rows = []
  ;((turn && turn.revisions) || []).forEach((rev, revIndex) => {
    if (rev && !isSettled(turnIndex, revIndex)) rows.push({ revIndex, rev })
  })
  const total = rows.length
  if (!total) return
  rows.forEach((row, index) => {
    let outcome = null
    emit('apply-revision', row.rev, {
      batch: { total, index, last: index === total - 1 },
      report: (ok) => {
        outcome = ok
      },
    })
    setRevisionStatus(turnIndex, row.revIndex, outcome === false ? 'missing' : 'applied')
  })
}

/** 忽略全部：只标成已忽略，**不发 `apply-revision`**——之后批量采用也不会再带上它们。 */
function ignoreAll(turnIndex, turn) {
  ;((turn && turn.revisions) || []).forEach((_, revIndex) => {
    if (!isSettled(turnIndex, revIndex)) setRevisionStatus(turnIndex, revIndex, 'ignored')
  })
}

// ============================================================ 改写建议：长文折叠 / 复制

/**
 * 折叠阈值：窄侧栏一行约 25–30 个汉字，3 行 ≈ 80 字。
 *
 * ⚠️ 不在模板里量 `scrollHeight`：happy-dom（测试环境）不做排版，量出来恒为 0，
 * 那个判断在测试里永远是"没超出"——测不出来的东西不敢当唯一依据。
 * 所以这里**按字数估 + 真的把显示文本截断**，CSS 再按 3 行钳一次兜底。
 */
const FOLD_AT = 80
/** 超过这个字数算「长建议」：正文小一号、行高收紧（120 字基本就是一整段了）。 */
const LONG_AT = 120
/** 剪贴板被拒 / 非安全上下文 / 没有这个 API 时的兜底文案（不许静默失败）。 */
const COPY_FAILED = '复制失败，请手动选中'

const expanded = reactive({})
const copyHints = reactive({})

function lengthOf(value) {
  return String(value == null ? '' : value).trim().length
}

/** 这一段要不要折：超过 3 行的字数，或硬换了 3 行以上（段落级建议常带换行）。 */
function needsFold(value) {
  const text = String(value == null ? '' : value)
  return lengthOf(text) > FOLD_AT || text.split('\n').length > 3
}

function isCollapsible(rev) {
  if (!rev) return false
  return needsFold(rev.original) || needsFold(rev.revised)
}

function isLongRevision(rev) {
  if (!rev) return false
  return Math.max(lengthOf(rev.original), lengthOf(rev.revised)) > LONG_AT
}

function isExpanded(turnIndex, revIndex) {
  return Boolean(expanded[`${turnIndex}:${revIndex}`])
}

function toggleExpand(turnIndex, revIndex) {
  const key = `${turnIndex}:${revIndex}`
  expanded[key] = !expanded[key]
}

/** 折叠时只显示前 3 行 / 前 80 字（截过才加省略号，没截就不加）。 */
function foldText(value) {
  const text = String(value == null ? '' : value)
  const lines = text.split('\n').slice(0, 3)
  let out = lines.join('\n')
  if (out.length > FOLD_AT) out = out.slice(0, FOLD_AT).trimEnd()
  return out === text ? text : `${out.trimEnd()}…`
}

function bodyText(turnIndex, revIndex, value) {
  return isExpanded(turnIndex, revIndex) ? String(value == null ? '' : value) : foldText(value)
}

/** 折叠态才挂 3 行钳（CSS），展开后整段铺开。 */
function isClamped(turnIndex, revIndex, value) {
  return needsFold(value) && !isExpanded(turnIndex, revIndex)
}

/**
 * 未忽略的条目（「复制全部」的作用范围）。
 * `applied` / `missing` 都算——只有被用户**明确忽略**的才不复制。
 */
function copyableRevisions(turnIndex, turn) {
  return ((turn && turn.revisions) || []).filter(
    (rev, revIndex) =>
      rev &&
      revisionStatus(turnIndex, revIndex) !== 'ignored' &&
      Boolean(String(rev.revised || '').trim()),
  )
}

function copyableCount(turnIndex, turn) {
  return copyableRevisions(turnIndex, turn).length
}

function setCopyHint(key, text, bad = false) {
  copyHints[key] = { text, bad }
}

function copyHintKey(turnIndex, revIndex) {
  return `${turnIndex}:${revIndex}`
}

async function writeClipboard(text) {
  if (
    typeof navigator === 'undefined' ||
    !navigator.clipboard ||
    typeof navigator.clipboard.writeText !== 'function'
  ) {
    throw new Error('clipboard-unavailable')
  }
  await navigator.clipboard.writeText(text)
}

/** 复制一条改后文本；成功/失败都写在卡片下方（失败给手动复制的兜底）。 */
async function copyOne(turnIndex, revIndex, rev) {
  const key = copyHintKey(turnIndex, revIndex)
  const text = String((rev && rev.revised) || '')
  if (!text.trim()) {
    setCopyHint(key, COPY_FAILED, true)
    return
  }
  try {
    await writeClipboard(text)
    setCopyHint(key, '已复制改后文本')
  } catch {
    setCopyHint(key, COPY_FAILED, true)
  }
}

/** 复制全部：**未忽略**的 revised 按换行拼起来（忽略掉的不算）。 */
async function copyAll(turnIndex, turn) {
  const key = `${turnIndex}:all`
  const rows = copyableRevisions(turnIndex, turn)
  if (!rows.length) {
    setCopyHint(key, '没有可复制的建议（都忽略了）')
    return
  }
  try {
    await writeClipboard(rows.map((rev) => String(rev.revised || '')).join('\n'))
    setCopyHint(key, `已复制 ${rows.length} 条改后文本`)
  } catch {
    setCopyHint(key, COPY_FAILED, true)
  }
}

// 清空对话（重新开一轮）时把处置 / 展开 / 复制提示一起清掉，免得新一轮继承旧状态
watch(
  () => turns.value.length,
  (len) => {
    if (len) return
    for (const key of Object.keys(revStates)) delete revStates[key]
    for (const key of Object.keys(expanded)) delete expanded[key]
    for (const key of Object.keys(copyHints)) delete copyHints[key]
  },
)

function toolCallCount(turn) {
  return toolStepsOf(turn).filter((step) => step.kind === 'tool_call').length
}

function detailOf(step) {
  const raw = step.kind === 'tool_call' ? step.args : step.excerpt
  const text = typeof raw === 'string' ? raw : JSON.stringify(raw || {})
  return text.length > 80 ? `${text.slice(0, 80)}…` : text
}

/**
 * 结构化工具结果的小卡片：只给**看得懂**的结果出卡片。
 *
 * 不认识的工具 / 抽不到内容时返回 null——那一行保持原样，
 * **不放空卡片**（空的卡片比原始字符串更让人困惑）。
 */
function resultCard(step) {
  if (!step || step.kind !== 'tool_result') return null
  const card = summarizeToolResult(step.name || '', step.excerpt || '')
  return card.lines.length || card.chips.length ? card : null
}

/** 工具名像不像矩阵（与 `summarizeToolResult` 里那条同口径）。 */
const MATRIX_TOOL = /matrix/i

/**
 * 矩阵结果缓存：模板里 `v-if` 与 `:data` 会各调一次，不缓存就每帧解析两遍
 * （流式输出时每帧都在重渲染，几百字的扫描也不该做两次）。
 * 键是 step 对象本身；excerpt 在创建时写定，之后不会变。
 */
const matrixCache = new WeakMap()

/**
 * 这一步要不要渲染成表格：`tool_result` + 工具名像 matrix + **解析成功且真有一行**。
 *
 * 解析失败（截断）与 `rows: []` 都返回 `null`——那一行保持原样：
 * 半张表会让人以为"只匹配到这几篇"，空表会被读成"这些文献都没有导读"，
 * 两种误读都比不显示更糟。
 */
function matrixOf(step) {
  if (!step || step.kind !== 'tool_result' || !MATRIX_TOOL.test(String(step.name || ''))) {
    return null
  }
  const cacheable = typeof step === 'object' && step !== null
  if (cacheable && matrixCache.has(step)) return matrixCache.get(step)
  const data = parseMatrix(step.excerpt)
  const hit = data && data.rows.length ? data : null
  if (cacheable) matrixCache.set(step, hit)
  return hit
}

/** `**加粗**` → 片段数组（不引第三方 markdown，也不 v-html）。 */
function segments(text) {
  const out = []
  const body = String(text || '')
  body.split('**').forEach((chunk, idx) => {
    if (!chunk) return
    out.push({ text: chunk, bold: idx % 2 === 1 })
  })
  return out
}

/** 开新对话：清空当前场景的线程（别的场景不动），并回到对话页。 */
function startNewThread() {
  if (busy.value) return
  newThread()
  viewMode.value = 'chat'
}

/**
 * 直接写进正文的操作：**final 一到就交给页面落进稿子**（用户已授权代写）。
 *
 * 为什么不放在 SSE 解析里逐个处理：ops 只在 `final` 里整批出现，
 * 这里盯着"最后一轮 + 已完成"最稳（也避免多次触发重复写入）。
 */
function watchOps() {
  const last = turns.value[turns.value.length - 1]
  if (!last || last.role !== 'assistant' || !last.done) return

  // ① AI 改过版式（服务端改库）→ 让页面重拉草稿
  if (last.draftChanged && !last.draftChangeSent) {
    last.draftChangeSent = true
    emit('draft-changed')
  }

  // ② 直接写进正文的文本操作
  const ops = last.ops || []
  if (!ops.length || last.opsApplied) return
  // 打个标记，保证同一条回答只写一次
  last.opsApplied = true
  emit('apply-ops', ops)
}

onMounted(async () => {
  window.addEventListener('keydown', onAgentKeydown)
  document.addEventListener('click', onAgentDocClick)
  await Promise.all([loadScenes(), loadConfig()])
  watch(turns, watchOps, { deep: true, immediate: true })
  // ⚠️ 必须**在 loadScenes 之后**切场景：反过来会被默认场景顶掉，
  // 写作页就会拿 read_ask 的 scene 去问（连 output 类型都是错的）。
  if (props.scene && props.scene !== sceneId.value) setScene(props.scene)
})


function toggleStats(id) {
  const next = new Set(expandedStats.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expandedStats.value = next
}
</script>

<!--
  只补"批量操作行 + 三种处置状态 + 长文折叠 + 复制提示"这几条，
  **建议卡本体的样式仍走 style.css 里那套**（`.dw .agent-rev*`）。
  这里不引阴影、不加大色块：状态只用左侧一道细色条 + 小字标签。
-->
<style scoped>
.agent-model-scene {
  margin-left: 4px;
  padding: 0 5px;
  border-radius: 6px;
  background: #eef4ff;
  color: #1d4ed8;
  font-size: 10px;
  vertical-align: 1px;
}

.agent-note-metric {
  display: inline-block;
  margin: 2px 6px 2px 0;
  padding: 1px 8px;
  border-radius: 999px;
  background: #eef4ff;
  color: #1d4ed8;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.agent-note-warn {
  display: block;
  font-size: 12px;
  color: var(--muted);
  line-height: 1.6;
}

/* 结构化工具结果（run_check 等）：蓝色 chip + 灰色小字，最多 3 行 chip。 */
.agent-result-card {
  display: grid;
  gap: 3px;
  margin: 5px 0 2px;
  padding: 6px 8px;
  border: 1px solid #e6ecfa;
  border-radius: 8px;
  background: #f7f9ff;
}
.agent-result-chip {
  display: block;
  width: fit-content;
  max-width: 100%;
  padding: 1px 8px;
  border-radius: 999px;
  background: #eef4ff;
  color: #1d4ed8;
  font-size: 12px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.agent-result-line {
  display: block;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.6;
}

/*
 * 矩阵结果：表格可能又宽又长，塞进对话流会把整页撑开。
 * 卡片固定最多 320px 高、超出在卡片里滚（横向滚动由 MatrixTable 自己的 `.mx-scroll` 管，
 * 这里只管纵向；两边都设 `overflow` 时外层纵向滚、内层横向滚，不会互相抢）。
 */
.agent-matrix {
  margin: 6px 0 2px;
  max-height: 320px;
  overflow: auto;
  overscroll-behavior: contain;
}

.agent-live {
  margin-top: 6px;
  font-size: 12px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}
.agent-live::before {
  content: '';
  display: inline-block;
  width: 6px;
  height: 6px;
  margin-right: 6px;
  border-radius: 50%;
  background: var(--accent);
  animation: agent-pulse 1s ease-in-out infinite;
  vertical-align: middle;
}

/* ---- 流式观感（2026-10-19） ---- */
.agent-step-ms {
  font-size: 11px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  margin-left: 4px;
}
.step-enter-active {
  transition: opacity 160ms ease, transform 160ms ease;
}
.step-enter-from {
  opacity: 0;
  transform: translateY(-3px);
}
.agent-step-dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  margin-left: 6px;
  border-radius: 50%;
  background: var(--accent);
  animation: agent-pulse 1s ease-in-out infinite;
  vertical-align: middle;
}
.agent-trace-list li.running {
  background: #f4f7ff;
}
@keyframes agent-pulse {
  0%, 100% { opacity: 0.25; transform: scale(0.9); }
  50% { opacity: 1; transform: scale(1.15); }
}
/* 流式光标：只有生成中才出现 */
.agent-caret {
  display: inline-block;
  width: 2px;
  height: 1em;
  margin-left: 2px;
  background: var(--ink, #1f2430);
  vertical-align: text-bottom;
  animation: agent-blink 1s steps(2, start) infinite;
}
@keyframes agent-blink {
  0%, 50% { opacity: 1; }
  50.01%, 100% { opacity: 0; }
}
@media (prefers-reduced-motion: reduce) {
  .step-enter-active { transition: none; }
  .agent-step-dot,
  .agent-caret { animation: none; }
}

/* 发送键贴右：原先靠 .agent-kbd-hint 的 margin-left:auto 顶开，提示删掉后自己顶 */
.agent-send {
  margin-left: auto;
}

.agent-views-spacer {
  flex: 1 1 auto;
}
.agent-new-thread {
  border: 0;
  background: transparent;
  color: var(--muted);
  font: inherit;
  font-size: var(--fs-micro);
  padding: 2px 6px;
  border-radius: 6px;
  cursor: pointer;
}
.agent-new-thread:hover:not(:disabled) {
  background: #f1f3f7;
  color: var(--ink);
}
.agent-new-thread:disabled {
  color: #c2c8d2;
  cursor: default;
}

.agent-revs-head {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 0 2px;
  /* 窄栏里「复制全部 + 全部采用 + 忽略全部」放不下一行：允许换行，别把按钮压扁 */
  flex-wrap: wrap;
}

.agent-revs-count {
  font-size: var(--fs-micro);
  color: var(--muted);
}

.agent-revs-head button {
  border: 1px solid var(--accent-line, #c7d2fe);
  background: #fff;
  color: var(--accent);
  border-radius: 999px;
  padding: 3px 10px;
  font: inherit;
  font-size: var(--fs-micro);
  cursor: pointer;
}

.agent-revs-head button:hover:not(:disabled) {
  background: var(--accent-soft, #eef2ff);
}

.agent-revs-head button.agent-revs-ignore {
  border-color: var(--line);
  color: var(--muted);
}

.agent-revs-head button:disabled {
  opacity: 0.45;
  cursor: default;
}

/* 已采用 / 已忽略 / 没找到：左侧一道细色条，卡片底色只做极轻的变化
   （色条从 1px 变 3px 会让文字右移 2px，所以左内边距补回 2px） */
.agent-rev.is-applied {
  border-left: 3px solid #86efac;
  padding-left: 8px;
  background: #f7fdf9;
}

.agent-rev.is-ignored {
  border-left: 3px solid #e2e8f0;
  padding-left: 8px;
  background: #fafafa;
  opacity: 0.72;
}

.agent-rev.is-missing {
  border-left: 3px solid #fcd34d;
  padding-left: 8px;
  background: #fffdf5;
}

/* 窄栏里「理由 + 状态 + 两个按钮」会挤：允许换行，别把按钮压扁 */
.agent-rev-foot {
  flex-wrap: wrap;
}

.agent-rev-state {
  flex: 0 0 auto;
  font-size: var(--fs-micro);
  color: var(--muted);
  border: 1px solid var(--line);
  border-radius: 999px;
  padding: 1px 8px;
  white-space: nowrap;
}

.agent-rev-state.is-applied {
  color: #15803d;
  border-color: #bbf7d0;
  background: #f0fdf4;
}

.agent-rev-state.is-missing {
  color: #b45309;
  border-color: #fde68a;
  background: #fffbeb;
}

.agent-rev-foot button.agent-rev-ignore {
  border-color: var(--line);
  color: var(--muted);
}

.agent-rev-foot button.agent-rev-ignore:hover:not(:disabled) {
  background: #f8fafc;
}

/* 处置过的按钮是死的：不给 hover 反馈，免得看着还能点 */
.agent-rev-foot button:disabled {
  opacity: 0.5;
  cursor: default;
}

.agent-rev-foot button:disabled:hover {
  background: #fff;
}

/* ---------- 段落级建议：长文折叠 ---------- */

/* 折叠态：CSS 兜一层 3 行（真截断在脚本里，这里防不同宽度下多出一行） */
.agent-rev-orig.is-clamped,
.agent-rev-new.is-clamped {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
  overflow: hidden;
}

/* 「展开全文 / 收起」：做成文字链，不跟底下的采用/忽略抢视觉 */
.agent-rev-expand {
  justify-self: start;
  border: 0;
  background: none;
  padding: 0;
  font: inherit;
  font-size: var(--fs-micro);
  color: var(--accent);
  cursor: pointer;
}

.agent-rev-expand:hover {
  text-decoration: underline;
}

/* 长建议（>120 字）视觉降噪：正文小一号、行高略紧（整段阅读时不再像一堵墙） */
.agent-rev.is-long .agent-rev-orig,
.agent-rev.is-long .agent-rev-new {
  font-size: var(--fs-micro);
  line-height: 1.55;
}

/* `reason` 始终小字灰（全局那份是 `.dw .agent-rev-reason`，这里加一层组件作用域钉死） */
.agent-rev .agent-rev-reason {
  font-size: var(--fs-micro);
  color: var(--muted);
}

/* ---------- 复制：成功 / 失败都当面说（失败给手动选中的兜底） ---------- */

.agent-revs-hint,
.agent-rev-hint {
  margin: 0;
  font-size: var(--fs-micro);
  line-height: 1.5;
  color: var(--muted);
}

.agent-revs-hint.bad,
.agent-rev-hint.bad {
  color: #b45309;
}

/* 复制按钮与「忽略」同色：它不改变建议的处置状态 */
.agent-rev-foot button.agent-rev-copy {
  border-color: var(--line);
  color: var(--muted);
}

.agent-rev-foot button.agent-rev-copy:hover:not(:disabled) {
  background: #f8fafc;
}

.agent-revs-head button.agent-revs-copy {
  border-color: var(--line);
  color: var(--muted);
}

.agent-revs-head button.agent-revs-copy:hover:not(:disabled) {
  background: #f8fafc;
}
</style>

<style scoped>
/* ============================================================================
   电脑端精读页问答区：只在桌面右栏 .assist 内生效；手机端 .sheet 保持原样。
   ============================================================================ */
.dw .assist .agent-pane {
  padding: 14px 12px 10px;
  color: #34343D;
}

/* 对话 / 轨迹切换 */
.dw .assist .agent-views {
  gap: 2px;
  margin-bottom: 10px;
  border-bottom: 1px solid #E7E5E1;
}
.dw .assist .agent-views button {
  margin-right: 10px;
  padding: 7px 4px;
  font-size: 13px;
  color: #777782;
  border-bottom: 2px solid transparent;
}
.dw .assist .agent-views button.on {
  color: #34343D;
  border-bottom-color: #8B83C9;
  font-weight: 600;
}
.dw .assist .agent-new-thread {
  padding: 4px 8px;
  border-radius: 8px;
  font-size: 12.5px;
  color: #777782;
}
.dw .assist .agent-new-thread:hover:not(:disabled) {
  background: #E9E6F4;
  color: #34343D;
}
.dw .assist .agent-new-thread:disabled {
  color: #B5B5BF;
}

/* 空态：一张白卡 + 三颗轻胶囊 */
.dw .assist .agent-flow {
  gap: 18px;
}
.dw .assist .agent-flow > .agent-empty {
  padding: 16px 14px;
  border: 1px solid #E7E5E1;
  border-radius: 14px;
  background: #FFFFFF;
  color: #777782;
  font-size: 14px;
  line-height: 1.7;
}
.dw .assist .agent-empty p {
  margin: 0 0 10px;
  color: #55555F;
  font-weight: 500;
}
.dw .assist .agent-quick {
  gap: 8px;
  margin-top: 0;
}
.dw .assist .agent-quick button {
  padding: 7px 12px;
  border: 1px solid #E7E5E1;
  border-radius: 999px;
  background: #FBFAF8;
  color: #34343D;
  font-size: 13px;
  line-height: 1.5;
  transition: border-color 120ms ease, background 120ms ease, color 120ms ease;
}
.dw .assist .agent-quick button:hover {
  border-color: #8B83C9;
  background: #EEEBFA;
  color: #655CA8;
}

/* 消息：用户问题浅紫气泡；回答白卡 15px / 1.8 */
.dw .assist .agent-turn {
  gap: 8px;
}
.dw .assist .agent-bubble.user {
  align-self: flex-end;
  max-width: 90%;
  padding: 8px 12px;
  border: 0;
  border-radius: 12px 12px 4px 12px;
  background: #EEEBFA;
  color: #34343D;
  font-size: 14px;
  font-weight: 500;
  line-height: 1.65;
}
.dw .assist .agent-bubble.answer {
  padding: 14px 16px;
  border: 1px solid #E7E5E1;
  border-radius: 14px;
  background: #FFFFFF;
  color: #34343D;
  font-size: 15px;
  line-height: 1.8;
  box-shadow: 0 1px 2px rgba(52, 52, 61, 0.03);
}
.dw .assist .agent-bubble.answer strong {
  color: #2B2B34;
  font-weight: 600;
}
.dw .assist .agent-bubble.err {
  padding: 10px 12px;
  border: 1px solid #F0D5D5;
  border-radius: 12px;
  background: #FDF7F7;
  color: #9B2C2C;
  font-size: 13px;
}
.dw .assist .agent-error {
  gap: 10px;
  padding: 11px 12px;
  border: 1px solid #F0D5D5;
  border-radius: 12px;
  background: #FDF7F7;
  color: #9B2C2C;
  font-size: 13px;
  line-height: 1.7;
}
.dw .assist .agent-error button {
  border-color: #E8C4C4;
  border-radius: 999px;
  font-size: 12px;
  color: #9B2C2C;
}
.dw .assist .agent-error button:hover {
  background: #F9EAEA;
}

/* 过程 / 轨迹：默认收起，展开后仍比答案弱一档 */
.dw .assist .agent-trace-head {
  align-self: flex-start;
  padding: 2px 0;
  font-size: 12.5px;
  color: #655CA8;
}
.dw .assist .agent-trace-head:hover {
  color: #766DB8;
  text-decoration: underline;
}
.dw .assist .agent-process {
  gap: 6px;
  padding: 6px 0 6px 12px;
  border-left: 2px solid #D9D5EA;
  font-size: 12.5px;
  color: #777782;
}
.dw .assist .agent-thinking {
  color: #8E8E99;
  line-height: 1.7;
}
.dw .assist .agent-live {
  margin-top: 2px;
  font-size: 12px;
  color: #777782;
}
.dw .assist .agent-trace-list {
  gap: 6px;
  margin-top: 4px;
  font-size: 12.5px;
  line-height: 1.65;
  color: #777782;
}
.dw .assist .agent-trace-list code {
  font-size: 12px;
  color: #34343D;
}
.dw .assist .agent-step-ms {
  font-size: 11.5px;
  color: #9A9AA5;
}
.dw .assist .agent-trace-view {
  gap: 12px;
}
.dw .assist .agent-trace-item {
  padding: 12px 14px;
  border: 1px solid #E7E5E1;
  border-radius: 14px;
  background: #FFFFFF;
}
.dw .assist .agent-trace-q {
  margin-bottom: 6px;
  font-size: 12.5px;
  line-height: 1.6;
  color: #777782;
}

/* 元信息 / 提示 / 结构化结果 */
.dw .assist .agent-meta {
  gap: 10px;
  font-size: 12px;
  color: #777782;
  opacity: 1;
}
.dw .assist .agent-detail-toggle {
  align-self: flex-start;
  padding: 1px 0;
  border: 0;
  background: none;
  font: inherit;
  font-size: 12.5px;
  color: #777782;
  cursor: pointer;
}
.dw .assist .agent-detail-toggle:hover {
  color: #655CA8;
}
.dw .assist .agent-src {
  gap: 10px;
  font-size: 12px;
  color: #777782;
}
.dw .assist .agent-usage {
  font-size: 12px;
  color: #777782;
}
.dw .assist .agent-notes {
  gap: 6px;
  font-size: 12px;
}
.dw .assist .agent-note-metric {
  margin: 0;
  padding: 2px 9px;
  border-radius: 999px;
  background: #EEEBFA;
  color: #655CA8;
  font-size: 12px;
  line-height: 1.6;
}
.dw .assist .agent-note-warn {
  font-size: 12px;
  line-height: 1.65;
  color: #777782;
}
.dw .assist .agent-result-card {
  gap: 4px;
  margin: 6px 0 2px;
  padding: 8px 10px;
  border: 1px solid #E7E5E1;
  border-radius: 10px;
  background: #FBFAF8;
}
.dw .assist .agent-result-chip {
  padding: 1px 8px;
  border-radius: 999px;
  background: #EEEBFA;
  color: #655CA8;
  font-size: 12px;
  line-height: 1.6;
}
.dw .assist .agent-result-line {
  font-size: 12px;
  line-height: 1.65;
  color: #777782;
}

/* 输入区：一体化 composer（外框即输入卡，textarea 无内框，模型选择在底部工具行） */
.dw .assist .agent-composer {
  gap: 6px;
  padding: 13px 14px 10px;
  border: 1px solid #E4E1DB;
  border-radius: 16px;
  background: #FFFFFF;
  box-shadow: 0 1px 2px rgba(52, 52, 61, 0.04);
}
.dw .assist .agent-composer:focus-within {
  border-color: #B9B1E6;
  box-shadow: 0 0 0 3px rgba(139, 131, 201, 0.14);
}
.dw .assist .agent-composer textarea {
  width: 100%;
  min-height: 58px;
  padding: 3px 3px 0;
  border: 0;
  border-radius: 0;
  background: transparent;
  box-shadow: none;
  font-size: 14px;
  line-height: 1.7;
  color: #34343D;
  resize: none;
}
.dw .assist .agent-composer textarea:focus {
  outline: none;
  border: 0;
  box-shadow: none;
}
.dw .assist .agent-composer textarea::placeholder {
  color: #9A9AA5;
}
.dw .assist .agent-composer-foot {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  padding-top: 2px;
}
.dw .assist .agent-model-wrap {
  min-width: 0;
}
.dw .assist .agent-model-btn {
  padding: 4px 7px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: #6F6F79;
  font-size: 12.5px;
  line-height: 1.5;
}
.dw .assist .agent-model-btn:hover {
  background: #F3F1ED;
  color: #34343D;
}
.dw .assist .agent-model-btn.warn {
  border: 0;
  background: transparent;
  color: #8A5202;
}
.dw .assist .agent-model-scene {
  margin-left: 4px;
  padding: 0 5px;
  border-radius: 6px;
  background: #EEEBFA;
  color: #655CA8;
  font-size: 11px;
}
.dw .assist .agent-send {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  background: #F0EFEC;
  color: #A5A5B0;
  transition: background 140ms ease, color 140ms ease;
}
.dw .assist .agent-send.ready {
  background: #766CB8;
  color: #FFFFFF;
}
.dw .assist .agent-send.ready:hover {
  background: #695FAE;
  transform: none;
}

/* 附件：输入区内的缩略图/文件条与「＋」入口 */
.dw .assist .agent-attach-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.dw .assist .agent-attach-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  padding: 3px 5px 3px 4px;
  border: 1px solid #E7E5E1;
  border-radius: 8px;
  background: #FAF9F7;
  color: #55555F;
  font-size: 12px;
  line-height: 1.4;
}
.dw .assist .agent-attach-thumb {
  width: 24px;
  height: 24px;
  border-radius: 5px;
  object-fit: cover;
  flex: none;
}
.dw .assist .agent-attach-name {
  max-width: 150px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.dw .assist .agent-attach-x {
  flex: none;
  width: 18px;
  height: 18px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: transparent;
  color: #8A8A93;
  font: inherit;
  font-size: 14px;
  line-height: 1;
  cursor: pointer;
}
.dw .assist .agent-attach-x:hover {
  background: #EEEBFA;
  color: #5E569E;
}
.dw .assist .agent-attach-err {
  margin: 0;
  color: #B5473F;
  font-size: 12px;
  line-height: 1.5;
}
.dw .assist .agent-attach-btn {
  flex: none;
  width: 28px;
  height: 28px;
  padding: 0;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: #777782;
  font: inherit;
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
}
.dw .assist .agent-attach-btn:hover:not(:disabled) {
  background: #F3F1ED;
  color: #34343D;
}
.dw .assist .agent-attach-btn:disabled {
  opacity: 0.45;
  cursor: default;
}
.dw .assist .agent-file-input {
  display: none;
}
.dw .assist .agent-user-files {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 6px;
}
.dw .assist .agent-user-file {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  padding: 3px 8px 3px 4px;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.7);
  color: #4F478C;
  font-size: 12px;
  line-height: 1.4;
}
.dw .assist .agent-user-file-img {
  width: 28px;
  height: 28px;
  border-radius: 5px;
  object-fit: cover;
  flex: none;
}

/* 模型下拉：按厂商分组，选中打勾，底部固定「配置自定义模型」 */
.dw .assist .agent-models {
  left: 10px;
  bottom: calc(100% + 10px);
  width: 296px;
  max-height: 360px;
  overflow-y: auto;
  padding: 8px;
  gap: 2px;
  border: 1px solid #E7E5E1;
  border-radius: 14px;
  background: #FFFFFF;
  box-shadow: 0 10px 28px rgba(52, 52, 61, 0.12);
}
.dw .assist .agent-models-head {
  padding: 4px 8px 6px;
  color: #8A8A93;
  font-size: 12px;
  font-weight: 500;
}
.dw .assist .agent-models-group + .agent-models-group {
  margin-top: 4px;
  padding-top: 4px;
  border-top: 1px solid #F1EFEA;
}
.dw .assist .agent-models-group-name {
  padding: 5px 8px 3px;
  color: #9A97A4;
  font-size: 11.5px;
  line-height: 1.4;
}
.dw .assist .agent-models-item {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 8px 10px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  text-align: left;
  font: inherit;
  color: #34343D;
  cursor: pointer;
}
.dw .assist .agent-models-item:hover {
  background: #F7F6F3;
}
.dw .assist .agent-models-item.on {
  background: #F4F2FC;
  color: #4F478C;
}
.dw .assist .agent-models-main {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}
.dw .assist .agent-models-name {
  overflow: hidden;
  color: inherit;
  font-size: 13.5px;
  font-weight: 500;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.dw .assist .agent-models-hint {
  color: #8A8A93;
  font-size: 12px;
  line-height: 1.4;
}
.dw .assist .agent-models-check {
  flex: none;
  color: #655CA8;
  font-size: 13px;
}
.dw .assist .agent-models-foot {
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px solid #E7E5E1;
}
.dw .assist .agent-models-more {
  width: 100%;
  padding: 9px 10px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: #5E569E;
  font: inherit;
  font-size: 13px;
  font-weight: 500;
  text-align: left;
  cursor: pointer;
}
.dw .assist .agent-models-more:hover {
  background: #F4F2FC;
  color: #4F478C;
}
</style>
