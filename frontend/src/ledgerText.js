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

/** 环节 → 人话（表头那一列的取值，`stage` 就是台账表的"行标题"，契约 §2.8）。 */
export const STAGE_TEXT = {
  extract: '取字',
  ocr: '扫描件 OCR',
  translate: '逐段翻译',
  understanding: '导读 / 术语',
  ask: '问答',
  check: '校对检查',
  cite: '引文',
  edit: '译文编辑',
  // 块曝光（M2 埋点的分母）：一次会话开始记曝光时写一条，不是每块一条
  exposure: '阅读曝光',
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
  engine: '翻译引擎',
  'text-layer': '文字层提取',
  ocr: '扫描件识别',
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
  // 「（第 N 页 · p0_b0）」→「（第 N 页）」
  out = out.replace(/（第\s*\d+\s*页\s*·\s*p\d+_b\d+）/g, (m, _g, off, str) => {
    const page = /第\s*\d+\s*页/.exec(m)
    return page ? `（${page[0]}）` : '（第 ? 页）'
  })
  // 会话 id（"（会话 s_xxxx…）" 整段去掉）
  out = out.replace(/[（(]?\s*会话\s*s_[0-9a-z]+…?\s*[）)]?/gi, '').trim()
  // 其余块编号 → 页码
  out = out.replace(/p(\d+)_b\d+/g, (_m, page) => `第 ${Number(page) + 1} 页`)
  if (/failed|退出码|result\.json|日志尾部|Cannot open|Failed to open|Traceback|EngineError/i.test(out)) {
    if (/扫描件|没有可抽取的文字层|没有文字层|文字块都没有|空文件/.test(out)) {
      return '翻译没有完成：这份 PDF 可能没有可提取的文字层（扫描件或纯图片版）'
    }
    return '翻译没有完成：翻译程序异常退出，可重试或换一份 PDF'
  }
  return out
}
