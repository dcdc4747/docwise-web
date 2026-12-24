<template>
  <!-- 阶段1 能力与连接器状态（D5）：如实显示未启用/未配置/未授权/不可用，不把未连接装成已连接 -->
  <div class="st1-services" data-testid="stage1-services">
    <h3 class="st1-services-title">阶段1 能力状态</h3>
    <p v-if="loading" class="st1-services-loading">正在读取服务状态…</p>
    <ul class="st1-services-list">
      <li
        v-for="item in items"
        :key="item.key"
        :class="['st1-service', item.enabled ? 'is-on' : 'is-off']"
        :data-key="item.key"
      >
        <span class="st1-service-name">{{ item.label }}</span>
        <span class="st1-service-state">{{ item.text }}</span>
      </li>
    </ul>
    <p
      v-if="connectorView"
      :class="['st1-connector', 'st1-connector--' + connectorView.tone]"
      :data-state="connectorView.state"
      :data-provider="connectorView.provider"
    >
      Zotero 连接：{{ connectorView.label }}<template v-if="connectorView.hint">（{{ connectorView.hint }}）</template>
    </p>
  </div>
</template>

<script setup>
import { computed, onMounted } from 'vue'

import { connectorStatusView, featureStates } from '../stage1Status'
import {
  loadStage1Status,
  stage1Features,
  stage1Loading,
  zoteroStatus,
} from '../stores/useStage1'

const props = defineProps({
  /** 不传则读 `/api/health.features`（store）。 */
  features: { type: Object, default: null },
  /** 不传则用 store 里的 Zotero 状态；没有就不显示连接行。 */
  connector: { type: Object, default: null },
  loading: { type: Boolean, default: false },
  autoLoad: { type: Boolean, default: true },
})

const features = computed(() => props.features || stage1Features.value || {})
const connector = computed(() => props.connector || zoteroStatus.value || null)
const loading = computed(() => props.loading || stage1Loading.value)
const items = computed(() => featureStates(features.value))
const connectorView = computed(() =>
  connector.value ? connectorStatusView(connector.value) : null,
)

onMounted(() => {
  if (props.autoLoad && !props.features) loadStage1Status()
})
</script>
