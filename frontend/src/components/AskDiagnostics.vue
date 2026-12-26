<template>
  <details class="ask-diag" data-role="ask-diagnostics">
    <summary class="ask-diag-sum" data-role="ask-diagnostics-summary">
      诊断信息 · 查询 / 候选 / 重排 / 上下文 / 出处 / 错误
    </summary>
    <div class="ask-diag-body">
      <p v-if="!view.hasAny" class="ask-diag-muted" data-role="diag-empty">
        这一轮没有返回诊断字段（可能是旧响应或尚未完成）。
      </p>
      <template v-else>
        <section class="ask-diag-sec" aria-label="查询与检索状态" data-role="diag-query">
          <h5 class="ask-diag-h">查询与检索状态</h5>
          <dl class="ask-diag-grid">
            <div>
              <dt>Query</dt>
              <dd data-role="diag-query-text">{{ view.query || '未记录' }}</dd>
            </div>
            <div>
              <dt>检索模式</dt>
              <dd data-role="diag-mode">{{ view.retrieval.present ? view.retrieval.used || '未返回' : '未返回' }}</dd>
            </div>
            <div>
              <dt>请求 / 实际</dt>
              <dd data-role="diag-requested">
                {{ view.retrieval.present ? `${view.retrieval.requested || '未返回'} → ${view.retrieval.usedLabel || view.retrieval.used || '未返回'}` : '未返回' }}
              </dd>
            </div>
            <div>
              <dt>降级</dt>
              <dd data-role="diag-degraded">
                {{ view.retrieval.present ? (view.retrieval.degraded ? `是（${view.retrieval.fallbackReason || '未给原因'}）` : '否') : '未返回' }}
              </dd>
            </div>
            <div>
              <dt>切块代 / chunker</dt>
              <dd data-role="diag-generation">
                {{ view.retrieval.generation || '未返回' }} / {{ view.retrieval.chunkerVersion || '未返回' }}
              </dd>
            </div>
            <div>
              <dt>父块展开</dt>
              <dd data-role="diag-context-expanded">
                {{ view.retrieval.contextExpanded === null ? '未返回' : `${view.retrieval.contextExpanded} 处` }}
              </dd>
            </div>
          </dl>
          <p v-if="view.retrieval.embeddingEntries.length" class="ask-diag-mono" data-role="diag-embedding-cache">
            嵌入缓存：
            <span v-for="entry in view.retrieval.embeddingEntries" :key="entry.key" class="ask-diag-chip">
              {{ entry.key }}={{ entry.value }}
            </span>
          </p>
          <p v-if="view.retrieval.error" class="ask-diag-err" data-role="diag-retrieval-error">
            检索错误：{{ view.retrieval.error }}
          </p>
        </section>

        <section class="ask-diag-sec" aria-label="候选与重排阶段" data-role="diag-stages">
          <h5 class="ask-diag-h">候选 / 重排阶段</h5>
          <p v-if="!view.stages.length" class="ask-diag-muted" data-role="diag-stages-empty">
            响应未返回 retrieval.stages（无法展示各阶段候选数）。
          </p>
          <table v-else class="ask-diag-table" aria-label="检索阶段">
            <thead>
              <tr>
                <th scope="col">阶段</th>
                <th scope="col">状态</th>
                <th scope="col">进入</th>
                <th scope="col">产出</th>
                <th scope="col">耗时</th>
                <th scope="col">附加</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="stage in view.stages"
                :key="stage.name"
                :class="{ bad: !stage.ok }"
                data-role="diag-stage"
                :data-stage="stage.name"
              >
                <td>{{ stage.label }}（{{ stage.name }}）</td>
                <td>{{ stage.ok ? '成功' : '失败' }}</td>
                <td>{{ stage.nIn === null ? '—' : stage.nIn }}</td>
                <td>{{ stage.nOut === null ? '—' : stage.nOut }}</td>
                <td>{{ stage.ms === null ? '—' : `${stage.ms} ms` }}</td>
                <td>
                  <span v-if="!stage.extras.length" class="ask-diag-muted">—</span>
                  <span v-for="extra in stage.extras" :key="extra.key" class="ask-diag-chip">
                    {{ extra.label }}={{ extra.value }}
                  </span>
                </td>
              </tr>
            </tbody>
          </table>
          <div class="ask-diag-rerank" data-role="diag-rerank">
            <strong>重排：</strong>
            <span v-if="view.rerank.available">
              {{ view.rerank.ok ? '成功' : '失败' }} ·
              {{ view.rerank.nIn ?? '—' }} → {{ view.rerank.nOut ?? '—' }} 条 ·
              {{ view.rerank.ms === null ? '—' : `${view.rerank.ms} ms` }}
            </span>
            <span v-else>未返回 rerank 阶段</span>
            <span class="ask-diag-muted"> · {{ view.rerank.note }}</span>
          </div>
        </section>

        <section class="ask-diag-sec" aria-label="候选与最终上下文" data-role="diag-candidates">
          <h5 class="ask-diag-h">
            候选与最终上下文（{{ view.candidates.length }} 条，来源：{{ view.candidateSource }}）
          </h5>
          <p class="ask-diag-muted" data-role="diag-context-note">{{ view.context.note }}</p>
          <p class="ask-diag-meta" data-role="diag-context-meta">
            重建上下文合计 {{ view.context.totalChars }} 字 ·
            父块展开 {{ view.context.contextExpanded === null ? '未返回' : `${view.context.contextExpanded} 处` }}
          </p>
          <p v-if="!view.candidates.length" class="ask-diag-muted" data-role="diag-candidates-empty">
            响应未返回 chunks[] / evidence[] 候选列表。
          </p>
          <ol v-else class="ask-diag-cands">
            <li
              v-for="cand in view.candidates"
              :key="cand.chunkKey || cand.sourceId || cand.rank"
              class="ask-diag-cand"
              data-role="diag-candidate"
              :data-source-id="cand.sourceId"
            >
              <div class="ask-diag-cand-head">
                <strong>#{{ cand.rank }}</strong>
                <span class="ask-diag-chip" data-role="diag-candidate-source">
                  {{ cand.sourceId || '无来源 ID' }}
                </span>
                <span v-if="cand.chunkKey && cand.chunkKey !== cand.sourceId" class="ask-diag-mono">
                  {{ cand.chunkKey }}
                </span>
                <span v-if="cand.chunkType" class="ask-diag-chip">{{ cand.chunkType }}</span>
                <span v-if="pageLabel(cand.page)" class="ask-diag-chip">{{ pageLabel(cand.page) }}</span>
                <span v-if="cand.tableNumber" class="ask-diag-chip">Table {{ cand.tableNumber }}</span>
                <span v-if="cand.evidenceStatus" class="ask-diag-chip">
                  {{ cand.evidenceStatusLabel || cand.evidenceStatus }}（{{ cand.evidenceStatus }}）
                </span>
                <span v-if="cand.revision !== null" class="ask-diag-chip">修订 {{ cand.revision }}</span>
                <span v-if="cand.generation" class="ask-diag-chip">代 {{ cand.generation }}</span>
                <span v-if="cand.parentTruncated === true" class="ask-diag-chip">父块已截断</span>
              </div>
              <p v-if="cand.flags.length || cand.protectedKinds.length" class="ask-diag-meta">
                <span v-if="cand.flags.length">flags：{{ cand.flags.join('、') }}</span>
                <span v-if="cand.protectedKinds.length">保护区：{{ cand.protectedKinds.join('、') }}</span>
              </p>
              <p v-if="cand.headingPath.length" class="ask-diag-meta">
                标题路径：{{ cand.headingPath.join(' > ') }}
              </p>
              <div v-if="cand.hasContext" class="ask-diag-context" data-role="diag-candidate-context">
                <span class="ask-diag-label">上下文预览（text + parent_text 重建）</span>
                <pre class="ask-diag-pre">{{ cand.contextText }}</pre>
              </div>
              <p v-else class="ask-diag-muted" data-role="diag-candidate-no-text">
                该条没有 text/parent_text（例如仅 evidence[] 摘要），无法重建上下文文本。
              </p>
              <details v-if="cand.scores && Object.keys(cand.scores).length" class="ask-diag-sub">
                <summary>候选分数</summary>
                <pre class="ask-diag-pre">{{ JSON.stringify({ scores: cand.scores, ranks: cand.ranks }, null, 2) }}</pre>
              </details>
            </li>
          </ol>
        </section>

        <section class="ask-diag-sec" aria-label="来源 ID" data-role="diag-sources">
          <h5 class="ask-diag-h">来源 ID</h5>
          <p data-role="diag-verified-sources">
            <strong>校验通过（sources）：</strong>
            <template v-if="view.sourceIds.verified.length">
              <span v-for="id in view.sourceIds.verified" :key="'v' + id" class="ask-diag-chip">{{ id }}</span>
            </template>
            <span v-else class="ask-diag-muted">未返回</span>
          </p>
          <p data-role="diag-dropped-sources">
            <strong>剔除（dropped_sources）：</strong>
            <template v-if="view.sourceIds.dropped.length">
              <span v-for="id in view.sourceIds.dropped" :key="'d' + id" class="ask-diag-chip">{{ id }}</span>
            </template>
            <span v-else class="ask-diag-muted">无 / 未返回</span>
          </p>
          <p data-role="diag-candidate-source-ids">
            <strong>候选来源 ID：</strong>
            <template v-if="view.sourceIds.candidateSourceIds.length">
              <span v-for="id in view.sourceIds.candidateSourceIds" :key="'c' + id" class="ask-diag-chip">{{ id }}</span>
            </template>
            <span v-else class="ask-diag-muted">未返回</span>
          </p>
        </section>

        <section class="ask-diag-sec" aria-label="引用支持校验" data-role="diag-claims">
          <h5 class="ask-diag-h">引用支持校验（claims / citation_check）</h5>
          <dl class="ask-diag-grid">
            <div>
              <dt>citation_check.status</dt>
              <dd data-role="diag-citation-status">{{ view.citationCheck.statusLabel }}</dd>
            </div>
            <div>
              <dt>table_verification</dt>
              <dd data-role="diag-citation-table">{{ view.citationCheck.tableVerificationText }}</dd>
            </div>
            <div>
              <dt>剔除来源（dropped_source_ids）</dt>
              <dd data-role="diag-citation-dropped">
                <template v-if="view.citationCheck.droppedSourceIds.length">
                  <span
                    v-for="id in view.citationCheck.droppedSourceIds"
                    :key="'cd' + id"
                    class="ask-diag-chip"
                  >{{ id }}</span>
                </template>
                <span v-else class="ask-diag-muted">{{ view.citationCheck.present ? '无' : '未返回' }}</span>
              </dd>
            </div>
          </dl>
          <ul
            v-if="view.citationCheck.dropped.length"
            class="ask-diag-errors"
            data-role="diag-citation-dropped-detail"
          >
            <li v-for="(item, idx) in view.citationCheck.dropped" :key="'cdd' + idx">
              {{ item.sourceId }}（reason={{ item.reason || '未给' }}，from={{ item.from || '未给' }}）
            </li>
          </ul>
          <p class="ask-diag-meta" data-role="diag-claims-summary">
            <template v-if="!view.claims.present">claims：未返回</template>
            <template v-else-if="view.claims.agentUnavailable">
              claims：Agent 链路不产出结构化 claims（claims_available=false，仅 /ask 提供）
            </template>
            <template v-else>
              claims：{{ view.claims.items.length }} 条 · 已支持 {{ view.claims.counts.supported }} ·
              弱支持 {{ view.claims.counts.weak }} · 不支持 {{ view.claims.counts.unsupported }}
            </template>
          </p>
          <p v-if="!view.claims.present" class="ask-diag-muted" data-role="diag-claims-empty">
            响应未返回 claims[]（旧响应或未启用结构化答案）。
          </p>
          <p v-else-if="view.claims.agentUnavailable" class="ask-diag-muted" data-role="diag-claims-empty">
            Agent 链路不产出结构化 claims（claims_available=false，仅 /ask 提供）；不显示为 0 条。
          </p>
          <p v-else-if="!view.claims.items.length" class="ask-diag-muted" data-role="diag-claims-empty">
            claims 为空（0 条）。
          </p>
          <ol v-else class="ask-diag-claims">
            <li
              v-for="(claim, idx) in view.claims.items"
              :key="claim.claimId || idx"
              class="ask-diag-claim"
              data-role="diag-claim"
              :data-support="claim.support"
            >
              <div class="ask-diag-claim-head">
                <strong>{{ claim.claimId || `claim ${idx + 1}` }}</strong>
                <span
                  class="ask-diag-chip"
                  :class="'claim-support-' + (claim.support || 'missing')"
                  data-role="diag-claim-support"
                >{{ claim.supportLabel }}</span>
                <span
                  v-if="claim.evidenceLevel"
                  class="ask-diag-chip"
                  data-role="diag-claim-evidence-level"
                >{{ claim.evidenceLevelLabel }}</span>
              </div>
              <p class="ask-diag-claim-text" data-role="diag-claim-text">
                {{ claim.text || '未返回 claim 文本' }}
              </p>
              <p class="ask-diag-meta" data-role="diag-claim-sources">
                来源：
                <template v-if="claim.sourceBlockIds.length">
                  <span
                    v-for="id in claim.sourceBlockIds"
                    :key="'cs' + id"
                    class="ask-diag-chip"
                  >{{ id }}</span>
                </template>
                <span v-else class="ask-diag-muted">未返回</span>
              </p>
              <p v-if="claim.reason" class="ask-diag-muted" data-role="diag-claim-reason">
                原因：{{ claim.reason }}
              </p>
            </li>
          </ol>
        </section>

        <section class="ask-diag-sec" aria-label="W4.7 拒答与证据诊断" data-role="diag-w47">
          <h5 class="ask-diag-h">W4.7 拒答原因 / 证据强度 / 上下文角色 / 有效 claims / unresolved / 作答前补召回</h5>
          <dl class="ask-diag-grid">
            <div>
              <dt>拒答原因（refusal_reason）</dt>
              <dd data-role="diag-refusal-reason">{{ view.w47.refusal.label }}</dd>
            </div>
            <div>
              <dt>证据强度（evidence_level）</dt>
              <dd data-role="diag-evidence-level">{{ view.w47.evidenceLevel.text }}</dd>
            </div>
            <div>
              <dt>有效 claims（valid_claim_ids）</dt>
              <dd data-role="diag-valid-claims">{{ view.w47.validClaims.summaryText }}</dd>
            </div>
            <div>
              <dt>unresolved（未解决项）</dt>
              <dd data-role="diag-unresolved">{{ view.w47.unresolved.text }}</dd>
            </div>
            <div>
              <dt>作答前补召回（supplementary_recall）</dt>
              <dd data-role="diag-supplementary-recall">{{ view.w47.supplementaryRecall.summaryText }}</dd>
            </div>
          </dl>
          <p class="ask-diag-muted" data-role="diag-refusal-detail">{{ view.w47.refusal.detail }}</p>
          <p class="ask-diag-muted" data-role="diag-evidence-level-note">{{ view.w47.evidenceLevel.note }}</p>
          <p v-if="view.w47.inferenceOnly" class="ask-diag-muted" data-role="diag-inference-only">
            仅弱支持（inference_only=true）：答案属推断，需对照原文。
          </p>

          <div class="ask-diag-roles" data-role="diag-context-roles">
            <p class="ask-diag-meta">
              <strong>上下文角色（context_roles）：</strong>
              <span data-role="diag-context-role-summary">{{ view.w47.contextRoles.text }}</span>
            </p>
            <p
              v-if="view.w47.contextRoles.present && view.w47.contextRoles.items.length"
              class="ask-diag-meta"
              data-role="diag-context-role-chips"
            >
              <span
                v-for="entry in view.w47.contextRoles.summaryEntries"
                :key="entry.role"
                class="ask-diag-chip"
                :data-role="entry.role"
              >{{ entry.label }} × {{ entry.count }}</span>
            </p>
            <ol
              v-if="view.w47.contextRoles.items.length"
              class="ask-diag-claims"
              data-role="diag-context-role-list"
            >
              <li
                v-for="(item, idx) in view.w47.contextRoles.items"
                :key="'role-' + (item.sourceId || idx)"
                class="ask-diag-claim"
                data-role="diag-context-role"
              >
                <div class="ask-diag-claim-head">
                  <span class="ask-diag-chip" data-role="diag-context-role-source">{{ item.sourceId || '无来源 ID' }}</span>
                  <span class="ask-diag-chip">{{ item.roleLabel }}（{{ item.role || '未标注' }}）</span>
                  <span v-if="item.relation" class="ask-diag-chip">relation={{ item.relation }}</span>
                  <span v-if="item.chars !== null" class="ask-diag-chip">{{ item.chars }} 字</span>
                  <span v-if="item.truncated" class="ask-diag-chip">已截断</span>
                </div>
                <p v-if="item.reasons.length" class="ask-diag-muted">
                  reasons：{{ item.reasons.join('、') }}
                </p>
              </li>
            </ol>
          </div>

          <p class="ask-diag-meta" data-role="diag-evidence-status">
            <strong>现有 evidence_status 分布：</strong>
            <template v-if="view.w47.evidenceStatus.present">
              <span
                v-for="entry in view.w47.evidenceStatus.entries"
                :key="entry.status"
                class="ask-diag-chip"
                :data-status="entry.status"
              >{{ entry.label }} × {{ entry.count }}</span>
            </template>
            <span v-else class="ask-diag-muted">未返回</span>
          </p>
          <p class="ask-diag-muted" data-role="diag-evidence-status-note">{{ view.w47.evidenceStatus.note }}</p>

          <template v-if="view.w47.validClaims.present">
            <p
              v-if="view.w47.validClaims.sourceIds.length"
              class="ask-diag-meta"
              data-role="diag-valid-claim-sources"
            >
              <span>有效 claim 引用来源：</span>
              <span
                v-for="id in view.w47.validClaims.sourceIds"
                :key="'vc' + id"
                class="ask-diag-chip"
              >{{ id }}</span>
              <span v-if="view.w47.validClaims.unknownSourceIds.length" class="ask-diag-muted">
                其中不在候选列表：{{ view.w47.validClaims.unknownSourceIds.join('、') }}
              </span>
            </p>
            <p v-if="!view.w47.validClaims.items.length" class="ask-diag-muted" data-role="diag-valid-claims-empty">
              {{ view.w47.validClaims.emptyText }}
            </p>
            <ol v-else class="ask-diag-claims">
              <li
                v-for="(claim, idx) in view.w47.validClaims.items"
                :key="'valid-' + (claim.claimId || idx)"
                class="ask-diag-claim"
                data-role="diag-valid-claim"
              >
                <div class="ask-diag-claim-head">
                  <strong>{{ claim.claimId || `claim ${idx + 1}` }}</strong>
                  <span v-if="claim.evidenceLevel" class="ask-diag-chip">
                    {{ claim.evidenceLevelLabel }}
                  </span>
                </div>
                <p class="ask-diag-claim-text">
                  {{ claim.text || '未返回 claim 文本' }}
                </p>
              </li>
            </ol>
          </template>
          <p v-else class="ask-diag-muted" data-role="diag-valid-claims-empty">
            {{ view.w47.validClaims.emptyText }}
          </p>

          <ul
            v-if="view.w47.unresolved.items.length"
            class="ask-diag-claims"
            data-role="diag-unresolved-list"
          >
            <li
              v-for="(item, idx) in view.w47.unresolved.items"
              :key="'unresolved-' + idx"
              class="ask-diag-claim"
              data-role="diag-unresolved-item"
              :data-kind="item.kind"
              :data-reason="item.reason"
            >
              <div class="ask-diag-claim-head">
                <span class="ask-diag-chip">{{ item.kindLabel }}（{{ item.kind }}）</span>
                <span class="ask-diag-chip">{{ item.reasonLabel }}</span>
              </div>
              <p class="ask-diag-claim-text">{{ item.value || '未返回内容' }}</p>
            </li>
          </ul>

          <dl
            v-if="view.w47.supplementaryRecall.present"
            class="ask-diag-grid"
            data-role="diag-supplementary-recall-detail"
          >
            <div>
              <dt>attempted</dt>
              <dd>{{ view.w47.supplementaryRecall.attempted ? '是' : '否' }}</dd>
            </div>
            <div>
              <dt>trigger</dt>
              <dd>{{ view.w47.supplementaryRecall.triggerLabel }}（{{ view.w47.supplementaryRecall.trigger || '—' }}）</dd>
            </div>
            <div>
              <dt>before</dt>
              <dd>
                {{ view.w47.supplementaryRecall.before.hits ?? '—' }} 命中 ·
                {{ view.w47.supplementaryRecall.before.contextChars ?? '—' }} 字
                <template v-if="view.w47.supplementaryRecall.before.sourceIds.length">
                  · {{ view.w47.supplementaryRecall.before.sourceIds.join('、') }}
                </template>
              </dd>
            </div>
            <div>
              <dt>after</dt>
              <dd>
                {{ view.w47.supplementaryRecall.after.hits ?? '—' }} 命中 ·
                {{ view.w47.supplementaryRecall.after.contextChars ?? '—' }} 字
                <template v-if="view.w47.supplementaryRecall.after.addedSourceIds.length">
                  · 新增：{{ view.w47.supplementaryRecall.after.addedSourceIds.join('、') }}
                </template>
              </dd>
            </div>
            <div>
              <dt>outcome</dt>
              <dd>{{ view.w47.supplementaryRecall.outcomeLabel }}（{{ view.w47.supplementaryRecall.outcome || '未返回' }}）</dd>
            </div>
            <div>
              <dt>reason</dt>
              <dd>
                {{ view.w47.supplementaryRecall.reason || '无' }}
                <template v-if="view.w47.supplementaryRecall.reasonLabel">（{{ view.w47.supplementaryRecall.reasonLabel }}）</template>
              </dd>
            </div>
          </dl>

          <p class="ask-diag-muted" data-role="diag-w47-note">{{ view.w47.note }}</p>
        </section>

        <section class="ask-diag-sec" aria-label="JSON 与结构化状态" data-role="diag-json">
          <h5 class="ask-diag-h">JSON / 结构化状态</h5>
          <dl class="ask-diag-grid">
            <div>
              <dt>答案状态（answer_status）</dt>
              <dd data-role="diag-answer-status">{{ view.json.answerStatusText }}</dd>
            </div>
            <div>
              <dt>JSON 状态（json_status）</dt>
              <dd data-role="diag-json-status">{{ view.json.jsonStatusText }}</dd>
            </div>
            <div>
              <dt>模型请求次数（request_count）</dt>
              <dd data-role="diag-request-count">{{ view.json.requestCountText }}</dd>
            </div>
            <div>
              <dt>qa_trace_id</dt>
              <dd data-role="diag-qa-trace-id">{{ view.json.qaTraceIdText }}</dd>
            </div>
            <div>
              <dt>旧表格引用校验（verification）</dt>
              <dd data-role="diag-verification">{{ view.json.verificationText }}</dd>
            </div>
          </dl>
          <p class="ask-diag-muted" data-role="diag-json-note">{{ view.json.note }}</p>
        </section>

        <section class="ask-diag-sec" aria-label="错误信息" data-role="diag-errors">
          <h5 class="ask-diag-h">错误信息</h5>
          <p v-if="!view.errors.length" class="ask-diag-muted" data-role="diag-no-errors">
            未报告错误（请求、检索、阶段、工具均无 error）。
          </p>
          <ul v-else class="ask-diag-errors">
            <li v-for="(err, index) in view.errors" :key="index" data-role="diag-error">
              <strong>{{ err.label }}：</strong>{{ err.message }}
            </li>
          </ul>
        </section>

        <details class="ask-diag-sub" data-role="diag-raw">
          <summary>原始诊断 JSON</summary>
          <pre class="ask-diag-pre ask-diag-raw-json">{{ rawJson }}</pre>
        </details>
      </template>
    </div>
  </details>
