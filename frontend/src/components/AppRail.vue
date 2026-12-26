<script setup>
/**
 * 左栏骨架（形态 v2 §1.2「两段式」+ §1.2b「260 ⇄ 58」）。
 *
 * **两段式的理由是这一条**：「做什么」（动词）和「有什么」（资产）是两种不同的东西，
 * 不能用同一套导航表达 —— 上段是三个模块入口，下段是知识库入口。
 * （形态 v2 §1.2 原话；AFFiNE 只有动作、Zotero 只有资产，我们两个都要。）
 *
 * ⚠️ **这个组件是"哑"的**：不 import 任何 store、不读 `location.hash`、不认识数据。
 * - 收起态与当前选中项由外壳经 props 交进来（`railMin` / `activeNav`）；
 * - 点哪里由外壳处理（`@select` / `@toggle`）。
 * 这么切的两个理由：① 契约 §0.5 把 `App.vue` 与 `router.js` 定为共享接口面，
 * **地址只在 `router.js` 里被读写**，组件自己碰 `location.hash` 就是结构退化；
 * ② 页面里的导航项与路由的对应关系会随 M1–M3 变，那属于外壳的知识，不属于左栏的形状。
 *
 * ⚠️ **计数徽章本期一律不显示**（R4 卡接口契约：计数先写死/写空，真数据在 M1 的 N8/D4）。
 * **不写假数字**——所以这里连 `0` 都不印，等真数据来了再补。
 *
 * ⚠️ **tooltip 用 CSS 实现，不用原生 `title`**（R1 明确要求：`title` 延迟不可控，
 * 演示视频里来不及出现）。名字走 `data-tip` 属性，样式在 `style.css` 的 `[M0]` 段，
 * 且 `:hover` 与 `:focus-visible` 两条都要能触发（§7.6 第 5 条：键盘用户也要看得到）。
 */

import Icon from './Icon.vue'

defineProps({
  /** 收起态（58px 图标态）。由外壳交给 `useUi` 的 `railMin` 决定。 */
  railMin: { type: Boolean, default: false },
  /** 当前选中的导航项 key（`read` / `write` / `check` / `library` / …）。 */
  activeNav: { type: String, default: 'read' },
})

defineEmits(['toggle', 'select'])

/**
 * 上段：三个模块入口（动词）。
 * `tip` 是收起态 tooltip 的全文 —— 展开态看得到名字，收起了才需要它说清"点了会怎样"。
 */
const ACTIONS = [
  { key: 'read', label: '读懂', tip: '读懂', icon: 'book' },
  { key: 'write', label: '写作', tip: '写作', icon: 'pen' },
  { key: 'check', label: '校对', tip: '校对', icon: 'check-search' },
]

/**
 * 中段：文献库（名词 · 我有什么 / 我读过什么）。
 *
 * ⭐ 2026-10-17 知识库重构，两处改动：
 * - **「草稿」「引用」从这一组拿掉**：它们是**写作资产**，入口在「写作」页里
 *   （草稿在左上角下拉、引文在「引用」页签）。放在这里点了只能弹一句"还没做"，
 *   那是全站最伤的一种体验——**能力不在，就别给入口**。
 * - **新增「未归类」**：没进任何集合的文献（N8 的 `unfiled`），Zotero 的 Unfiled Items 同一件事。
 *
 * ⭐ 2026-12-27：原来一坨「历史记录」下塞 7 项（全部/集合/标签/待读/未归类/素材/回收站），
 * 名词、视图、工具混在一起分不清。现在按"找文献 / 整理 / 素材与回收"分三组：
 * - 文献：全部文献 / 待读 / 未归类（按阅读状态找）
 * - 整理：集合 / 标签（归类方式）
 * - 素材与回收：素材 / 回收站
 *
 * ⚠️ 「待读」是**智能集合**（已保存的搜索），不是手建的集合 —— 形态 §4.1 第 2 条。
 */
const LIBRARY_GROUPS = [
  {
    title: '文献',
    items: [
      { key: 'lib-all', label: '全部文献', tip: '全部文献', icon: 'layers' },
      { key: 'lib-todo', label: '待读', tip: '待读', icon: 'filter' },
      { key: 'lib-unfiled', label: '未归类', tip: '未归类', icon: 'filter' },
    ],
  },
  {
    title: '整理',
    items: [
      { key: 'lib-collections', label: '集合', tip: '集合', icon: 'folder' },
      { key: 'lib-tags', label: '标签', tip: '标签', icon: 'tag' },
    ],
  },
  {
    title: '素材与回收',
    items: [
      { key: 'lib-materials', label: '素材', tip: '素材', icon: 'bookmark' },
      // 回收站（2026-10-18）：删除先落这里，不是直接没了
      { key: 'lib-trash', label: '回收站', tip: '回收站', icon: 'trash' },
    ],
  },
]

