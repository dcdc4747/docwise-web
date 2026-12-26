<template>
  <div class="me-view">
    <h1 class="me-title">我的</h1>

    <!-- 顶部用户概览：头像 / 用户名 / 角色 + 三个关键数，一条横向区域占满宽度 -->
    <header class="me-top me-overview">
      <div class="me-ov-user">
        <span class="me-avatar" aria-hidden="true">{{ initial }}</span>
        <div class="me-top-text">
          <div class="me-top-name">{{ me?.display_name || me?.username || '（账号信息未取到）' }}</div>
          <div class="me-top-sub">{{ usernameText }} · {{ roleLabel }}</div>
        </div>
      </div>
      <div class="me-stats">
        <div class="me-stat">
          <span class="me-stat-k">存储占用</span>
          <span class="me-stat-v">{{ storage ? fmtBytes(storage.total_bytes) : '—' }}</span>
        </div>
        <div class="me-stat">
          <span class="me-stat-k">在线设备</span>
          <span class="me-stat-v">{{ sessions.length || sessionsTotal ? sessionsTotal : '—' }}</span>
        </div>
        <div class="me-stat">
          <span class="me-stat-k">模型调用</span>
          <span class="me-stat-v">{{ apiCount }}</span>
        </div>
      </div>
    </header>

    <div class="me-layout">
      <!-- 设置导航：按「账户 / 使用 / 设置」分组；右侧只展示当前选中的模块 -->
      <nav class="me-nav" aria-label="个人中心分区">
        <div v-for="group in NAV_GROUPS" :key="group.title" class="me-nav-group">
          <div class="me-nav-t">{{ group.title }}</div>
          <button
            v-for="sec in group.items"
            :key="sec.id"
            type="button"
            class="me-nav-item"
            :class="{ on: activeSec === sec.id }"
            :aria-current="activeSec === sec.id ? 'true' : undefined"
            @click="jumpTo(sec.id)"
          >
            {{ sec.label }}
          </button>
        </div>
      </nav>

      <div class="me-content">
        <!-- ============================ ① 身份 ============================ -->
        <section v-if="activeSec === 'me-sec-identity'" id="me-sec-identity" class="me-sec">
          <h2 class="me-sec-t">身份</h2>
          <HonestNote v-if="errors.me" :text="errors.me" />
          <div class="me-form-row">
            <label class="me-label" for="me-name">显示名</label>
            <div class="me-control">
              <input id="me-name" v-model="nameDraft" class="me-input" maxlength="64" placeholder="1–64 个字" />
              <button type="button" class="btn primary me-save" :disabled="!nameDirty || saving" @click="saveName">
                保存
              </button>
            </div>
            <span v-if="nameHint" class="me-hint">{{ nameHint }}</span>
          </div>
          <dl class="me-facts">
            <div class="me-fact"><dt>上次登录</dt><dd>{{ lastLoginText }}</dd></div>
            <div class="me-fact"><dt>账号创建</dt><dd>{{ fmtTime(me?.created_at) }}</dd></div>
          </dl>
          <!-- ⭐ 有地基没盖房的那一处：字段在库里，接口还没带出来。缺就如实说，**不编一个时间** -->
          <HonestNote
            v-if="me && !me.last_login_at"
            text="上次登录时间暂未记录——这里不编一个时间。"
          />
        </section>

        <!-- ========================= ② 账号安全 ========================= -->
        <section v-if="activeSec === 'me-sec-security'" id="me-sec-security" class="me-sec">
          <h2 class="me-sec-t">账号安全</h2>

          <div class="me-block">
            <h3 class="me-sub-t">修改密码</h3>
            <div class="me-form-row">
              <label class="me-label" for="me-old">原密码</label>
              <div class="me-control">
                <input id="me-old" v-model="pwd.old" type="password" class="me-input" autocomplete="current-password" />
              </div>
            </div>
            <div class="me-form-row">
              <label class="me-label" for="me-new">新密码</label>
              <div class="me-control">
                <input id="me-new" v-model="pwd.next" type="password" class="me-input" autocomplete="new-password" />
              </div>
              <span class="me-hint">8–128 位</span>
            </div>
            <div class="me-form-row">
              <label class="me-label" for="me-repeat">确认新密码</label>
              <div class="me-control">
                <input id="me-repeat" v-model="pwd.repeat" type="password" class="me-input" autocomplete="new-password" />
                <button type="button" class="btn primary me-pwd" :disabled="!canChangePassword" @click="changePassword">
                  改密码
                </button>
              </div>
              <span v-if="pwdHint" class="me-hint">{{ pwdHint }}</span>
            </div>
            <HonestNote text="改密码不会下线其他设备上的会话。" />
          </div>

          <div class="me-divider" />

          <div class="me-block">
            <h3 class="me-sub-t">登录设备与会话</h3>
            <!-- ⭐ 2026-10-18：会话以前**只增不减**（每登录一次一条、30 天过期），
                 实测一个账号攒到 132 条、页面一屏放不下。后端现在按用户封顶 20 条。
                 ⭐ 2026-12-27：默认只露最近 3 台，其余收进「展开其余 N 台」，不再一屏堆 20 行。 -->
            <p v-if="sessions.length" class="me-line me-sessions-sum">
              共 {{ sessionsTotal }} 台设备在线（30 天内有效登录会话）<template v-if="sessionsTotal > sessions.length"
                >，下面只显示最近 {{ sessions.length }} 台</template
              >。标着<b>本机</b>的那条是<b>你现在用的这个浏览器</b>。
            </p>
            <HonestNote v-if="errors.sessions" :text="errors.sessions" />
            <table v-if="sessions.length" class="me-table me-sessions">
              <thead>
                <tr>
                  <th scope="col">设备</th>
                  <th scope="col">登录时间</th>
                  <th scope="col">最近活动</th>
                  <th scope="col">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="item in visibleSessions" :key="item.id" :class="{ 'me-this': item.current }">
                  <td>
                    <span class="me-dev">{{ deviceName(item.user_agent) }}</span>
                    <span v-if="item.current" class="me-chip-now">本机</span>
                  </td>
                  <td class="me-when">{{ fmtShort(item.created_at) }}</td>
                  <td class="me-when">{{ fmtShort(item.last_seen_at) }}</td>
                  <td>
                    <button
                      type="button"
                      class="btn me-kill"
                      :title="item.current ? '吊销这一条 = 退出当前浏览器登录' : '让那台设备立刻下线'"
                      @click="revoke(item.id)"
                    >
                      {{ item.current ? '退出这台' : '吊销' }}
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
            <button
              v-if="sessions.length > 3"
              type="button"
              class="btn ghost sm me-more me-sessions-more"
              @click="sessionsExpanded = !sessionsExpanded"
            >
              {{ sessionsExpanded ? '收起设备列表' : `展开其余 ${sessions.length - 3} 台` }}
            </button>
            <p v-else-if="!sessions.length && !errors.sessions" class="me-line">暂无记录</p>
          </div>
        </section>

        <!-- ========================= ③ 我的数据 ========================= -->
        <section v-if="activeSec === 'me-sec-data'" id="me-sec-data" class="me-sec">
          <h2 class="me-sec-t">我的数据</h2>
          <HonestNote v-if="errors.storage" :text="errors.storage" />
          <template v-else-if="storage">
            <!-- 环形图看构成 + 右侧文字明细看具体字节数（图与数一起，才不是摆设） -->
            <div class="me-chart me-storage-chart">
              <svg class="me-donut" viewBox="0 0 120 120" role="img" aria-label="存储占用构成">
                <circle cx="60" cy="60" r="46" fill="none" stroke="#F0EFEC" stroke-width="14" />
                <circle
                  v-for="seg in donutSegments"
                  :key="seg.key"
                  cx="60"
                  cy="60"
                  r="46"
                  fill="none"
                  :stroke="seg.color"
                  stroke-width="14"
                  :stroke-dasharray="seg.dash"
                  :stroke-dashoffset="seg.offset"
                  transform="rotate(-90 60 60)"
                />
                <text x="60" y="57" text-anchor="middle" class="me-donut-total">{{ fmtBytes(storage.total_bytes) }}</text>
                <text x="60" y="73" text-anchor="middle" class="me-donut-sub">已占用</text>
              </svg>
              <!-- ⭐ 条形图**必须带文字明细**：只有色块等于什么都没说 -->
              <ul class="me-kinds">
                <li v-for="row in kindRows" :key="row.key" class="me-kind">
                  <span class="me-kind-dot" :style="{ background: DONUT_COLORS[row.key] }" aria-hidden="true"></span>
                  <span class="me-kind-name">{{ row.label }}</span>
                  <span class="me-kind-bar" aria-hidden="true">
                    <span class="me-kind-fill" :style="{ width: `${row.percent}%`, background: DONUT_COLORS[row.key] }"></span>
                  </span>
                  <span class="me-kind-num">{{ row.text }}</span>
                </li>
              </ul>
            </div>
            <p class="me-line">数据保存在本机数据目录</p>
          </template>
          <div class="me-ops">
            <button type="button" class="btn primary me-export" @click="download('/api/me/export?format=zip', 'docwise-export.zip')">
              一键导出全部数据（zip）
            </button>
            <button type="button" class="btn me-export-md" @click="download('/api/me/export?format=md', 'docwise-export.md')">
              导出为 Markdown
            </button>
            <span v-if="downloadHint" class="me-hint">{{ downloadHint }}</span>
          </div>
        </section>

        <!-- ======================= ④ AI 使用台账 ======================= -->
        <section v-if="activeSec === 'me-sec-ledger'" id="me-sec-ledger" class="me-sec">
          <h2 class="me-sec-t">AI 使用台账</h2>
          <HonestNote v-if="errors.ledger" :text="errors.ledger" />
          <template v-else-if="aiLedger.length">
            <!-- 图表：各环节调用次数 + 本地 / 模型 API 占比；明细表默认只露最近 5 条 -->
            <div class="me-chart me-ledger-chart">
              <div class="me-chart-head">
                <span class="me-chart-t">各环节调用次数</span>
                <span class="me-chart-legend">
                  <span class="me-legend-item"><i class="me-legend-dot local"></i>本地处理 {{ localCount }}</span>
                  <span class="me-legend-item"><i class="me-legend-dot api"></i>模型 API {{ apiCount }}</span>
                </span>
              </div>
              <div class="me-bars">
                <div v-for="row in stageRows" :key="row.label" class="me-bar-row">
                  <span class="me-bar-label">{{ row.label }}</span>
                  <span class="me-bar-track"><i :style="{ width: `${row.width}%` }"></i></span>
                  <span class="me-bar-num">{{ row.count }}</span>
                </div>
              </div>
            </div>
            <table class="me-table me-ledger">
              <thead>
                <tr>
                  <th scope="col">环节</th>
                  <th scope="col">走了什么</th>
                  <th scope="col">工具</th>
                  <th scope="col">产出</th>
                  <th scope="col">时间</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in visibleLedger" :key="row.id">
                  <td>{{ stageText(row.stage) }}</td>
                  <td>
                    <span class="me-flow" :class="row.actor === 'api' ? 'is-api' : 'is-local'">{{ actorText(row.actor) }}</span>
                  </td>
                  <td>{{ toolText(row.tool) }}</td>
                  <td>{{ summaryText(row) }}</td>
                  <td>{{ fmtTime(row.created_at) }}</td>
                </tr>
              </tbody>
            </table>
            <button
              v-if="aiLedger.length > 5"
              type="button"
              class="btn ghost sm me-more me-ledger-more"
              @click="ledgerExpanded = !ledgerExpanded"
            >
              {{ ledgerExpanded ? '收起台账明细' : `展开全部 ${aiLedger.length} 条` }}
            </button>
          </template>
          <p v-else class="me-line">暂无记录</p>
          <div class="me-ops">
            <button type="button" class="btn me-ledger-csv" @click="download('/api/me/ledger?format=csv', 'docwise-ledger.csv')">
              导出 CSV
            </button>
            <button type="button" class="btn me-ledger-md" @click="download('/api/me/ledger?format=md', 'docwise-ledger.md')">
              导出 Markdown
            </button>
          </div>
          <!-- ⭐ 诚实档：'哪些块被人改过' 依赖块编辑事件（M2 布点之后才有数据）→ 现在就是没有 -->
          <HonestNote text="暂无人改记录" />
          <HonestNote text="服务自持；翻译、OCR、导读与问答会调用云端模型。" />
        </section>

        <!-- ========================== ⑤ 偏好 ========================== -->
        <section v-if="activeSec === 'me-sec-prefs'" id="me-sec-prefs" class="me-sec">
          <h2 class="me-sec-t">偏好</h2>
          <div class="me-form-row">
            <label class="me-label" for="me-view-def">默认读法</label>
            <div class="me-control">
              <select id="me-view-def" v-model="prefs.defaultView" class="me-input">
                <option v-for="item in VIEW_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </div>
          </div>
          <div class="me-form-row">
            <label class="me-label" for="me-fs">阅读字号</label>
            <div class="me-control">
              <select id="me-fs" v-model="prefs.readingSize" class="me-input">
                <option v-for="item in SIZE_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </div>
          </div>
          <label class="me-check">
            <input v-model="prefs.reducedMotion" type="checkbox" />
            动效跟随系统（系统开启“减少动态效果”时关闭动画）
          </label>
          <HonestNote text="偏好跟着账号走；本机留一份缓存，断网时照旧生效。" />
          <HonestNote v-if="prefsError" class="me-prefs-sync" :text="prefsError" />
          <!-- 阶段1 能力与连接器状态（D5）：如实显示未启用/未配置/未授权/不可用 -->
          <Stage1ServiceStatus />
        </section>

        <!-- ============================ ⑥ 管理 ============================ -->
        <section v-if="activeSec === 'me-sec-manage'" id="me-sec-manage" class="me-sec">
          <h2 class="me-sec-t">管理</h2>
          <div v-if="isAdmin" class="me-form-row">
            <span class="me-label">管理后台</span>
            <div class="me-control">
              <a class="btn me-admin-link" href="#/admin">打开管理后台（仅管理员可见）</a>
            </div>
          </div>
          <p v-else class="me-line">当前账号不是管理员，管理入口不显示。</p>

          <div class="me-divider" />

          <div class="me-danger">
            <h3 class="me-sub-t">删除账号与全部数据</h3>
            <!-- 危险区三件套之一：**说清不可恢复** -->
            <p class="me-danger-text">
              这会删除你的账号、全部文献与产物、素材卡、草稿、引用与台账记录，
              <strong>且无法恢复</strong>。
            </p>
            <!-- 三件套之二：**引导先导出** -->
            <div class="me-ops">
              <button type="button" class="btn me-export-first" @click="download('/api/me/export?format=zip', 'docwise-export.zip')">
                先导出全部数据
              </button>
            </div>
            <!-- 三件套之三：**二次确认**（勾选 + 亲手打一遍用户名，缺一个都不给点） -->
            <label class="me-check">
              <input v-model="confirm.ack" type="checkbox" />
              我明白：删除后无法恢复
            </label>
            <div class="me-form-row">
              <label class="me-label" for="me-confirm-name">输入用户名确认</label>
              <div class="me-control">
                <input id="me-confirm-name" v-model="confirm.name" class="me-input" :placeholder="usernameText" />
                <button type="button" class="btn me-delete" :disabled="!canDelete" @click="deleteAccount">
                  删除账号与全部数据
                </button>
              </div>
            </div>
            <span v-if="deleteHint" class="me-hint">{{ deleteHint }}</span>
          </div>

          <!-- 退出登录：整页唯一一个"把人送出去"的按钮，放在这一区**所有内容之后** -->
          <div class="me-form-row me-logout-row">
            <span class="me-label">账号</span>
            <div class="me-control">
              <button type="button" class="btn me-logout" @click="logoutNow">退出登录</button>
              <span class="me-hint">退出后回到登录页；数据都在服务端，下次登录还在。</span>
            </div>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * 个人中心（整页，issue #112 / 任务卡：卡④）。
 *
 * 六个区块：**身份 · 账号安全 · 我的数据 · AI 使用台账 · 偏好 · 管理**。
 * ⚠️ 本页**自己不加路由**（`#/me` 由外壳负责人挂），也不改 `App.vue` / 别人的 `style.css` 段。
 *
 * 四条纪律（都是这个项目里已经吃过亏的地方）：
 * ① **能取到的取，取不到就说**：四个 `me/*` 请求各自 `try/catch`，
 *    某一块挂了**只让那一块显示原因**，不许整页白屏、也不许拿假数据顶上；
 * ② ⭐ **不编时间、不编数**：`last_login_at` 现在还没带出来（契约 N30）就写"暂未记录"，
 *    **不拿 `created_at` 冒充"上次登录"**；
 * ③ ⭐ **危险区三件套一个都不能少**：说清不可恢复 + 引导先导出 + 二次确认（勾选 **且** 手打用户名）；
 * ④ ⭐ **退出登录只有一个入口**，放在「管理」区**所有内容之后**：点完立刻回未登录态，
 *    清理动作交给外壳的 `onLogout`（清令牌、清任务、清草稿），本页不自己造一套；
 * ⑤ **口径照全站红线**：`actor` 那一列是"数据流向"的机器证据 —— 说"服务自持 + 文献存本地"，
 *    **不说"数据不出本机"**（外文翻译 / 扫描件逐段翻译 / 导读 / 问答四处仍调云端模型 API）。
 *
 * ⚠️ 2026-11-17：这一区的**标题**只叫「管理」（原来的"管理 · 危险区"里那半截去掉了），
 *    但**里面的东西一件没动**：管理后台入口 + 危险区三件套照旧，退出登录加在它们下面。
 */
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'

