<template>
  <section class="wk-panel" aria-label="视觉补读任务">
    <div class="wk-panel-head">
      <div>
        <h2 class="wk-panel-title">视觉补读任务</h2>
        <p class="wk-panel-sub">
          提交扫描页与图表的视觉补读任务，查看进度与取消。
        </p>
      </div>
      <button
        type="button"
        class="btn ghost sm"
        data-role="vision-refresh"
        :disabled="listLoading"
        @click="refreshAll"
      >
        {{ listLoading ? '刷新中…' : '刷新' }}
      </button>
    </div>

    <HonestNote
      v-if="switchOff"
      class="wk-note"
      data-role="vision-disabled"
      text="视觉补读功能暂时关闭；已有任务仍可查看和取消。"
    />
    <HonestNote
      v-else-if="notMigrated"
      class="wk-note"
      data-role="vision-not-migrated"
      text="视觉补读数据还没准备好（需要管理员完成初始化）——当前不能提交或读取任务。"
    />
    <HonestNote
      v-else-if="listError"
      class="wk-note"
      data-role="vision-list-error"
      :text="listError"
    />

    <form class="wk-form" aria-label="提交视觉补读任务" @submit.prevent="submitJob">
      <h3 class="wk-h">提交新任务</h3>
      <div class="wk-filters">
        <label class="wk-field">
          <span>文档编号</span>
          <input
            v-model="formDocumentId"
            class="wk-input"
            type="text"
            inputmode="numeric"
            aria-label="视觉任务文档编号"
            placeholder="正整数"
          />
        </label>
        <label class="wk-field">
          <span>请求编号（可选，防重复提交）</span>
          <input
            v-model="idempotencyKey"
            class="wk-input"
            type="text"
            maxlength="128"
            aria-label="请求编号"
            placeholder="同一文档重复提交不新建任务"
          />
        </label>
      </div>

      <div class="wk-regions" aria-label="补读区域">
        <div v-for="(region, index) in regions" :key="index" class="wk-region-row">
          <label class="wk-field">
            <span>第 {{ index + 1 }} 个区域 · 页码</span>
            <input
              v-model="region.page"
              class="wk-input wk-page-input"
              type="text"
              inputmode="numeric"
              :aria-label="`第 ${index + 1} 个区域页码`"
              placeholder="≥ 1"
            />
          </label>
          <label class="wk-field">
            <span>类型</span>
            <select
              v-model="region.kind"
              class="wk-input"
              :aria-label="`第 ${index + 1} 个区域类型`"
            >
              <option v-for="kind in REGION_KINDS" :key="kind" :value="kind">
                {{ regionKindLabel(kind) }}
              </option>
            </select>
          </label>
          <label class="wk-field wk-bbox-field">
            <span>坐标框（可选，x0,y0,x1,y1）</span>
            <input
              v-model="region.bbox"
              class="wk-input"
              type="text"
              :aria-label="`第 ${index + 1} 个区域坐标框`"
              placeholder="留空=整页"
            />
          </label>
          <button
            type="button"
            class="btn ghost sm"
            :disabled="regions.length <= 1"
            :aria-label="`删除第 ${index + 1} 个区域`"
            @click="removeRegion(index)"
          >
            删除
          </button>
        </div>
      </div>

      <div class="wk-form-ops">
        <button
          type="button"
          class="btn ghost sm"
          data-role="vision-add-region"
          :disabled="regions.length >= 20"
          @click="addRegion"
        >
          添加区域
        </button>
        <button
          type="submit"
          class="btn primary sm"
          data-role="vision-submit"
          :disabled="submitting || switchOff || notMigrated"
        >
          {{ submitting ? '提交中…' : '提交视觉补读任务' }}
        </button>
      </div>

      <p v-if="formError" class="wk-error" role="alert" data-role="vision-form-error">
        {{ formError }}
      </p>
      <p v-if="formNotice" class="wk-notice" data-role="vision-form-notice">
        {{ formNotice }}
      </p>
    </form>

    <div class="wk-filters" aria-label="任务筛选">
      <label class="wk-field">
        <span>任务状态</span>
        <select v-model="statusFilter" class="wk-input" aria-label="任务状态" @change="loadJobs()">
          <option value="">全部状态</option>
          <option v-for="status in JOB_STATUSES" :key="status" :value="status">
            {{ jobStatusLabel(status) }}
          </option>
        </select>
      </label>
      <!-- 列表为空时不另出「当前没有进行中的任务」，避免与下方空态同时说两句"没有任务" -->
      <span v-if="jobs.length" class="wk-muted" data-role="vision-poll-hint">
        {{ hasActive ? '有任务进行中，页面会自动刷新状态。' : '列表中的任务均已结束。' }}
      </span>
    </div>

    <div class="wk-layout" :class="{ 'wk-layout-single': !jobs.length }">
      <div class="wk-list-col">
        <p v-if="listLoading && !jobs.length" class="wk-state" data-role="vision-loading">
          正在读取视觉任务…
        </p>
        <p
          v-else-if="!jobs.length && !listError && !notMigrated"
          class="wk-state"
          data-role="vision-empty"
        >
          {{ emptyText }}
        </p>

        <ul v-if="jobs.length" class="wk-list" aria-label="视觉任务列表">
          <li v-for="job in jobs" :key="job.job_id" class="wk-job">
            <button
              type="button"
              class="wk-row"
              :class="{ on: selectedJob && selectedJob.job_id === job.job_id }"
              data-role="vision-job-row"
              :aria-pressed="selectedJob && selectedJob.job_id === job.job_id ? 'true' : 'false'"
              @click="openJob(job)"
            >
              <span class="wk-row-top">
                <strong>任务 #{{ job.job_id }}</strong>
                <span class="wk-badge" :data-status="job.status">
                  {{ jobStatusLabel(job.status) }}
                </span>
                <span v-if="job.error_code" class="wk-badge wk-lock-tag">
                  {{ errorCodeLabel(job.error_code) }}
                </span>
              </span>
              <span class="wk-row-text">{{ formatJobRegions(job.regions) }}</span>
              <span class="wk-row-meta">
                <span>文档 {{ job.document_id }}</span>
                <span v-if="job.attempts !== undefined">尝试 {{ job.attempts }}/{{ job.max_attempts }}</span>
                <span v-if="job.created_at">{{ job.created_at }}</span>
              </span>
            </button>
            <div class="wk-job-ops">
              <button
                type="button"
                class="btn ghost sm"
                data-role="vision-cancel"
                :disabled="isTerminalJob(job.status) || cancellingId === job.job_id"
                :title="isTerminalJob(job.status) ? '任务已结束，不能再取消' : '取消这个视觉任务'"
                @click="cancelJob(job)"
              >
                {{ cancellingId === job.job_id ? '取消中…' : '取消任务' }}
              </button>
              <span
                v-if="isTerminalJob(job.status)"
                class="wk-muted"
                data-role="vision-terminal-hint"
              >
                已结束，不可取消
              </span>
            </div>
          </li>
        </ul>
      </div>

      <!-- 一条任务都没有时不渲染右侧详情列：只保留列表那一处空态，不再并排出现两句"没有/选一个" -->
      <div v-if="jobs.length" class="wk-detail-col" aria-live="polite">
        <p v-if="detailLoading" class="wk-state" data-role="vision-detail-loading">
          正在读取任务详情…
        </p>
        <p v-else-if="!selectedJob" class="wk-state" data-role="vision-detail-empty">
          点左侧某条任务查看详情。
        </p>
        <p v-if="detailError" class="wk-error" role="alert" data-role="vision-detail-error">
          {{ detailError }}
        </p>
        <p v-if="cancelError" class="wk-error" role="alert" data-role="vision-cancel-error">
          {{ cancelError }}
        </p>

        <template v-if="selectedJob">
          <div class="wk-detail-head">
            <h3 class="wk-detail-title">任务 #{{ selectedJob.job_id }}</h3>
            <span class="wk-badge">{{ jobStatusLabel(selectedJob.status) }}</span>
          </div>
          <dl class="wk-meta-grid">
            <div>
              <dt>文档编号</dt>
              <dd>{{ selectedJob.document_id }}</dd>
            </div>
            <div>
              <dt>尝试次数</dt>
              <dd>{{ selectedJob.attempts }} / {{ selectedJob.max_attempts }}</dd>
            </div>
            <div>
              <dt>请求编号</dt>
              <dd>{{ selectedJob.idempotency_key || '（未使用）' }}</dd>
            </div>
            <div>
              <dt>创建时间</dt>
              <dd>{{ selectedJob.created_at || '未返回' }}</dd>
            </div>
            <div>
              <dt>结束时间</dt>
              <dd>{{ selectedJob.finished_at || '尚未结束' }}</dd>
            </div>
          </dl>
          <p v-if="selectedJob.error_code" class="wk-error" data-role="vision-detail-error-code">
            未成功原因：{{ errorCodeLabel(selectedJob.error_code) }}
            <template v-if="cleanErrorMessage(selectedJob.error_message)">
              · {{ cleanErrorMessage(selectedJob.error_message) }}
            </template>
          </p>
          <section class="wk-section" aria-label="补读区域">
            <h4 class="wk-h">补读区域</h4>
            <p class="wk-text">{{ formatJobRegions(selectedJob.regions) }}</p>
          </section>
          <section v-if="selectedJob.result" class="wk-section" aria-label="任务结果">
            <h4 class="wk-h">任务结果</h4>
            <pre class="wk-text">{{ resultSummary(selectedJob.result) }}</pre>
          </section>
        </template>
      </div>
    </div>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import HonestNote from './HonestNote.vue'