/** 底部两条（形态 v2 §1.2 布局图里在分隔线下面、账号区上面）。 */
const FOOT_ITEMS = [
  { key: 'memory', label: '记忆', tip: '记忆', icon: 'gear' },
  { key: 'process', label: '处理过程', tip: '处理过程', icon: 'listcheck' },
]
</script>

<template>
  <!-- `.rail-main` 是纵向 flex：上面的导航区可滚，底部账号区固定在可视区底部，
       矮屏（笔记本演示）也能看到「记忆 / 处理过程 / 账号」 -->
  <div class="rail-main">
    <div class="rail-scroll">
    <!-- 顶栏（品牌 + 收起按钮）：不是 <header>，左栏本来就是一个 <aside> -->
    <div class="rail-head">
      <div class="rail-brand">
        docwise
      </div>
      <button
        class="rail-toggle"
        type="button"
        :aria-label="railMin ? '展开左栏（Ctrl+B）' : '收起左栏（Ctrl+B）'"
        :title="railMin ? '展开左栏（Ctrl+B）' : '收起左栏（Ctrl+B）'"
        @click="$emit('toggle')"
      >
        <Icon :name="railMin ? 'chev-double-right' : 'chev-double-left'" class="sm" />
      </button>
    </div>

    <!-- 上段：做什么（动词） -->
    <div class="rail-sec">
      <div class="rail-sec-t">做什么</div>
      <button
        v-for="item in ACTIONS"
        :key="item.key"
        type="button"
        class="rail-item"
        :class="{ on: activeNav === item.key }"
        :data-tip="item.tip"
        @click="$emit('select', item.key)"
      >
        <Icon :name="item.icon" />
        <span class="rail-lbl">{{ item.label }}</span>
      </button>
    </div>

    <!-- 中段：文献库（按"找文献 / 整理 / 素材与回收"分组，组标题在收起态自动隐藏） -->
    <div v-for="group in LIBRARY_GROUPS" :key="group.title" class="rail-sec rail-sub">
      <div class="rail-sec-t">{{ group.title }}</div>
      <button
        v-for="item in group.items"
        :key="item.key"
        type="button"
        class="rail-item"
        :class="{ on: activeNav === item.key }"
        :data-tip="item.tip"
        @click="$emit('select', item.key)"
      >
        <Icon :name="item.icon" />
        <span class="rail-lbl">{{ item.label }}</span>
      </button>
    </div>

    </div>

    <div class="rail-foot">
      <div class="rail-div" />
      <button
        v-for="item in FOOT_ITEMS"
        :key="item.key"
        type="button"
        class="rail-item"
        :class="{ on: activeNav === item.key }"
        :data-tip="item.tip"
        @click="$emit('select', item.key)"
      >
        <Icon :name="item.icon" />
        <span class="rail-lbl">{{ item.label }}</span>
      </button>

      <!-- 「本地优先 · 服务自持」是**状态文字，不可点**（R7 判据⑤：与账号区视觉可分）。
           ⚠️ 口径：不能说"数据不出本机"——外文翻译 / 扫描件逐段翻译 / 导读问答三处仍调云端模型 API。 -->
      <div class="rail-sw">
        <Icon name="lock" class="sm" />
        <span class="rail-lbl">本地优先 · 服务自持</span>
      </div>

      <!-- ⭐ 账号区（R7 的 `RailAccount.vue` 就挂在这里）。
           本卡（R4）**只留位置、不建组件**——账号区要读 `GET /api/auth/me` 并处理 `#/me` 高亮，
           那是 R7 的范围；这里先把"位置在最低处、与上面两条同宽"这个形状定住，
           这样 R7 只改自己那一个文件，不碰 `App.vue`。 -->
      <slot name="account" />
    </div>
  </div>
</template>

<style scoped>
/* 左栏 · 视觉升级（对话4/4）：只改呈现，不改两段式结构、收起态与选中逻辑。
   侧栏底色落在 App.vue 的 <aside class="rail"> 上，用 :global 只覆盖底色/描边/文字色；
   展开/收起宽度与 padding 仍由全局规则控制。 */
:global(.dw .dw-layout > aside.rail) {
  background: #F0EFEC;
  color: #34343D;
  border-right: 1px solid #E7E5E1;
}

.rail-main {
  --ax-bg: #F0EFEC;
  --ax-surface: #FFFFFF;
  --ax-accent: #8B83C9;
  --ax-accent-ink: #5E569E;
  --ax-accent-soft: #EEEBFA;
  --ax-accent-line: #D6CFF1;
  --ax-ink: #34343D;
  --ax-ink-2: #777782;
  --ax-line: #E7E5E1;
  --ax-line-soft: #E4E1DB;

  color: var(--ax-ink);
  scrollbar-color: #D8D4CE transparent;
}