import { apiJson, authFetch, clearToken } from '../auth'
import { navigate } from '../router'
import { humanizeError } from '../userError'
import { actorText, stageText, summaryText, toolText } from '../ledgerText'
import HonestNote from '../components/HonestNote.vue'
import Stage1ServiceStatus from '../components/Stage1ServiceStatus.vue'
import { loadPrefs, prefsError, readLocalPrefs, savePrefs } from '../stores/usePrefs'

/** 退出登录由外壳收口（`App.vue` 的 `onLogout`）：本页只负责"按一下"。 */
const emit = defineEmits(['logout'])

// ---------------------------------------------------------------- 设置导航（按账户 / 使用 / 设置分组）
/**
 * 六个设置模块只在这张表里写一遍：导航文案、分组、目标 id 都从它来。
 * ⭐ 2026-12-27：从"一页滚动 + 滚动监听"改成"点哪一项，右侧只显示哪一项"——
 * 解决选中「账号安全」却先看到「身份」内容的问题，也避免右侧堆一长串模块。
 */
const NAV_GROUPS = [
  {
    title: '账户',
    items: [
      { id: 'me-sec-identity', label: '身份' },
      { id: 'me-sec-security', label: '账号安全' },
    ],
  },
  {
    title: '使用',
    items: [
      { id: 'me-sec-data', label: '我的数据' },
      { id: 'me-sec-ledger', label: 'AI 使用台账' },
    ],
  },
  {
    title: '设置',
    items: [
      { id: 'me-sec-prefs', label: '偏好' },
      { id: 'me-sec-manage', label: '管理' },
    ],
  },
]
const SECTIONS = NAV_GROUPS.flatMap((group) => group.items)
const activeSec = ref(SECTIONS[0].id)

