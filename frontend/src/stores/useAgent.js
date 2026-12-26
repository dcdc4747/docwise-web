/**
 * Agent 对话状态（模型可自己调工具的那种问答）。
 *
 * ⚠️ **状态定义在模块顶层（单例）**，不在函数里：
 * 这和 `useAsk` 是同一个理由——`ReadView` 每次切屏都会重新挂载，
 * 定义在函数里的话一换页整条对话就没了。
 *
 * 与旧问答（`useAsk`）的关系：**两条独立线程**。旧的是"一次性读这一篇"，
 * 新的是"agent 自己去查库"；界面上给用户一个开关，不互相覆盖。
 */

import { computed, reactive } from 'vue'
import { authFetch } from '../auth'
import { humanizeError, humanizeStatus } from '../userError'

const state = reactive({
  sceneId: 'read_ask',
  scenes: [],
  config: null,
  /**
   * **每个场景一条独立线程**：`{ [sceneId]: { messages, busy, error } }`。
   *
   * ⚠️ 2026-10-19 用户指出两件事，都出在这里：
   * ① 读懂和写作共用一条对话（`messages` 只有一份）——两个模块问的是完全不同的东西，
   *    混在一条里既看不懂也会互相干扰上下文；
   * ② 没有"开新对话"的入口，聊歪了只能刷新页面。
   * 现在按场景隔离，切走再切回来历史还在；`newThread()` 只清当前场景。
   */
  threads: {},
  configOpen: false,
  // 设置弹窗：自定义类配置（接口地址 / API Key / 强度 / 厂商）都收在这里，
  // 输入框旁边只负责「选模型」——两件事不混在一个按钮里。
  settingsOpen: false,
  saving: false,
  saveNote: '',
})

/** 取（必要时建）某个场景的线程。 */
export function threadOf(sceneId = state.sceneId) {
  const key = sceneId || 'read_ask'
  if (!state.threads[key]) {
    state.threads[key] = { messages: [], busy: false, error: '' }
  }
  return state.threads[key]
}

export const agentMessages = computed(() => threadOf().messages)
export const agentBusy = computed(() => threadOf().busy)
export const agentError = computed(() => threadOf().error)
export const agentConfig = computed(() => state.config)
export const agentConfigOpen = computed(() => state.configOpen)
export const agentSaveNote = computed(() => state.saveNote)
export const agentScenes = computed(() => state.scenes)

/** 场景列表（自描述：前端据此渲染，后端加场景不用改前端）。 */
export async function loadScenes() {
  try {
    const res = await authFetch('/api/agent/scenes')
    if (!res.ok) return
    const body = await res.json()
    state.scenes = body.items || []
  } catch {
    /* 场景列表拿不到不阻塞对话 */
  }
}

export async function loadConfig() {
  try {
    const res = await authFetch('/api/agent/config')
    if (!res.ok) return
    state.config = await res.json()
  } catch {
    /* 同上 */
  }
}

export function setScene(sceneId) {
  state.sceneId = sceneId
}

export function toggleConfig(open) {
  state.configOpen = open === undefined ? !state.configOpen : Boolean(open)
  state.saveNote = ''
}