import {
  cancelVisionIngestJob,
  createVisionIngestJob,
  getVisionIngestJob,
  listVisionIngestJobs,
} from '../weknoraApi'
import {
  errorCodeLabel,
  errorText,
  formatJobRegions,
  formatJobResultText,
  isTerminalJob,
  jobStatusLabel,
  regionKindLabel,
} from '../weknoraText'

const REGION_KINDS = ['auto', 'figure', 'table', 'formula', 'text']
const JOB_STATUSES = ['queued', 'running', 'succeeded', 'partial', 'failed', 'cancelled']

const props = defineProps({
  documentId: { type: [Number, String], default: '' },
  pollMs: { type: Number, default: 3000 },
  autoPoll: { type: Boolean, default: true },
})

const formDocumentId = ref(String(props.documentId ?? ''))
const idempotencyKey = ref('')
const regions = ref([{ page: '1', kind: 'auto', bbox: '' }])
const submitting = ref(false)
const formError = ref('')
const formNotice = ref('')
const switchOff = ref(false)
const notMigrated = ref(false)

const jobs = ref([])
const listLoading = ref(false)
const listError = ref('')
const statusFilter = ref('')
const selectedJob = ref(null)
const detailLoading = ref(false)
const detailError = ref('')
const cancelError = ref('')
const cancellingId = ref(0)