</template>

<script setup>
import { computed } from 'vue'

import { normalizeDiagnostics, prettyDiagnosticsJson } from '../askDiagnostics'
import { pageLabel } from '../pageLabel'

const props = defineProps({
  /** 一轮问答（`useAgent` turn 或 `/ask` 响应）。 */
  turn: { type: Object, default: () => ({}) },
})

const view = computed(() => normalizeDiagnostics(props.turn))
const rawJson = computed(() => prettyDiagnosticsJson(view.value))
</script>

<style scoped>
.ask-diag {
  margin-top: 6px;
  border: 1px solid var(--line, #e5e7eb);
  border-radius: var(--r-sm, 6px);
  background: var(--surface-2, #fbfcfe);
  font-size: 12px;
  color: var(--ink, #1f2329);
}
.ask-diag-sum {
  cursor: pointer;
  padding: 6px 9px;
  color: var(--muted, #6b7280);
  font-size: 12px;
  user-select: none;
}
.ask-diag-sum:hover,
.ask-diag-sum:focus-visible {
  color: var(--accent, #3d5296);
}
.ask-diag-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 0 9px 9px;
}
.ask-diag-sec {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding-top: 8px;
  border-top: 1px solid var(--line-soft, #f0f2f6);
}
.ask-diag-h {
  margin: 0;
  font-size: 12.5px;
  color: var(--accent-hi, #31437c);
}
.ask-diag-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 5px 10px;
  margin: 0;
}
.ask-diag-grid dt {
  color: var(--muted, #6b7280);
  font-size: 11px;
}
.ask-diag-grid dd {
  margin: 1px 0 0;
  font-size: 12px;
  overflow-wrap: anywhere;
}
.ask-diag-muted {
  margin: 0;
  color: var(--muted, #6b7280);
  font-size: 11.5px;
}
.ask-diag-meta {
  margin: 0;
  color: var(--muted, #6b7280);
  font-size: 11.5px;
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
}
.ask-diag-chip {
  display: inline-flex;
  align-items: center;
  padding: 0 5px;
  margin: 1px 4px 1px 0;
  border-radius: 999px;
  background: var(--surface-3, #f4f6fa);
  color: var(--accent-hi, #31437c);
  font-size: 11px;
  white-space: nowrap;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ask-diag-mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
  overflow-wrap: anywhere;
}
.ask-diag-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 11.5px;
}
.ask-diag-table th,
.ask-diag-table td {
  padding: 3px 5px;
  border-bottom: 1px solid var(--line-soft, #f0f2f6);
  text-align: left;
  vertical-align: top;
  overflow-wrap: anywhere;
}
.ask-diag-table th {
  color: var(--muted, #6b7280);
  font-weight: 600;
  white-space: nowrap;
}
.ask-diag-table tr.bad td {
  color: var(--danger-ink, #a01f1f);
  background: rgba(220, 38, 38, 0.05);
}
.ask-diag-rerank {
  padding: 5px 7px;
  border-radius: var(--r-sm, 6px);
  background: var(--surface-3, #f4f6fa);
  font-size: 11.5px;
  overflow-wrap: anywhere;
}
.ask-diag-cands {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.ask-diag-cand {
  padding: 6px 7px;
  border: 1px solid var(--line-soft, #f0f2f6);
  border-radius: var(--r-sm, 6px);
  background: var(--surface, #fff);
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.ask-diag-cand-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
}
.ask-diag-context {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.ask-diag-label {
  color: var(--muted, #6b7280);
  font-size: 11px;
}
.ask-diag-pre {
  margin: 0;
  padding: 6px 7px;
  max-height: 180px;
  overflow: auto;
  border-radius: var(--r-sm, 6px);
  background: var(--surface-2, #fbfcfe);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
  line-height: 1.5;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.ask-diag-raw-json {
  max-height: 240px;
}
.ask-diag-err {
  margin: 0;
  color: var(--danger-ink, #a01f1f);
  font-size: 11.5px;
  overflow-wrap: anywhere;
}
.ask-diag-errors {
  margin: 0;
  padding-left: 16px;
  display: flex;
  flex-direction: column;
  gap: 3px;
  color: var(--danger-ink, #a01f1f);
  font-size: 11.5px;
  overflow-wrap: anywhere;
}
.ask-diag-sub {
  font-size: 11.5px;
}
.ask-diag-sub summary {
  cursor: pointer;
  color: var(--muted, #6b7280);
}
.ask-diag-claims {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.ask-diag-claim {
  padding: 6px 7px;
  border: 1px solid var(--line-soft, #f0f2f6);
  border-radius: var(--r-sm, 6px);
  background: var(--surface, #fff);
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.ask-diag-claim-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
}
.ask-diag-claim-text {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.claim-support-supported {
  background: rgba(15, 157, 88, 0.12);
  color: var(--ok-ink, #0a6b3d);
}
.claim-support-weak {
  background: rgba(217, 119, 6, 0.12);
  color: var(--warn-ink, #8a5202);
}
.claim-support-unsupported,
.claim-support-missing {
  background: rgba(220, 38, 38, 0.08);
  color: var(--danger-ink, #a01f1f);
}
</style>