/** 保存配置。`apiKey` 留空 = 不动原密钥（后端也是这个口径）。 */
export async function saveAgentConfig({ baseUrl, model, tier, apiKey }) {
  state.saving = true
  state.saveNote = ''
  try {
    const payload = { base_url: baseUrl, model, tier }
    if (apiKey) payload.api_key = apiKey
    const res = await authFetch('/api/agent/config', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
    const body = await res.json().catch(() => ({}))
    if (!res.ok) {
      state.saveNote = humanizeStatus(res.status, body.detail, '保存失败，请稍后重试')
      return false
    }
    state.config = body
    state.saveNote = '已保存'
    return true
  } catch (exc) {
    state.saveNote = humanizeError(exc, '保存失败，请稍后重试')
    return false
  } finally {
    state.saving = false
  }
}

/**
 * 开一条新对话：**只清当前场景**，别的场景的历史不动。
 *
 * 为什么不清全局：读懂聊到一半去写作问一句，回来还该看到原来的对话——
 * 这是"两个模块"该有的样子（用户 2026-10-19 指出）。
 */
export function newThread(sceneId = state.sceneId) {
  const thread = threadOf(sceneId)
  thread.messages = []
  thread.error = ''
  thread.busy = false
}

/** 旧名字，保留兼容（等价于 `newThread()`）。 */
export function resetAgentThread() {
  newThread()
}

/**
 * 发一个问题。`scope` 是页面上下文（如 `{ task_id }`），后端只收白名单字段。
 */
export async function sendAgent(question, scope = {}) {
  const thread = threadOf()
  const text = String(question || '').trim()
  if (!text || thread.busy) return
  thread.error = ''
  thread.messages.push({ role: 'user', text })
  const turn = reactive({
    role: 'assistant',
    text: '',
    thinking: '',
    steps: [],
    sources: [],
    dropped: [],
    usage: null,
    // 写作侧：可采用的替换建议 + 直接写进正文的操作 + 服务端校验说明
    revisions: [],
    ops: [],
    notes: [],
    
    error: '',
    // `done=false`：还在生成（过程可见）；`true`：过程收起、只留正文
    done: false,
    // 元信息与重试用：原问题、发起时间、用时、用的哪个模型
    question: text,
    startedAt: Date.now(),
    elapsedMs: 0,
    model: '',
    // 阶段1 展示态（后端给了就消费，没给保持默认；D5）
    mode: '',
    retrieval: null,
    verification: null,
    evidence: [],
    chunks: [],
    answerStatus: '',
    // W4.6 冻结字段（缺省保持 null/空串，界面显示"未返回"不伪造）
    claims: null,
    citationCheck: null,
    jsonStatus: '',
    requestCount: null,
    qaTraceId: null,
    // W4.7 冻结字段（缺省 undefined/null；Agent 投影的 null/false 为如实语义）
    refusalReason: '',
    claimsAvailable: null,
    validClaimIds: null,
    evidenceLevel: undefined,
    inferenceOnly: false,
    supportingExcerpt: '',
    unresolvedParts: [],
    questionParts: [],
    unresolved: null,
    contextRoles: undefined,
    contextRoleSummary: undefined,
    supplementaryRecall: null,
  })
  thread.messages.push(turn)
  thread.busy = true
  try {
    const res = await authFetch('/api/agent/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ scene: state.sceneId, question: text, scope }),
    })
    const body = await res.json().catch(() => ({}))
    if (!res.ok) {
      turn.error = humanizeStatus(res.status, body.detail, '没答出来，请稍后重试')
      return
    }
    turn.done = true
    turn.elapsedMs = Date.now() - (turn.startedAt || Date.now())
    turn.text = body.answer || body.text || ''
    turn.steps = body.steps || []
    turn.sources = Array.isArray(body.sources)
      ? body.sources
      : Array.isArray(body.source_block_ids)
        ? body.source_block_ids
        : []
    turn.dropped = body.dropped_sources || []
    turn.usage = body.usage || null
    applyStage1Fields(turn, body)
  } catch (exc) {
    turn.error = humanizeError(exc, '请求失败，请稍后重试')
  } finally {
    thread.busy = false
  }
}

/** 轨迹里"真正查了什么"：只留工具调用/返回，收尾那条（final_result）不算查。 */
export function toolStepsOf(turn) {
  return (turn.steps || []).filter((step) => {
    const name = String(step.name || '')
    return !name.includes('final_result')
  })
}

/**
 * 流式发问（SSE）。与 `sendAgent` 的差别**只在传输**：
 * 事件类型与最终结构完全一致，所以界面不用分两套。
 *
 * ⚠️ 用 `fetch` + `ReadableStream` 而不是 `EventSource`：
 * EventSource 只能 GET、也带不了 `Authorization` 头。
 */