/** 切模块：右侧立刻只留这一个模块，并把页面滚回顶部（不保留上一个模块的滚动位置）。 */
function jumpTo(id) {
  activeSec.value = id
  nextTick(() => {
    if (typeof window !== 'undefined' && typeof window.scrollTo === 'function') {
      window.scrollTo({ top: 0, behavior: 'smooth' })
    }
  })
}

// ---------------------------------------------------------------- 取数
const me = ref(null)
const storage = ref(null)
/** 设备名：把 User-Agent 归成看得懂的名字（不把 curl/8.23.0、node 这类原始 UA 甩给用户）。 */
function deviceName(ua) {
  const raw = String(ua || '').trim()
  if (!raw) return '未知设备'
  const pick = (re) => (re.test(raw) ? true : false)
  if (pick(/Edg/i)) return 'Edge 浏览器'
  if (pick(/Chrome/i)) return 'Chrome 浏览器'
  if (pick(/Firefox/i)) return 'Firefox 浏览器'
  if (pick(/Safari/i)) return 'Safari 浏览器'
  if (pick(/curl|node|python|postgres|go-http/i)) return '其他客户端'
  return '浏览器设备'
}

const sessions = ref([])
/** 还能用的会话一共几台（`items` 只有最近 20 条） */
const sessionsTotal = ref(0)
const ledger = ref([])
const errors = reactive({ me: '', storage: '', sessions: '', ledger: '' })

