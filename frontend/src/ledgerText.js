/**
 * 环节台账的文案映射（**全站唯一一份**）。
 *
 * 为什么抽出来：`MeView`（「AI 使用台账」表）与 `ProcessView`（「处理过程」一屏）看的是
 * **同一张表**（契约 §2.5：N17 与 N26 同源），措辞要是各写一份，迟早出现"同一件事两个说法"。
 *
 * ⚠️ `actor` 的两套文案**不是重复**，是两个场景，别合并：
 * - `actorText()`：表格里那一列「走了什么」的**短标签**（列窄，放不下长句）；
 * - `actorChip()`：**数据模型契约 §2.8 的映射表逐字写死**的芯片文案
 *   （`● 不出本机` / `▲ 正文发往模型 API`）——**照抄，不许改**。
 *
 * 这一列为什么重要：`actor` 是**"数据流向"的证据**。`api` 意味着正文真的发往了云端模型 API，
 * 所以对外口径只能是「服务自持 + 文献存本地」，**不能说"数据不出本机"**。
 */

import { cleanBlockText } from './textClean'

/** 环节 → 人话（表头那一列的取值，`stage` 就是台账表的"行标题"，契约 §2.8）。 */
export const STAGE_TEXT = {
  extract: '取字',
  ocr: '扫描件识别',
  translate: '逐段翻译',
  understanding: '导读 / 术语',
  ask: '问答',
  check: '校对检查',
  cite: '引文',
  edit: '译文编辑',
  // 阅读位置记录：一次阅读开始记位置时写一条，不是每块一条
  exposure: '阅读记录',
}

/**
 * 「译文编辑」那一条的 diff（埋点 1，契约 §2.9）。
 *
 * 返回 `{before, after}`；**不是编辑事件、或明细不可读 → `null`**——
 * 调用方据此"这条没有明细"如实说，**不许编一段 diff 出来**。
 */
export function editDiff(row) {
  if (!row || row.stage !== 'edit') return null
  const payload = row.payload
  if (!payload || typeof payload !== 'object') return null
  const before = payload.before
  const after = payload.after
  if (typeof before !== 'string' || typeof after !== 'string') return null
  return { before, after, blockId: String(payload.block_id || '') }
}

/** 环节人话；认不出的阶段**原样显示**（不编、不吞）。 */
export function stageText(stage) {
  if (!stage) return '—'
  return STAGE_TEXT[stage] ? `${STAGE_TEXT[stage]}` : String(stage)
}

/** 表格里的短标签（列窄）。 */
export function actorText(actor) {
  if (actor === 'local') return '本地处理'
  if (actor === 'api') return '发往模型 API'
  if (actor === 'user') return '你（人工）'
  return actor ? String(actor) : '—'
}

/**
 * 数据流向芯片（契约 §2.8 映射表**逐字**：`● 不出本机` / `▲ 正文发往模型 API`）。
 *
 * ⚠️ 这两个字符串是**证据的一部分**，不是装饰：改一个字符就等于改了对外口径。
 */
export function actorChip(actor) {
  if (actor === 'local') return '● 不出本机'
  if (actor === 'api') return '▲ 正文发往模型 API'
  if (actor === 'user') return '● 你（人工）'
  return actor ? String(actor) : '—'
}

/** 芯片的样式类：只有 `api` 才算"发出去了"（`user`/未知一律按本机侧显示，别夸大）。 */
export function actorFlowClass(actor) {
  return actor === 'api' ? 'is-api' : 'is-local'
}


/** 返工：工具列不裸奔内部代号（engine / exposure / model-api / manual-edit…）。 */
const TOOL_TEXT = {
  exposure: '阅读记录',
  'model-api': '模型服务',
  'model-a': '模型服务',
  engine: '翻译处理',
  'text-layer': '文字层提取',
  ocr: '扫描识别',
  'manual-edit': '人工修改',
}

export function toolText(tool) {
  const raw = String(tool ?? '').trim()
  if (!raw) return '—'
  const hit = TOOL_TEXT[raw.toLowerCase()]
  if (hit) return hit
  // 全小写/连字符的内部代号一律不直接上屏；普通中文/人话原样保留
  if (/^[a-z0-9][a-z0-9_.-]*$/i.test(raw) && /[a-z]/i.test(raw)) return '本机处理'
  return raw
}

/** 块编号 → 人话位置（台账摘要/明细里只给页码，不裸露 p0_b0 这类内部编号）。 */
export function blockPositionText(blockId) {
  const raw = String(blockId ?? '').trim()
  if (!raw) return ''
  const matched = /^p(\d+)_b(\d+)$/.exec(raw)
  return matched ? `第 ${Number(matched[1]) + 1} 页` : ''
}