export async function sendAgentStream(question, scope = {}, attachments = []) {
  const thread = threadOf()
  const text = String(question || '').trim()
  const files = Array.isArray(attachments) ? attachments : []
  if ((!text && !files.length) || thread.busy) return
  const displayText = text || '请分析附件内容。'
  thread.error = ''
  thread.messages.push({
    role: 'user',
    text: displayText,
    attachments: files.map((f) => ({
      name: f.name || '附件',
      kind: f.kind || 'file',
      mime: f.mime || '',
      preview: f.kind === 'image' ? (f.preview || '') : '',
    })),
  })
  const turn = reactive({
    role: 'assistant',
    text: '',
    thinking: '',
    steps: [],
    sources: [],
    dropped: [],
    usage: null,
    error: '',
    // `done=false`：还在生成（过程可见）；`true`：过程收起、只留正文
    done: false,
    // 元信息与重试用：原问题、发起时间、用时、用的哪个模型
    question: displayText,
    startedAt: Date.now(),
    elapsedMs: 0,
    model: '',
    // 阶段1 展示态（后端给了就消费，没给保持默认；D5）
    mode: '',
    retrieval: null,
    verification: null,
    evidence: [],
    chunks: [],
    answerStatus: '',
    // W4.6 冻结字段（缺省保持 null/空串，界面显示"未返回"不伪造）
    claims: null,
    citationCheck: null,
    jsonStatus: '',
    requestCount: null,
    qaTraceId: null,
    // W4.7 冻结字段（缺省 undefined/null；Agent 投影的 null/false 为如实语义）
    refusalReason: '',
    claimsAvailable: null,
    validClaimIds: null,
    evidenceLevel: undefined,
    inferenceOnly: false,
    supportingExcerpt: '',
    unresolvedParts: [],
    questionParts: [],
    unresolved: null,
    contextRoles: undefined,
    contextRoleSummary: undefined,
    supplementaryRecall: null,
  })
  thread.messages.push(turn)
  thread.busy = true
  try {
    const res = await authFetch('/api/agent/chat/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify({
        scene: state.sceneId,
        question: displayText,
        scope,
        ...(files.length
          ? {
              attachments: files.map((f) => ({
                name: f.name || '附件',
                mime: f.kind === 'image' ? (f.mime || 'image/png') : 'text/plain',
                data: f.data || '',
              })),
            }
          : {}),
      }),
    })
    if (!res.ok) {
      const body = await res.json().catch(() => ({}))
      turn.error = humanizeStatus(res.status, body.detail, '没答出来，请稍后重试')
      return
    }
    if (!res.body) {
      turn.error = '这个浏览器不支持流式读取'
      return
    }
    const reader = res.body.getReader()
    const decoder = new TextDecoder('utf-8')
    let buffer = ''
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      // SSE：事件之间用空行分隔
      let cut = buffer.indexOf('\n\n')
      while (cut !== -1) {
        const chunk = buffer.slice(0, cut)
        buffer = buffer.slice(cut + 2)
        cut = buffer.indexOf('\n\n')
        const line = chunk.split('\n').find((l) => l.startsWith('data: '))
        if (!line) continue
        let event = null
        try {
          event = JSON.parse(line.slice(6))
        } catch {
          continue
        }
        applyEvent(turn, event)
      }
    }
  } catch (exc) {
    turn.error = humanizeError(exc, '请求失败，请稍后重试')
  } finally {
    thread.busy = false
    if (turn.draftChanged || (turn.ops && turn.ops.length)) {
      window.dispatchEvent(new CustomEvent('docwise:draft-changed'))
    }
  }
}

/** 把一帧事件并到这一轮回答里（后端形状见 `app/agent/runtime.stream_scene`）。 */
function applyEvent(turn, event) {
  if (event.type === 'tool_call') {
    turn.steps.push({
      kind: 'tool_call',
      name: event.name,
      args: event.args,
      // 到达时间：界面用它算"这一步用了多久"（没有时间感 = 像卡住）
      ts: Date.now(),
    })
  } else if (event.type === 'tool_result') {
    turn.steps.push({
      kind: 'tool_result',
      name: event.name,
      ok: event.ok !== false,
      excerpt: event.excerpt || '',
      ts: Date.now(),
    })
  } else if (event.type === 'thinking') {
    // 思考片段：只进"过程"，不进正文
    turn.thinking += event.text || ''
  } else if (event.type === 'delta') {
    turn.text += event.text || ''
  } else if (event.type === 'final') {
    turn.done = true
    turn.model = event.model || (state.config && state.config.model) || ''
    turn.elapsedMs = Date.now() - (turn.startedAt || Date.now())
    // 以 final 为准（模型可能边流边改口，最终答案才算数）
    if (event.answer) turn.text = event.answer
    turn.sources = Array.isArray(event.sources)
      ? event.sources
      : Array.isArray(event.source_block_ids)
        ? event.source_block_ids
        : []
    turn.dropped = event.dropped_sources || []
    turn.revisions = event.revisions || []
    turn.ops = event.ops || []
    turn.notes = event.notes || []
    // AI 改过版式：写作页据此重拉草稿（撤销走「版本」页签）
    turn.draftChanged = Boolean(event.draft_changed)
    turn.usage = event.usage || null
    applyStage1Fields(turn, event)
    if (event.steps && event.steps.length) turn.steps = event.steps
  } else if (event.type === 'error') {
    turn.error = humanizeError(event.message, '模型调用失败，请稍后重试')
  }
}