.rail-main .rail-head {
  gap: 8px;
  padding: 4px 4px 12px;
}
.rail-main .rail-brand {
  color: var(--ax-ink);
  font-size: 17px;
  font-weight: 700;
  letter-spacing: -0.01em;
  line-height: 1.25;
}
.rail-main .rail-brand span {
  margin-top: 2px;
  color: var(--ax-ink-2);
  font-size: 12px;
  font-weight: 400;
  letter-spacing: 0;
}
.rail-main .rail-toggle {
  width: 28px;
  height: 28px;
  border: 1px solid var(--ax-line);
  border-radius: 10px;
  background: var(--ax-surface);
  color: var(--ax-ink-2);
  transition: background-color 120ms ease, border-color 120ms ease, color 120ms ease;
}
.rail-main .rail-toggle:hover {
  color: var(--ax-accent-ink);
  border-color: var(--ax-accent-line);
  background: var(--ax-accent-soft);
}
.rail-main .rail-toggle:focus-visible,
.rail-main .rail-item:focus-visible,
.rail-main :deep(.rail-account:focus-visible) {
  outline: none;
  box-shadow: 0 0 0 2px var(--ax-bg), 0 0 0 4px var(--ax-accent);
}

.rail-main .rail-sec { padding: 4px 0; }
.rail-main .rail-sec-t {
  padding: 10px 8px 4px;
  color: #8A8992;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.04em;
}
/* 文献库下的小分组（文献 / 整理 / 素材与回收）：比"做什么"更轻，靠分组标题区分 */
.rail-main .rail-sec.rail-sub { padding: 0; }
.rail-main .rail-sub .rail-sec-t {
  padding: 12px 8px 3px;
  color: #9A99A3;
  font-size: 11.5px;
  font-weight: 500;
  letter-spacing: 0.03em;
}

.rail-main .rail-item {
  gap: 10px;
  margin-bottom: 2px;
  padding: 8px 10px;
  border-radius: 10px;
  color: #4C4C57;
  font-size: 14px;
  line-height: 1.4;
  transition: background-color 120ms ease, color 120ms ease;
}
.rail-main .rail-item:hover { background: var(--ax-line-soft); color: var(--ax-ink); }
.rail-main .rail-item.on {
  background: var(--ax-accent-soft);
  color: var(--ax-accent-ink);
  font-weight: 600;
}
.rail-main .rail-item.on:hover { background: #E4DFF7; color: var(--ax-accent-ink); }
.rail-main .rail-item.on::before {
  content: '';
  position: absolute;
  left: 0;
  top: 50%;
  width: 3px;
  height: 18px;
  border-radius: 0 3px 3px 0;
  background: var(--ax-accent);
  transform: translateY(-50%);
}
.rail-main .rail-item .ic { flex: 0 0 auto; }

.rail-main .rail-foot { padding-top: 8px; }
.rail-main .rail-div { height: 1px; margin: 8px 6px; background: var(--ax-line); }
.rail-main .rail-sw {
  gap: 8px;
  padding: 8px 10px;
  color: var(--ax-ink-2);
  font-size: 12px;
  line-height: 1.4;
}
.rail-main .rail-sw .ic { color: var(--ax-accent); }

/* 账号区（RailAccount 子组件）：与导航项同一套浅色 hover / 选中态 */
.rail-main :deep(.rail-account) {
  gap: 10px;
  margin-top: 4px;
  padding: 8px 10px;
  border-radius: 10px;
  color: #4C4C57;
  font-size: 14px;
  transition: background-color 120ms ease, color 120ms ease;
}
.rail-main :deep(.rail-account:hover) { background: var(--ax-line-soft); color: var(--ax-ink); }
.rail-main :deep(.rail-account.on) { background: var(--ax-accent-soft); color: var(--ax-accent-ink); font-weight: 600; }
.rail-main :deep(.rail-av) {
  width: 24px;
  height: 24px;
  background: #E4E0F5;
  color: var(--ax-accent-ink);
  font-size: 12px;
  font-weight: 600;
}
.rail-main :deep(.rail-account.on .rail-av) { background: var(--ax-accent); color: #fff; }
.rail-main :deep(.rail-account .rail-arrow) { color: #9A99A2; opacity: 0.8; }

/* 收起态 tooltip：暖墨色，不用深蓝 */
.dw .rail-main .rail-item:hover::after,
.dw .rail-main .rail-item:focus-visible::after {
  background: var(--ax-ink);
  color: #fff;
  border-radius: 10px;
  box-shadow: 0 6px 18px rgba(52, 52, 61, 0.16);
}
</style>