// 长列表默认收起：设备只露最近 3 台、台账只露最近 5 条，其余按需展开
const sessionsExpanded = ref(false)
const visibleSessions = computed(() =>
  sessionsExpanded.value ? sessions.value : sessions.value.slice(0, 3),
)
const ledgerExpanded = ref(false)
/** AI 使用台账里不展示「阅读记录」（那是阅读位置埋点，不是 AI 调用），免得刷屏 */
const aiLedger = computed(() => ledger.value.filter((row) => row && row.stage !== 'exposure'))
const visibleLedger = computed(() =>
  ledgerExpanded.value ? aiLedger.value : aiLedger.value.slice(0, 5),
)

/** 每一块单独收错误：一块挂了不影响别的块，也不许把整页变成白屏。 */
async function loadBlock(key, path, apply) {
  try {
    const data = await apiJson(path)
    apply(data)
    errors[key] = ''
  } catch (error) {
    errors[key] = `${BLOCK_TITLE[key]}暂时取不到（${error.message}）—— 这一块先空着，不拿假数据顶。`
  }
}

const BLOCK_TITLE = {
  me: '身份',
  storage: '我的数据',
  sessions: '登录设备与会话',
  ledger: 'AI 使用台账',
}

async function load() {
  await Promise.all([
    loadBlock('me', '/api/auth/me', (data) => {
      me.value = data
      nameDraft.value = data?.display_name ?? ''
    }),
    loadBlock('storage', '/api/me/storage', (data) => {
      storage.value = data
    }),
    loadBlock('sessions', '/api/me/sessions', (data) => {
      sessions.value = Array.isArray(data?.items) ? data.items : []
      // `total` 是"还能用的会话一共几台"（列表只回最近 20 条）；旧后端没这个字段时退回条数
      sessionsTotal.value = Number.isFinite(data?.total) ? data.total : sessions.value.length
    }),
    loadBlock('ledger', '/api/me/ledger', (data) => {
      ledger.value = Array.isArray(data?.items) ? data.items : []
    }),
    // ⭐ 偏好单独走一条：它不是"取回来显示"就完了，还要**反写本机缓存**
    //    （阅读页同步读缓存），失败也只影响这一块（`prefsError` 自己会说）
    syncPrefs(),
  ])
}