/** 阶段1/ W4.6 可选字段：缺省保持默认；`qa_trace` 全文不在产品界面展示、不写入 turn。 */
function applyStage1Fields(turn, payload) {
  if (!payload || typeof payload !== 'object') return
  if (payload.mode) turn.mode = String(payload.mode)
  if (payload.retrieval && typeof payload.retrieval === 'object') {
    turn.retrieval = payload.retrieval
  }
  if (payload.verification && typeof payload.verification === 'object') {
    turn.verification = payload.verification
  }
  if (Array.isArray(payload.evidence)) turn.evidence = payload.evidence
  if (Array.isArray(payload.chunks)) turn.chunks = payload.chunks
  if (payload.answer_status) turn.answerStatus = String(payload.answer_status)
  // W4.6 冻结响应字段（只追加；旧响应无这些键时保持 null/空串）
  if (Array.isArray(payload.claims)) turn.claims = payload.claims
  if (payload.citation_check && typeof payload.citation_check === 'object') {
    turn.citationCheck = payload.citation_check
  }
  if (typeof payload.json_status === 'string' && payload.json_status) {
    turn.jsonStatus = payload.json_status
  }
  if (
    typeof payload.request_count === 'number' &&
    Number.isFinite(payload.request_count)
  ) {
    turn.requestCount = payload.request_count
  }
  if (typeof payload.qa_trace_id === 'string' && payload.qa_trace_id) {
    turn.qaTraceId = payload.qa_trace_id
  }
  // W4.7 冻结响应字段（只追加；用 in 判断保留 Agent 投影的 null/false 如实语义）
  if (typeof payload.refusal_reason === 'string') {
    turn.refusalReason = payload.refusal_reason
  }
  if (typeof payload.claims_available === 'boolean') {
    turn.claimsAvailable = payload.claims_available
  }
  if (Array.isArray(payload.valid_claim_ids)) {
    turn.validClaimIds = payload.valid_claim_ids
  }
  if ('evidence_level' in payload) {
    turn.evidenceLevel = payload.evidence_level
  }
  if (typeof payload.inference_only === 'boolean') {
    turn.inferenceOnly = payload.inference_only
  }
  if (typeof payload.supporting_excerpt === 'string') {
    turn.supportingExcerpt = payload.supporting_excerpt
  }
  if (Array.isArray(payload.unresolved_parts)) {
    turn.unresolvedParts = payload.unresolved_parts
  }
  if (Array.isArray(payload.question_parts)) {
    turn.questionParts = payload.question_parts
  }
  if (Array.isArray(payload.unresolved)) {
    turn.unresolved = payload.unresolved
  }
  if ('context_roles' in payload) {
    turn.contextRoles = payload.context_roles
  }
  if ('context_role_summary' in payload) {
    turn.contextRoleSummary = payload.context_role_summary
  }
  if ('supplementary_recall' in payload) {
    turn.supplementaryRecall = payload.supplementary_recall
  }
}

/** 打开/关闭设置弹窗（模型列表底部的「更多设置…」走它）。 */
export function openSettings(open = true) {
  state.settingsOpen = open
  if (open) loadConfig()
}

export const agentSettingsOpen = computed(() => state.settingsOpen)

/** 重试一条失败的回答：把那条撤掉，用原问题再问一次。 */
export function retryTurn(turn, scope = {}) {
  const thread = threadOf()
  const index = thread.messages.indexOf(turn)
  const question = turn && turn.question
  if (index >= 0) thread.messages.splice(index, 1)
  if (question) return sendAgentStream(question, scope)
}

/** 当前场景 id（组件用来判断要不要切）。 */
export const agentSceneId = computed(() => state.sceneId)