let timer = null
let unmounted = false

const hasActive = computed(() =>
  jobs.value.some((job) => job && (job.status === 'queued' || job.status === 'running')),
)

/** 空态只说一句、分两种原因（从未有任务 vs 当前筛选下没有）。 */
const emptyText = computed(() =>
  statusFilter.value
    ? '这个状态下没有匹配的任务，可切换「全部状态」查看。'
    : '还没有视觉补读任务。填写文档编号与页码后提交一个。',
)

function addRegion() {
  if (regions.value.length >= 20) return
  regions.value = [...regions.value, { page: '1', kind: 'auto', bbox: '' }]
}

function removeRegion(index) {
  if (regions.value.length <= 1) return
  regions.value = regions.value.filter((_, i) => i !== index)
}

function parsePositiveInt(raw) {
  const value = String(raw ?? '').trim()
  if (!/^\d+$/.test(value)) return null
  const number = Number(value)
  return Number.isInteger(number) && number >= 1 ? number : null
}

function parseBbox(raw) {
  const value = String(raw ?? '').trim()
  if (!value) return null
  const parts = value.split(',').map((part) => part.trim())
  if (parts.length !== 4) return undefined
  const numbers = parts.map((part) => Number(part))
  if (numbers.some((n) => !Number.isFinite(n))) return undefined
  const [x0, y0, x1, y1] = numbers
  if (!(x0 >= 0 && y0 >= 0 && x0 < x1 && y0 < y1)) return undefined
  return numbers
}