onMounted(load)

// ---------------------------------------------------------------- ① 身份
const nameDraft = ref('')
const saving = ref(false)
const nameHint = ref('')

const usernameText = computed(() => me.value?.username || '—')
const roleLabel = computed(() => (me.value?.role === 'admin' ? '管理员' : me.value?.role ? '普通用户' : '—'))
const initial = computed(() => {
  const source = me.value?.display_name || me.value?.username || '?'
  return String(source).trim().slice(0, 1).toUpperCase()
})
const isAdmin = computed(() => me.value?.role === 'admin')
const lastLoginText = computed(() => (me.value?.last_login_at ? fmtTime(me.value.last_login_at) : '暂未记录'))
const nameDirty = computed(() => nameDraft.value.trim() !== (me.value?.display_name ?? ''))

async function saveName() {
  const next = nameDraft.value.trim()
  if (!next) {
    nameHint.value = '显示名不能是空的（1–64 个字）'
    return
  }
  saving.value = true
  nameHint.value = ''
  try {
    const updated = await apiJson('/api/me', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ display_name: next }),
    })
    me.value = { ...me.value, ...updated }
    nameDraft.value = me.value.display_name ?? next
    nameHint.value = '已保存'
  } catch (error) {
    nameHint.value = `没保存成功（${error.message}）`
  } finally {
    saving.value = false
  }
}

