/**
 * 块管理上下文（W1 / F-07、F-08）。
 *
 * 问题：阅读页点「块管理」只是 `navigate('weknora')`，到那边要用户手输「文档编号」，
 * 返回又固定回库页——用户刚读的那篇文献上下文全丢了。
 *
 * 做法：进块管理前把「当前任务号 + 文件名」记进 sessionStorage（只在当前标签页有效，
 * 关掉页面就没了，不落库、不写 localStorage 长期留存）；块管理页读取后自动带入编号、
 * 显示「当前文献：xxx（文档编号 N）」，返回时回到 `#/read/:taskId`。
 *
 * 注意：
 * - 不读写 `location.hash`（地址只在 router.js 里读写，契约 §0.5）。
 * - 文档编号口径：未迁移库按同号兼容（`resolve_document_id` 的 legacy 分支），
 *   所以这里用 taskId 作为默认文档编号；迁移后编号不同的库允许用户在输入框里改。
 */
const KEY = 'docwise_upgrade_ctx'

function storage() {
  try {
    if (typeof sessionStorage === 'undefined') return null
    return sessionStorage
  } catch {
    return null
  }
}

/** 记下当前阅读上下文。taskId 不合法时什么都不做。 */
export function rememberReaderContext({ taskId, filename } = {}) {
  const id = Number(taskId)
  if (!Number.isInteger(id) || id <= 0) return
  const store = storage()
  if (!store) return
  try {
    store.setItem(
      KEY,
      JSON.stringify({ taskId: id, filename: String(filename || ''), from: 'read' }),
    )
  } catch {
    /* 隐私模式 / 配额满：拿不到上下文也不该挡导航 */
  }
}

/** 读当前阅读上下文；没有或损坏返回 null。 */
export function readReaderContext() {
  const store = storage()
  if (!store) return null
  try {
    const raw = store.getItem(KEY)
    if (!raw) return null
    const data = JSON.parse(raw)
    const id = Number(data && data.taskId)
    if (!Number.isInteger(id) || id <= 0) return null
    return { taskId: id, filename: String((data && data.filename) || ''), from: 'read' }
  } catch {
    return null
  }
}

export function clearReaderContext() {
  const store = storage()
  if (!store) return
  try {
    store.removeItem(KEY)
  } catch {
    /* ignore */
  }
}