/**
 * 台账摘要清理（返工：模型/会话/块编号/引擎原始报错不外露）。
 * 普通摘要原样保留；只有出现内部标记（会话 id、块编号、failed / 退出码 / 日志尾部）才改写。
 */
export function summaryText(row) {
  let out = String(row?.summary ?? '').trim()
  if (!out) return '—'
  if (row?.stage === 'exposure' || /^开始记录本次阅读的块曝光/.test(out)) {
    return '开始记录本次阅读的阅读位置'
  }
  if (/冒烟测试/.test(out)) {
    return '回答提问（根据文献内容作答）'
  }
  // 「（第 N 页 · p0_b0）」→「（第 N 页）」
  out = out.replace(/（第\s*\d+\s*页\s*·\s*p\d+_b\d+）/g, (m) => {
    const page = /第\s*\d+\s*页/.exec(m)
    return page ? `（${page[0]}）` : '（页码待定）'
  })
  // 会话标识整段去掉（兼容截断省略号与完整 UUID，不留半截尾巴）
  out = out
    .replace(/[（(]?\s*(?:会话|session)\s*[:：]?\s*s_[0-9a-z-]+…?\s*[）)]?/gi, '')
    .replace(/（\s*）|\(\s*\)/g, '')
    .trim()
  // 其余块编号 → 页码
  out = out.replace(/p(\d+)_b\d+/g, (_m, page) => `第 ${Number(page) + 1} 页`)
  if (
    /failed|退出码|result\.json|日志尾部|Cannot open|Failed to open|Traceback|EngineError|引擎处理未完成|引擎未返回|引擎报告完成/i.test(
      out,
    )
  ) {
    if (/扫描件|没有可抽取的文字层|没有文字层|文字块都没有|空文件/.test(out)) {
      return '翻译没有完成：这份 PDF 可能没有可提取的文字层（扫描件或纯图片版）'
    }
    return '翻译没有完成：翻译服务异常中断，可重试或换一份 PDF'
  }
  return out.replace(/翻译引擎/g, '翻译服务')
}

/** 明细里允许展示给用户的键 → 中文标签（白名单之外的原始字段一律不直出）。 */
const PAYLOAD_LABELS = {
  question: '问题',
  answer: '回答',
  blocks: '处理块数',
  translated: '译出块数',
  terms: '术语条数',
  status: '状态',
  mode: '处理方式',
  error: '未成功原因',
}

const VALUE_TEXT = {
  completed: '已完成',
  succeeded: '已完成',
  failed: '未成功',
  partial: '部分完成',
  running: '处理中',
  queued: '排队中',
  'text-layer': '文字层提取',
  ocr: '扫描识别',
}

function cleanDetailValue(key, value) {
  if (value === null || value === undefined || value === '') return ''
  if (typeof value === 'number') return String(value)
  if (typeof value === 'boolean') return value ? '是' : '否'
  const s = cleanBlockText(String(value), { texFont: false })
  if (!s) return ''
  if (key === 'answer' && /冒烟测试/.test(s)) return ''
  if (/引擎处理未完成|failed|Traceback|result\.json|日志尾部/i.test(s) && key === 'error') {
    return '处理过程异常中断，可稍后重试'
  }
  return VALUE_TEXT[s] || s.slice(0, 600)
}

/**
 * 「处理过程 / 看明细」的用户可读明细文本（替代直接 `JSON.stringify(payload)`）。
 *
 * 旧实现把原始 JSON 贴到 `<pre>` 里，用户一展开就看到 `session_id`、`p0_b0`、
 * `called_model`、模型原始报错与「冒烟测试」样例串。这里按白名单翻成中文行：
 * 会话编号、内部块编号、`called_model` 等机器字段不显示（位置只给「第 X 页」）。
 */
export function payloadDetailText(row) {
  const payload = row?.payload
  if (!payload || typeof payload !== 'object') return ''
  const lines = []
  if (row?.stage !== 'exposure') {
    for (const [key, label] of Object.entries(PAYLOAD_LABELS)) {
      if (!(key in payload)) continue
      const v = cleanDetailValue(key, payload[key])
      if (v) lines.push(`${label}：${v}`)
    }
  }
  const pageText =
    blockPositionText(payload.block_id) || blockPositionText(payload.first_block_id)
  if (pageText) lines.push(`位置：${pageText}`)
  return lines.length ? lines.join('\n') : '（这条记录没有更多可展示的内容）'
}