// ---------------------------------------------------------------- ② 账号安全
const pwd = reactive({ old: '', next: '', repeat: '' })
const pwdHint = ref('')

const canChangePassword = computed(
  () => pwd.old.length > 0 && pwd.next.length >= 8 && pwd.next === pwd.repeat,
)

async function changePassword() {
  pwdHint.value = ''
  try {
    await apiJson('/api/auth/password', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ old_password: pwd.old, new_password: pwd.next }),
    })
    pwdHint.value = '密码已更新（其他设备上的会话仍然有效）'
    pwd.old = ''
    pwd.next = ''
    pwd.repeat = ''
  } catch (error) {
    pwdHint.value = `没改成（${error.message}）`
  }
}

async function revoke(id) {
  try {
    await apiJson(`/api/me/sessions/${id}`, { method: 'DELETE' })
    const before = sessions.value.length
    sessions.value = sessions.value.filter((item) => item.id !== id)
    // W4 / F-13：吊销成功后总数跟着减（以前只减列表、不减总数，出现「共 3 台、表里 2 行」）
    if (sessions.value.length < before) {
      sessionsTotal.value = Math.max(sessions.value.length, sessionsTotal.value - 1)
    }
  } catch (error) {
    errors.sessions = `吊销失败（${error.message}）`
  }
}

