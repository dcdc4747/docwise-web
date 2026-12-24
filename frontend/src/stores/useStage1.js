/**
 * 阶段1 服务状态 store（D5）：读 `/api/health` 的 `features`，按需读 Zotero 连接器状态。
 *
 * 取不到就保持空对象/空状态（界面显示「未启用/状态未知」），**不把未连接装成已连接**。
 */

import { ref } from 'vue'

import { apiUrl } from '../api'
import { authFetch } from '../auth'

export const stage1Features = ref({})
export const zoteroStatus = ref(null)
export const stage1Loading = ref(false)
export const stage1Loaded = ref(false)

export async function loadStage1Status({ force = false } = {}) {
  if (stage1Loading.value) return
  if (stage1Loaded.value && !force) return
  stage1Loading.value = true
  try {
    const res = await fetch(apiUrl('/api/health'))
    if (res && res.ok) {
      const body = await res.json().catch(() => ({}))
      stage1Features.value = (body && body.features) || {}
    }
    if (stage1Features.value && stage1Features.value.stage1_zotero) {
      const zres = await authFetch('/api/connectors/zotero/status')
      if (zres && zres.ok) {
        zoteroStatus.value = await zres.json().catch(() => null)
      } else if (zres && zres.status === 404) {
        zoteroStatus.value = {
          state: 'unavailable',
          provider: 'real',
          last_error: '连接器状态接口尚未注册',
        }
      }
    }
  } catch {
    // 状态取不到不阻塞页面：界面如实显示「未启用 / 状态未知」
  } finally {
    stage1Loading.value = false
    stage1Loaded.value = true
  }
}

/** 测试用：重置 store 状态。 */
export function resetStage1Status() {
  stage1Features.value = {}
  zoteroStatus.value = null
  stage1Loading.value = false
  stage1Loaded.value = false
}