function buildRegions() {
  if (!regions.value.length) return { error: '补读区域不能为空' }
  if (regions.value.length > 20) return { error: '补读区域最多 20 个' }
  const normalized = []
  for (const [index, item] of regions.value.entries()) {
    const page = parsePositiveInt(item.page)
    if (!page) return { error: `第 ${index + 1} 个区域的页码必须是正整数` }
    const kind = REGION_KINDS.includes(item.kind) ? item.kind : 'auto'
    const bbox = parseBbox(item.bbox)
    if (bbox === undefined) {
      return { error: `第 ${index + 1} 个区域的坐标框不合法（需 4 个数字且 x0<x1、y0<y1）` }
    }
    normalized.push(bbox ? { page, kind, bbox } : { page, kind })
  }
  return { regions: normalized }
}

function resultSummary(result) {
  try {
    return formatJobResultText(result)
  } catch {
    return '任务结果暂时无法展示，请稍后刷新重试。'
  }
}

/** 后端补读失败说明里常带 `（budget_exceeded）` 这类英文错误码括号，去掉后再上屏。 */
function cleanErrorMessage(message) {
  const raw = String(message || '').trim()
  if (!raw) return ''
  if (/Traceback|HTTP\s*\d|Exception/i.test(raw)) return ''
  return raw
    .replace(/[（(]\s*[a-z][a-z0-9_]*\s*[）)]/gi, '')
    .replace(/\s{2,}/g, ' ')
    .trim()
    .slice(0, 160)
}

function stopPolling() {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}

function ensurePolling() {
  if (!props.autoPoll || unmounted) return
  if (timer) return
  if (!hasActive.value) return
  timer = setInterval(() => {
    if (unmounted) return
    loadJobs({ silent: true })
    if (selectedJob.value) loadDetail(selectedJob.value.job_id, { silent: true })
  }, Math.max(250, Number(props.pollMs) || 3000))
}

function applyListError(err) {
  if (err && err.errorCode === 'not_migrated') {
    notMigrated.value = true
    listError.value = ''
    return
  }
  listError.value = errorText(err)
}

async function loadJobs({ silent = false } = {}) {
  if (!silent) listLoading.value = true
  try {
    const data = await listVisionIngestJobs({
      documentId: String(props.documentId ?? '').trim() || undefined,
      status: statusFilter.value || undefined,
      limit: 20,
    })
    jobs.value = Array.isArray(data.items) ? data.items : []
    listError.value = ''
    notMigrated.value = false
    if (hasActive.value) ensurePolling()
    else stopPolling()
  } catch (err) {
    if (!silent) applyListError(err)
    stopPolling()
  } finally {
    if (!silent) listLoading.value = false
  }
}

async function loadDetail(jobId, { silent = false } = {}) {
  if (!silent) detailLoading.value = true
  try {
    const job = await getVisionIngestJob(jobId)
    selectedJob.value = job
    detailError.value = ''
  } catch (err) {
    if (!silent) detailError.value = errorText(err)
  } finally {
    if (!silent) detailLoading.value = false
  }
}

function openJob(job) {
  cancelError.value = ''
  detailError.value = ''
  if (!job || job.job_id === undefined || job.job_id === null) return
  loadDetail(job.job_id)
}

async function refreshAll() {
  cancelError.value = ''
  detailError.value = ''
  await loadJobs()
  if (selectedJob.value) await loadDetail(selectedJob.value.job_id)
}