/** 会话空态的出口：去读懂开工页。 */
function goReadHome() {
  navigate('readHome')
}

// ---------------------------------------------------------------- ③ 我的数据
const KIND_LABELS = {
  uploads: '上传的原始文献',
  outputs: '产物（译稿 / 导出）',
  backups: '数据库备份',
  db: '数据库本体',
}

/** 存储环形图配色：同一紫色系由深到浅 + 一个暖灰，色盲也能靠明度分辨。 */
const DONUT_COLORS = {
  uploads: '#8B83C9',
  outputs: '#B7B0E0',
  backups: '#DCD7F2',
  db: '#D8D2C4',
}

const kindRows = computed(() => {
  const by = storage.value?.by_kind || {}
  const total = Math.max(1, Number(storage.value?.total_bytes) || 0)
  return Object.entries(KIND_LABELS).map(([key, label]) => {
    const bytes = Number(by[key]) || 0
    return { key, label, text: fmtBytes(bytes), percent: Math.round((bytes / total) * 100) }
  })
})

/** 环形图各段：用 stroke-dasharray / dashoffset 画（不引图表库，纯 SVG）。 */
const donutSegments = computed(() => {
  const by = storage.value?.by_kind || {}
  const total = Object.entries(KIND_LABELS).reduce((sum, [key]) => sum + (Number(by[key]) || 0), 0)
  if (!total) return []
  const circumference = 2 * Math.PI * 46
  let offset = 0
  return Object.entries(KIND_LABELS).map(([key]) => {
    const value = Number(by[key]) || 0
    const frac = value / total
    const len = frac * circumference
    const seg = {
      key,
      color: DONUT_COLORS[key] || '#8B83C9',
      dash: `${len.toFixed(2)} ${(circumference - len).toFixed(2)}`,
      offset: (-offset * circumference).toFixed(2),
    }
    offset += frac
    return seg
  })
})

const downloadHint = ref('')

/** 导出 / 备份下载：请求带令牌 → 落成 Blob → 触发一次浏览器下载（`<a>` 带不了请求头）。 */
async function download(path, filename) {
  downloadHint.value = ''
  try {
    const response = await authFetch(path)
    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      throw Object.assign(new Error('download'), { status: response.status, detail: body.detail })
    }
    const blob = await response.blob()
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = filename
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(url)
    downloadHint.value = `已开始下载 ${filename}`
  } catch (error) {
    downloadHint.value = `导出失败（${humanizeError(error, '请稍后重试')}）`
  }
}

// ---------------------------------------------------------------- ④ 台账
// ⚠️ 环节与流向的文案映射**不在本文件**：`ledgerText.js` 是全站唯一一份，
// 「处理过程」一屏（`ProcessView.vue`）读的是**同一张表**，两边必须一个说法。

/** 各环节调用次数（台账图表用）：按次数从多到少排。 */
const stageRows = computed(() => {
  const counts = new Map()
  for (const row of aiLedger.value) {
    const label = stageText(row.stage) || '其他'
    counts.set(label, (counts.get(label) || 0) + 1)
  }
  const rows = [...counts.entries()].map(([label, count]) => ({ label, count }))
  const max = Math.max(1, ...rows.map((row) => row.count))
  return rows
    .sort((a, b) => b.count - a.count)
    .map((row) => ({ ...row, width: Math.round((row.count / max) * 100) }))
})
const apiCount = computed(() => aiLedger.value.filter((row) => row.actor === 'api').length)
const localCount = computed(() => aiLedger.value.length - apiCount.value)

