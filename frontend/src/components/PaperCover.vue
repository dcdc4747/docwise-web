<template>
  <div class="pc" :class="{ 'is-ready': ready }" aria-hidden="true">
    <canvas v-show="ready" ref="canvasEl" class="pc-canvas" />
    <div v-if="!ready" class="pc-fallback">
      <span class="pc-rule" />
      <span class="pc-title">{{ coverTitle }}</span>
      <span class="pc-foot">PDF</span>
    </div>
  </div>
</template>

<script setup>
/**
 * 最近读过的论文封面：优先用现有 PDF 结果文件的第一页做真实缩略图；
 * 没有可用 PDF 时降级为暖白纸面文字封面（不显示破图、不伪造图片）。
 * 只读展示：不改后端契约，不写任何数据。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { authFetch } from '../auth'
import { openPdfDocument } from '../pdfLoader'

const props = defineProps({
  task: { type: Object, required: true },
  title: { type: String, default: '' },
})

const canvasEl = ref(null)
const ready = ref(false)
let doc = null
let runId = 0
let disposed = false

const coverTitle = computed(() => (props.title || props.task?.filename || '未命名文献').slice(0, 48))

function release() {
  ready.value = false
  if (doc) {
    try { doc.destroy() } catch { /* ignore */ }
    doc = null
  }
}

async function load() {
  const token = ++runId
  release()
  if (disposed) return
  try {
    const detailRes = await authFetch(`/api/tasks/${props.task.id}`)
    if (!detailRes.ok) return
    const detail = await detailRes.json()
    const fr = detail?.files_ready || {}
    const kind = fr.mono ? 'mono' : fr.dual ? 'dual' : ''
    if (!kind) return

    const { doc: pdf } = await openPdfDocument({
      getBytes: async () => {
        const res = await authFetch(`/api/tasks/${props.task.id}/files/${kind}`)
        if (!res.ok) throw new Error('pdf unavailable')
        return new Uint8Array(await res.arrayBuffer())
      },
    })
    if (token !== runId || disposed) {
      try { pdf.destroy() } catch { /* ignore */ }
      return
    }
    doc = pdf
    const page = await pdf.getPage(1)
    const base = page.getViewport({ scale: 1 })
    const viewport = page.getViewport({ scale: 248 / Math.max(1, base.width) })
    const canvas = canvasEl.value
    const ctx = canvas && typeof canvas.getContext === 'function' ? canvas.getContext('2d') : null
    if (!ctx) return
    canvas.width = Math.round(viewport.width)
    canvas.height = Math.round(viewport.height)
    await page.render({ canvasContext: ctx, viewport }).promise
    if (token !== runId || disposed) return
    ready.value = true
    page.cleanup()
    try { pdf.destroy() } catch { /* ignore */ }
    doc = null
  } catch {
    ready.value = false
    if (doc) {
      try { doc.destroy() } catch { /* ignore */ }
      doc = null
    }
  }
}

onMounted(load)
watch(() => props.task?.id, load)
onBeforeUnmount(() => {
  disposed = true
  runId += 1
  release()
})
</script>

<style scoped>
.pc {
  position: relative;
  flex: 0 0 112px;
  width: 112px;
  height: 148px;
  overflow: hidden;
  border: 1px solid #E4E0D8;
  border-radius: 8px;
  background: #FAF8F4;
  box-shadow: 0 1px 2px rgba(52, 52, 61, 0.06);
}
.pc-canvas {
  display: block;
  width: 100%;
  height: 100%;
  background: #fff;
  object-fit: cover;
}
.pc-fallback {
  display: flex;
  flex-direction: column;
  gap: 8px;
  box-sizing: border-box;
  height: 100%;
  padding: 12px 10px 10px;
  background: #FAF8F4;
}
.pc-rule {
  flex: none;
  width: 20px;
  height: 3px;
  border-radius: 2px;
  background: #8B83C9;
  opacity: 0.75;
}
.pc-title {
  display: -webkit-box;
  flex: 1;
  overflow: hidden;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 4;
  color: #4B4B56;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.45;
  overflow-wrap: anywhere;
}
.pc-foot {
  flex: none;
  color: #9A97A4;
  font-size: 9px;
  font-weight: 600;
  letter-spacing: 0.08em;
}
</style>