async function submitJob() {
  if (submitting.value) return
  formError.value = ''
  formNotice.value = ''
  const documentId = parsePositiveInt(formDocumentId.value)
  if (!documentId) {
    formError.value = '文档编号必须是正整数'
    return
  }
  const built = buildRegions()
  if (built.error) {
    formError.value = built.error
    return
  }
  submitting.value = true
  try {
    const job = await createVisionIngestJob({
      documentId,
      regions: built.regions,
      idempotencyKey: idempotencyKey.value,
    })
    formNotice.value = `任务已受理：编号 ${job.job_id}，当前状态：${jobStatusLabel(job.status)}。`
    switchOff.value = false
    notMigrated.value = false
    idempotencyKey.value = ''
    selectedJob.value = job
    await loadJobs({ silent: true })
  } catch (err) {
    if (err && err.errorCode === 'vision_disabled') {
      switchOff.value = true
      formError.value = ''
      return
    }
    if (err && err.errorCode === 'not_migrated') {
      notMigrated.value = true
      formError.value = ''
      return
    }
    formError.value = errorText(err)
  } finally {
    submitting.value = false
  }
}

async function cancelJob(job) {
  if (!job || isTerminalJob(job.status)) return
  if (cancellingId.value) return
  cancelError.value = ''
  cancellingId.value = job.job_id
  try {
    const updated = await cancelVisionIngestJob(job.job_id)
    jobs.value = jobs.value.map((item) =>
      item.job_id === updated.job_id ? updated : item,
    )
    if (selectedJob.value && selectedJob.value.job_id === updated.job_id) {
      selectedJob.value = updated
    }
    formNotice.value = `任务 #${updated.job_id} 已取消。`
    if (!hasActive.value) stopPolling()
  } catch (err) {
    cancelError.value = errorText(err)
    if (err && err.errorCode === 'job_terminal') await loadJobs({ silent: true })
  } finally {
    cancellingId.value = 0
  }
}

watch(hasActive, (active) => {
  if (active) ensurePolling()
  else stopPolling()
})

watch(
  () => props.documentId,
  (value) => {
    const next = String(value ?? '')
    if (next) formDocumentId.value = next
    loadJobs()
  },
)

onMounted(() => {
  loadJobs()
})

onBeforeUnmount(() => {
  unmounted = true
  stopPolling()
})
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
.wk-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
  border: 1px solid var(--line, #e5e7eb);
  border-radius: var(--r-md, 10px);
  background: var(--surface, #fff);
}
.wk-h {
  margin: 0;
  font-size: 13.5px;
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
.wk-regions {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.wk-region-row {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 8px;
}
.wk-page-input {
  width: 90px;
}
.wk-bbox-field {
  flex: 1 1 220px;
}
.wk-form-ops {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.wk-layout {
  display: grid;
  grid-template-columns: minmax(260px, 1fr) minmax(300px, 1.2fr);
  gap: 14px;
  align-items: start;
}
.wk-layout.wk-layout-single {
  grid-template-columns: minmax(0, 1fr);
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
.wk-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.wk-job {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 10px;
  border: 1px solid var(--line, #e5e7eb);
  border-radius: var(--r-md, 10px);
  background: var(--surface, #fff);
}
.wk-row {
  width: 100%;
  text-align: left;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--ink, #1f2329);
  font: inherit;
  cursor: pointer;
}
.wk-row-top {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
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
.wk-job-ops {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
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
  grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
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
.wk-section {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-top: 8px;
  border-top: 1px solid var(--line-soft, #f0f2f6);
}
.wk-text {
  margin: 0;
  padding: 8px 10px;
  border-radius: var(--r-sm, 6px);
  background: var(--surface-2, #fbfcfe);
  font-size: 12.5px;
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.wk-json {
  margin: 0;
  max-height: 240px;
  overflow: auto;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11.5px;
}
.wk-muted {
  margin: 0;
  color: var(--muted, #6b7280);
  font-size: 12px;
}
</style>