// ---------------------------------------------------------------- ⑤ 偏好
/**
 * ⚠️ 只有四个值对得上阅读区的模式：`blocks`（段落精读）/ `mono` / `dual`。
 * 早先那个 `pdf`（原版）**已经去掉了** —— v2 的阅读区没有"原版 iframe"这个模式了
 * （PDF 走 `mono` / `dual` 两档，见 `stores/useReader.js` 的 `docModeOptions`），
 * 留着它等于给用户一个**选了不生效**的选项。外壳消费这一项时按同名映射，不认识的回落段落精读。
 */
const VIEW_OPTIONS = [
  { value: 'blocks', label: '段落精读' },
  { value: 'mono', label: '纯中文' },
  { value: 'dual', label: '双语对照' },
]

const SIZE_OPTIONS = [
  { value: 'small', label: '小' },
  { value: 'normal', label: '标准' },
  { value: 'large', label: '大' },
]

/**
 * 偏好（N40/N41）：**服务端权威、本机 `localStorage` 只是缓存**。
 *
 * 两个方向都要走通：
 * - 进来时先按缓存铺（阅读页要**同步**读，等不了网络），再跟服务端对一次（`loadPrefs`）；
 * - 改了以后**先落缓存再推服务端**（`savePrefs`），推失败如实报一句（换设备带不上）。
 *
 * ⚠️ `prefsSyncing` 是必须的：`Object.assign` 回填服务端那份时 watcher 会响一次，
 * 不挡住就会立刻把刚取回来的东西又 PUT 一遍（多余请求，而且容易与迁移那条路打架）。
 */
const prefs = reactive(readLocalPrefs())
let prefsSyncing = false

watch(
  prefs,
  (value) => {
    if (prefsSyncing) return
    savePrefs({ ...value })
  },
  { deep: true },
)

async function syncPrefs() {
  prefsSyncing = true
  await loadPrefs()
  Object.assign(prefs, readLocalPrefs())
  await nextTick()
  prefsSyncing = false
}

// ---------------------------------------------------------------- ⑥ 管理 · 危险区
const confirm = reactive({ ack: false, name: '' })
const deleting = ref(false)
const deleteHint = ref('')

const canDelete = computed(
  () => confirm.ack && Boolean(me.value?.username) && confirm.name.trim() === me.value.username && !deleting.value,
)

async function deleteAccount() {
  deleting.value = true
  deleteHint.value = ''
  try {
    await apiJson('/api/me', { method: 'DELETE' })
    clearToken()
    deleteHint.value = '账号已删除，本机令牌已清除 —— 刷新后会回到登录页。'
    me.value = null
    sessions.value = []
    ledger.value = []
    storage.value = null
  } catch (error) {
    deleteHint.value = `没删成功（${error.message}）`
  } finally {
    deleting.value = false
  }
}

// ---------------------------------------------------------------- ⑥ 管理 · 退出登录
/**
 * 退出登录：**只发事件**，不在这里自己造一套清理。
 *
 * 为什么：令牌、任务列表、当前文献、草稿、进度推送都归外壳（`App.vue` 的 `onLogout`）管；
 * 两处各清一半最容易留下"看着已退出、点两下又进来了"的脏状态。
 */
function logoutNow() {
  emit('logout')
}

// ---------------------------------------------------------------- 格式化
function fmtTime(value) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

/**
 * 会话表里的时间：**一行放得下**。
 *
 * ⚠️ 用 `fmtTime` 会在 100px 宽的列里折成两行（"2026/10/18" + "00:03"），
 * 四列都折 → 整张表挤到溢出卡片（用户截图里就是这样）。
 * 会话只关心"哪台、什么时候"，**当年不写年份**（跨年时日期本身看得出来）。
 */
function fmtShort(value) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  const pad = (n) => String(n).padStart(2, '0')
  // ⚠️ 不写年份：会话最长 30 天就走完，年份是噪音；而 14 个字的宽度在 5 列布局里会溢出撞到下一列。
  return `${pad(date.getMonth() + 1)}/${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function fmtBytes(value) {
  const size = Number(value)
  if (!Number.isFinite(size)) return '—'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let rest = size
  let index = 0
  while (rest >= 1024 && index < units.length - 1) {
    rest /= 1024
    index += 1
  }
  return `${index === 0 ? rest : rest.toFixed(1)} ${units[index]}`
}
</script>
