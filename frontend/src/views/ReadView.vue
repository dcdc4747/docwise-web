<template>
  <!-- 桌面：左右两栏各自头部，竖线从顶到底；手机保留 .mobile-reader 原结构 -->
  <div class="reader-body" :style="readerBodyStyle">
    <!-- 左栏 · 文档（头部 + 细进度条 + 提示行 + 正文/PDF） -->
    <div v-if="!isNarrow" class="reader-left">
      <div class="reader-top">
        <button class="btn ghost sm" @click="backToLibrary">← 我的论文</button>
        <span class="fname" :title="currentTask.filename">{{ docHeaderTitle }}</span>
        <span class="spacer" />
        <!-- 1024–1099 档：右栏改抽屉，这里是它唯一的开关（其余宽度下 CSS 把它藏起来） -->
        <button
          ref="assistToggleEl"
          class="btn ghost sm btn-ic assist-toggle"
          :class="{ on: assistDrawerOpen }"
          :aria-expanded="assistDrawerOpen ? 'true' : 'false'"
          @click="toggleAssistDrawer"
        >
          <Icon :name="assistDrawerOpen ? 'chev-double-right' : 'chev-double-left'" class="sm" />
          {{ assistDrawerOpen ? '收起助手' : '助手' }}
        </button>
        <div class="menu-wrap">
          <span class="chip mode-chip" role="button" tabindex="0" @click.stop="toggleMenu('mode')">
            {{ docModeLabel }} ▾
          </span>
          <div class="menu" :class="{ open: openMenu === 'mode' }">
            <button v-for="item in docModeOptions" :key="item.value" @click="setDocMode(item.value)">
              {{ item.label }}
            </button>
          </div>
        </div>
        <button class="btn ghost sm btn-ic" @click="toggleSearch"><Icon name="search" class="sm" /> 搜索</button>
        <button class="btn ghost sm" @click="goWeKnora">块管理</button>
        <!-- 下载入口只有一个，命名统一为「下载译稿」，两项在里面选 -->
        <div class="menu-wrap">
          <button class="btn ghost sm btn-ic" title="下载译稿" @click.stop="toggleMenu('dl')">
            <Icon name="download" class="sm" /> 下载译稿 ▾
          </button>
          <div class="menu" :class="{ open: openMenu === 'dl' }">
            <button v-for="item in downloadOptions" :key="item.key" @click="runDownload(item)">
              {{ item.label }}
            </button>
          </div>
        </div>
        <!-- 单层级、6 项、任意两项不共享动词 -->
        <div class="menu-wrap">
          <button class="btn ghost sm" title="更多" @click.stop="toggleMenu('more')">
            <Icon name="more" class="sm" />
          </button>
          <div class="menu" :class="{ open: openMenu === 'more' }">
            <button @click="openPanel('info', currentTask)">文档信息</button>
            <button :disabled="!canRetryCurrent" @click="retryCurrent">重试翻译（本档）</button>
            <button @click="openPanel('retier', currentTask)">换档位重译…</button>
            <button @click="openPanel('blocks', currentTask)">详情</button>
            <button @click="openPanel('feedback', currentTask)">问题反馈…</button>
            <div class="sep" />
            <button class="danger" @click="openDeletePanel">删除…</button>
          </div>
        </div>
      </div>

      <!-- 极细进度条：只在左栏内、只在翻译进行中显示；译完/失败不再留一条无意义的满格横线 -->
      <div v-if="showThinBar" class="thin-bar" :class="{ striped: thinBar.striped }">
        <i :style="{ width: thinBar.width }" />
      </div>

      <!-- 空的时候必须真的是空的 -->
      <div class="note-line">
        <div v-if="searchOpen" class="search-row">
          <input
            v-model="searchTerm"
            class="search-input"
            placeholder="在正文里查找…"
            @keydown.enter="runSearch"
          />
          <button class="btn sm" @click="runSearch">查找</button>
          <button class="btn ghost sm" @click="toggleSearch">关闭</button>
          <span v-if="searchFeedback" class="search-hint">{{ searchFeedback }}</span>
        </div>
        <template v-else-if="noteLineText">{{ noteLineText }}</template>
      </div>

      <!-- 左栏 · 段落精读（自己的 DOM，出处锚点才成立） -->
      <div
        v-if="docMode === 'paragraph'"
        ref="docPaneEl"
        class="doc-pane"
        @scroll="onPaneScroll"
      >
        <!-- 整篇只标一次 AI 翻译，不再逐段刷「AI 翻译」芯片 -->
        <div v-if="hasBlockTranslations" class="doc-ai-line"><AiBadge kind="translate" /></div>
      <div v-if="scannedNotice" class="card doc-note">
        扫描件 · OCR 识别，可能有错字；出处与引用按识别结果标注。
      </div>
      <div v-if="noBlockTranslationNotice" class="card doc-note">
        暂无「块级」译文（仅在 PDF 产物里），下面为原文；问答与检索也基于原文。
      </div>
      <div v-if="showOutline" class="toc">
        <button class="toc-head" @click="outlineOpen = !outlineOpen">
          <span>目录 · {{ tocJumpCount }} 节<template v-if="tocDeadCount">（{{ tocDeadCount }} 条暂不能跳转）</template></span>
          <i>{{ outlineOpen ? '收起' : '展开' }}</i>
        </button>
        <ol v-if="outlineOpen" class="toc-list">
          <li
            v-for="(item, index) in tocItems"
            :key="item.blockId || 'x' + index"
            :style="{ '--toc-depth': item.depth || 0 }"
          >
            <button
              v-if="item.blockId"
              class="toc-item"
              :class="'toc-' + item.type"
              @click="goOutline(item)"
            >
              <span class="toc-text">{{ item.text }}</span>
              <span class="toc-page">{{
                pageLabel(item.page === null || item.page === undefined ? '' : item.page + 1)
              }}</span>
            </button>
            <!-- ⚠️ `block_id` 为 null：这一条**确实在作者声明的目录里**，所以照实显示；
                 但它对不上正文块、**点了没处去** → **不可点**（不是 button、没有 hover），
                 「死链不许做成活链样式」是本仓硬规矩。 -->
            <span
              v-else
              class="toc-item toc-item-static"
              :class="'toc-' + item.type"
              title="暂不能跳转"
            >
              <span class="toc-text">{{ item.text }}</span>
            </span>
          </li>
        </ol>
      </div>
      <div v-if="!docPages.length" class="card doc-note">
        {{ docEmptyText }}
        <button
          v-if="taskDetailError && currentTask"
          class="btn sm"
          style="margin-left: 8px"
          @click="reloadCurrentDetail"
        >
          重试
        </button>
      </div>
      <template v-else>
        <div
          v-for="(page, pageIndex) in docPages"
          :key="page.key"
          :ref="(el) => setPageEl(page.page, el)"
          class="page"
          :data-page-key="page.key"
          @mouseup="onDocMouseUp($event, $event.currentTarget)"
        >
          <h3>{{ pageIndex === 0 ? docTitle : page.label }}</h3>
          <div v-if="pageIndex === 0" class="authors">{{ docMetaClean }}</div>
          <div class="cols">
            <template v-for="row in page.rows" :key="row.block.block_id">
            <p
              :id="row.block.block_id"
              :ref="(el) => setBlockEl(row.block.block_id, el)"
              :data-block-id="row.block.block_id"
              :title="row.page !== null ? `原文 · 第 ${row.page + 1} 页` : '原文段落'"
              :class="{
                anchor: flashId === row.block.block_id,
                flash: flashId === row.block.block_id,
                sel: pickedBlockId === row.block.block_id,
                ['pg-' + (row.block.type || 'body')]: true,
              }"
              @click="onBlockClick(row, $event)"
            >
              <!-- 只在确有译文时另附原文行：无译文的图内文字回退 main=原文，再显示 .en 就会同一句英文印两遍 -->
              <span v-if="blockHasTranslated(row.block)" class="en">{{ row.source }}</span>
              {{ row.main }}
              <!-- ⭐ 人改留痕：这一句不是模型译的（AI 披露口径的一部分）。
                   ⚠️ **段落精读有两条渲染路径**（桌面 `.page .cols p` / 手机 `.pdoc .zh`），
                   **两边都要标**——只接一条的话，桌面读文献的人**看不到改动痕迹**，
                   而"人改过"正是我们对 AI 披露的核心口径（真踩过：手机那条有、桌面这条漏了）。
                   判据与手机那条**一字不差**：同一个 `editedBlockIds`，不各判一套。 -->
              <span
                v-if="editedBlockIds.has(row.block.block_id)"
                class="pg-edited"
              >已人工修改</span>
              <!-- ⭐ 合规 #147：这一段现在还是模型的译文 → 标出来。
                   ⚠️ **段落精读有两条渲染路径**（桌面 `.page .cols p` / 手机 `.pdoc .zh`），
                   两边都要标（只接一条的话，桌面读文献的人看不到这个标注——真踩过）；
                   ⚠️ 人改过的**不再标「AI 翻译」**（改过的句子不该被说成模型译的）。 -->
            </p>
            <!-- 返工 P2：点段落弹出的操作条放进**正常行内流**（紧跟在被点的那段下面）——
                 原来绝对定位浮在段落上方：上面是图注就被盖住，贴顶时又被吸顶工具条裁掉。 -->
            <div
              v-if="selChip && selChip.mode === 'block' && selChip.pageKey === page.key && pickedBlockId === row.block.block_id"
              class="selchip-row"
            >
              <button
                class="selchip selchip-inline"
                @mousedown.prevent
                @mouseup.stop
                @click="askSelectedSentence"
              >
                <svg class="ic-inl" aria-hidden="true"><use href="#i-info" /></svg>
                提问
              </button>
              <MaterialSaveButton
                v-if="selChip.blockId"
                class="selchip-save selchip-save-inline"
                variant="chip"
                :task-id="currentTask && currentTask.id"
                :block-id="selChip.blockId"
              />
            </div>
            </template>
          </div>
          <!-- 划词（选中文字）才用浮动条：贴顶时已按文档滚动视口夹到选区下方，不会被吸顶栏裁掉 -->
          <button
            v-if="selChip && selChip.mode === 'selection' && selChip.pageKey === page.key"
            class="selchip"
            :style="{ left: selChip.left + 'px', top: selChip.top + 'px' }"
            @mousedown.prevent
            @mouseup.stop
            @click="askSelectedSentence"
          >
            <svg class="ic-inl" aria-hidden="true"><use href="#i-info" /></svg>
            提问
          </button>
          <!-- ⭐ 入口①：划词浮标上的「存为素材」（与"提问"同一处、同一个 store）。
               ⚠️ 它必须是**兄弟节点**，不能塞进上面那个 `<button>` ——按钮套按钮是非法结构。 -->
          <MaterialSaveButton
            v-if="selChip && selChip.mode === 'selection' && selChip.pageKey === page.key && selChip.blockId"
            class="selchip-save"
            variant="chip"
            :task-id="currentTask && currentTask.id"
            :block-id="selChip.blockId"
            :style="{ left: selChip.left + 'px', top: Math.max(0, selChip.top - 34) + 'px' }"
          />
        </div>
      </template>
    </div>

    <!-- 左栏 · 原版 / 纯中文 / 双语 PDF：pdf.js 渲染（有文字层，所以能定位、能点段落提问） -->
      <div v-else class="doc-pane pdf-mode">
      <PdfPane
        :task-id="currentTask.id"
        :variant="docMode"
        :doc-page-count="docPageCount"
        :start-page="pdfStartPage"
        :locate-text="locateText"
        :locate-key="locateKey"
        :fallback-page="pdfFallbackPage"
        :has-dual="fileAvailability.dual"
        @locate="onPdfLocate"
        @ask="onPdfAsk"
        @page-change="(n) => (currentPage = n)"
      />
    </div>

    </div>

    <!-- 手机 · 顶栏是 .ptop（原型手机屏就是这么一根），不是桌面那条 reader-top -->
    <div v-else class="mobile-reader">
      <div class="ptop">
        <button class="btn ghost sm ptop-icon" @click="backToLibrary">←</button>
        <button class="btn ghost sm ptop-icon" title="块管理" @click="goWeKnora">块</button>
        <span class="spacer" />
        <span class="fname">{{ currentTask.filename }}</span>
        <span class="spacer" />
        <button class="btn ghost sm ptop-icon" :title="mobileOriginalTitle" @click="toggleMobileOriginal">
          {{ docMode === 'paragraph' ? pdfQuickLabel : '段落' }}
        </button>
        <!-- 下载入口只有一个名字（「下载译稿 ▾」），手机上不例外 -->
        <div class="menu-wrap">
          <button class="btn ghost sm ptop-icon" title="下载译稿" @click.stop="toggleMenu('dl')">
            <Icon name="download" class="sm" />
          </button>
          <div class="menu" :class="{ open: openMenu === 'dl' }">
            <button v-for="item in downloadOptions" :key="item.key" @click="runDownload(item)">
              {{ item.label }}
            </button>
          </div>
        </div>
        <div class="menu-wrap">
          <button class="btn ghost sm ptop-icon" title="更多" @click.stop="toggleMenu('more')">
            <Icon name="more" class="sm" />
          </button>
          <div class="menu" :class="{ open: openMenu === 'more' }">
            <button @click="openPanel('info', currentTask)">文档信息</button>
            <button :disabled="!canRetryCurrent" @click="retryCurrent">重试翻译（本档）</button>
            <button @click="openPanel('retier', currentTask)">换档位重译…</button>
            <button @click="openPanel('blocks', currentTask)">详情</button>
            <button @click="openPanel('feedback', currentTask)">问题反馈…</button>
            <div class="sep" />
            <button class="danger" @click="openDeletePanel">删除…</button>
          </div>
        </div>
      </div>
      <div class="progress-line">
        <span>{{ pageChipText || stageText }}</span>
        <div class="pl-bar" :class="{ striped: thinBar.striped }"><i :style="{ width: thinBar.width }" /></div>
        <span>{{ statusTextMap[currentTask.status] }}</span>
      </div>
      <!-- 菜单说明这类一次性提示，手机上没有 note-line 可挂，就挂在进度行下面（有内容才占位） -->
      <div v-if="noteLineText" class="note-line">{{ noteLineText }}</div>
      <div class="reader-ctrls">
        <span>
          字号
          <button class="rc-btn" @click="stepFont(-1)">A-</button>
          <button class="rc-btn" @click="stepFont(1)">A+</button>
        </span>
        <span class="spacer" />
        <span v-if="isNativeTask" class="on">原文中文</span>
        <div v-else class="menu-wrap">
          <button class="rc-btn on" @click.stop="toggleMenu('dual')">{{ mobileLangLabel }} ▾</button>
          <div class="menu" :class="{ open: openMenu === 'dual' }">
            <button
              v-for="item in docModeOptions"
              :key="item.value"
              :disabled="item.value === docMode"
              @click="setDocMode(item.value)"
            >
              {{ item.label }}
            </button>
          </div>
        </div>
      </div>
      <div v-if="docMode === 'paragraph'" class="pdoc" :style="pdocStyle">
        <div v-if="hasBlockTranslations" class="pdoc-ai-line"><AiBadge kind="translate" /></div>
        <div v-if="scannedNotice" class="honest pdoc-note">
          这份文献是扫描件：文字由本地 OCR 识别，可能有个别错字。
        </div>
        <div v-if="noBlockTranslationNotice" class="honest pdoc-note">
          这篇文献暂无「块级」译文（译文在 PDF 产物里）——下面显示的是原文。
        </div>
        <div v-if="showOutline" class="toc">
          <button class="toc-head" @click="outlineOpen = !outlineOpen">
            <span>目录 · {{ tocJumpCount }} 节<template v-if="tocDeadCount">（{{ tocDeadCount }} 条暂不能跳转）</template></span>
            <i>{{ outlineOpen ? '收起' : '展开' }}</i>
          </button>
          <ol v-if="outlineOpen" class="toc-list">
            <li
              v-for="(item, index) in tocItems"
              :key="item.blockId || 'x' + index"
              :style="{ '--toc-depth': item.depth || 0 }"
            >
              <button
                v-if="item.blockId"
                class="toc-item"
                :class="'toc-' + item.type"
                @click="goOutline(item)"
              >
                <span class="toc-text">{{ item.text }}</span>
                <span class="toc-page">{{
                  pageLabel(item.page === null || item.page === undefined ? '' : item.page + 1)
                }}</span>
              </button>
              <!-- 同上一处：`block_id` 为 null 的条目照实显示、**不可点**（见上面那段注释） -->
              <span
                v-else
                class="toc-item toc-item-static"
                :class="'toc-' + item.type"
                title="这一条对不上正文块，暂不能跳转"
              >
                <span class="toc-text">{{ item.text }}</span>
              </span>
            </li>
          </ol>
        </div>
        <div v-if="!paragraphRows.length" class="card doc-note">
          {{ docEmptyText }}
          <button
            v-if="taskDetailError && currentTask"
            class="btn sm"
            style="margin-left: 8px"
            @click="reloadCurrentDetail"
          >
            重试
          </button>
        </div>
        <template
          v-for="row in pdocRows"
          :key="row.kind === 'page' ? 'sep-' + row.page : row.block.block_id"
        >
          <div v-if="row.kind === 'page'" class="pg-sep">{{ row.label }}</div>
          <template v-else>
            <div
              :id="'m_' + row.block.block_id"
              :ref="(el) => setBlockEl(row.block.block_id, el)"
              :data-block-id="row.block.block_id"
              class="pg"
              :class="[
                'pg-' + (row.block.type || 'body'),
                { flash: flashId === row.block.block_id },
              ]"
            >
              <!-- 触发热区收窄到「段 N」标签本身（不与系统选词 / 滚动抢手势） -->
              <span
                class="seg-no"
                :class="{ 'seg-btn': row.index !== null }"
                :title="row.index !== null ? '点段号提问' : ''"
                @click="togglePgChip(row)"
              >
                {{ row.index !== null ? row.label : '—' }}
              </span>
              <div>
                <div v-if="blockHasTranslated(row.block)" class="en">{{ row.source }}</div>
                <div class="zh">
                  {{ row.main }}
                  <!-- ⭐ 人改留痕：这一句不是模型译的（AI 披露口径的一部分） -->
                  <span
                    v-if="editedBlockIds.has(row.block.block_id)"
                    class="pg-edited"
                    title="这一句由人改过，不是模型的译文"
                  >已人工修改</span>
                  <!-- ⭐ 合规 #147：这一段现在还是模型的译文 → 标出来。
                       ⚠️ 人改过的**不再标「AI 翻译」**（改过的句子不该被说成模型译的）——
                       两者共用 `editedBlockIds` 这一个判据，互斥，不各判一套。 -->
                </div>
              </div>
            </div>
            <div v-if="pgChipFor === row.block.block_id" class="pg-chip-row">
              <button class="pg-chip" @click="askParagraph(row)">
                就这段提问
              </button>
              <!-- 没有译文的块不给编辑入口：那本来就是"暂无块级译文"的诚实档 -->
              <button
                v-if="blockHasTranslated(row.block)"
                class="pg-chip pg-chip-edit"
                @click="startEdit(row)"
              >
                改译文
              </button>
            </div>
            <div v-if="editFor === row.block.block_id" class="pg-edit">
              <label class="pg-edit-label" :for="'edit_' + row.block.block_id">
                改译文（原文不动；保存后标为「已人工修改」）
              </label>
              <textarea
                :id="'edit_' + row.block.block_id"
                v-model="editDraft"
                class="pg-edit-box"
                rows="4"
              ></textarea>
              <p v-if="editError" class="pg-edit-error">{{ editError }}</p>
              <div class="pg-edit-ops">
                <button class="btn primary" :disabled="savingEdit" @click="saveEdit(row)">
                  {{ savingEdit ? '存档中…' : '存下这一改' }}
                </button>
                <button class="btn" :disabled="savingEdit" @click="cancelEdit">
                  取消
                </button>
              </div>
            </div>
          </template>
        </template>
      </div>
      <!-- 手机上的「原版」：同一套 pdf.js 视图，换的是容器 -->
      <div v-else class="pdoc-pdf">
        <PdfPane
          :task-id="currentTask.id"
          :variant="docMode"
          :doc-page-count="docPageCount"
          :start-page="pdfStartPage"
          :locate-text="locateText"
          :locate-key="locateKey"
          :fallback-page="pdfFallbackPage"
        :has-dual="fileAvailability.dual"
          @locate="onPdfLocate"
          @ask="onPdfAsk"
          @page-change="(n) => (currentPage = n)"
        />
      </div>
    </div>

    <!-- 桌面：正文与助手之间的**可拖拽分隔条**（手机走抽屉，不需要） -->
    <div
      v-if="!isNarrow"
      class="splitter"
      :class="{ dragging: splitterDragging }"
      role="separator"
      aria-orientation="vertical"
      title="拖动调宽 · 双击复位"
      @pointerdown="startSplitterDrag"
      @dblclick="resetSplitter"
    >
      <i />
    </div>

    <!-- 助手区：桌面 = 右栏；手机 = 底部抽屉三档。**同一份 DOM**，只有容器类名不同 -->
    <AssistPane
      ref="assistPaneRef"
      :root-class="assistClass"
      :body-class="assistBodyClass"
      :tabs="assistTabs"
      :active-key="assistTab"
      @update:active-key="onAssistTabChange"
    >
      <template #above-tabs>
      <template v-if="isNarrow">
        <div class="grip" @click="cycleSheet">
          <i /><span>{{ sheetGripText }}</span>
        </div>
        <div class="peek-summary">{{ peekSummary }}</div>
        <div v-if="locatedHint" class="peek-line">
          {{ locatedHint }} · 正文已滚到该段 ·
          <button class="sample-link" @click="sheetState = 'half'">点我回来</button>
        </div>
      </template>

      <!-- 1024–1099：抽屉是全高 fixed，展开后会**盖住顶栏那个开关**，
           所以抽屉自己必须有一个关闭键（否则只剩 Esc 一条路）。其余宽度 CSS 藏起来。
           ⚠️ 放在 `.tabs` **外面**：`.tabs` 的契约是"只有三个页签"
           （`app.smoke.test.js` 直接断言 `tabs.map(text)` 恰好是 问答/导读/术语）。 -->
      <button
        class="assist-close"
        type="button"
        title="收起助手（Esc）"
        aria-label="收起助手"
        @click="closeAssistDrawer"
      >
        <Icon name="x" class="sm" />
      </button>
      </template>

      <div v-if="honestNote" class="honest">{{ honestNote }}</div>

        <!-- ============ 问答（与 agent 统一：它自己会查库） ============ -->
        <div class="tabpane" :class="{ on: assistTab === 'ask' }">
          <AgentChat
            :scope="agentScope"
            :suggestions="askSuggestions"
            :text-source="(currentTask && currentTask.text_source) || ''"
          >
            <!-- 提问范围收进输入区底部工具行，和模型选择同一层级，不在消息区顶部另摆两个方块 -->
            <template #composer-scope>
              <div class="ask-scope-wrap" @click.stop>
                <button
                  type="button"
                  class="ask-scope-btn"
                  :aria-expanded="scopeOpen ? 'true' : 'false'"
                  title="选择提问范围"
                  @click="scopeOpen = !scopeOpen"
                >
                  {{ askScopeLabel }}<span class="ask-scope-caret">▾</span>
                </button>
                <div v-if="scopeOpen" class="ask-scope-menu" role="menu">
                  <button
                    type="button"
                    role="menuitemradio"
                    :aria-checked="askScope === 'paper' ? 'true' : 'false'"
                    :class="{ on: askScope === 'paper' }"
                    @click="chooseAskScope('paper')"
                  >
                    <span class="ask-scope-name">当前文献</span>
                    <span class="ask-scope-desc">只查这篇论文</span>
                  </button>
                  <button
                    type="button"
                    role="menuitemradio"
                    :aria-checked="askScope === 'library' ? 'true' : 'false'"
                    :class="{ on: askScope === 'library' }"
                    @click="chooseAskScope('library')"
                  >
                    <span class="ask-scope-name">全部文献</span>
                    <span class="ask-scope-desc">检索整个文献库</span>
                  </button>
                </div>
              </div>
            </template>
          </AgentChat>
        </div>

        <!-- ============ 导读 ============ -->
        <div class="tabpane" :class="{ on: assistTab === 'guide' }">
          <div v-if="understandingLoading" class="chips-hint">生成中…</div>
          <div v-else-if="understandingStatus === 'failed'" class="fail-card">
            {{ understandingError || '导读生成失败' }}
            <button class="btn primary sm" style="margin-top: 8px" @click="retryUnderstanding">重试</button>
          </div>
          <div v-else-if="!guidePoints.length" class="chips-hint">
            {{ currentTask && currentTask.status === 'completed' ? '暂无导读' : '待翻译完成' }}
          </div>
          <template v-else>
            <!-- ⭐ 合规 #147：整块导读都是模型生成的。要点卡片一行一条，标在面板头一次就够——
                 标注要看得见，也不该把界面糊满芯片（`.k` 那行是用户读的要点名，不动它）。 -->
            <div class="ai-badge-row"><AiBadge kind="guide" /></div>
            <div v-for="point in guidePoints" :key="point.key" class="guide-card">
              <div class="k">{{ point.label }}</div>
              <div class="v">{{ point.text }}</div>
              <div class="ops">
                <template v-if="point.sources.length">
                  <!-- 一个要点只给一个「看原文」主入口；其余出处收进「共 N 处出处」，不再重复刷同一句话 -->
                  <button
                    class="guide-src-main"
                    :title="sourceTitle(point.sources[0].ids)"
                    @click="traceTo(point.sources[0].id, { text: point.sources[0].text })"
                  >
                    看原文<template v-if="sourcePage(point.sources[0].label)"> · {{ sourcePage(point.sources[0].label) }}</template>
                  </button>
                  <button
                    v-if="point.sources.length > 1"
                    type="button"
                    class="guide-src-more"
                    :aria-expanded="expandedSources[point.key] ? 'true' : 'false'"
                    @click="toggleSources(point.key)"
                  >
                    {{ expandedSources[point.key] ? '收起' : `共 ${point.sources.length} 处出处` }}
                  </button>
                  <!-- ⭐ 入口③：导读要点的出处后面「存为素材」（同一条 store 路径） -->
                  <MaterialSaveButton
                    v-if="point.sources[0].found"
                    variant="guide"
                    label="存素材"
                    :task-id="currentTask && currentTask.id"
                    :block-id="point.sources[0].id"
                  />
                </template>
                <!-- 没有单一段落出处 → 降级态置灰、不可点、不给箭头 -->
                <button v-else class="dead" disabled>无单一段落出处</button>
                <button @click="probePoint(point)">就这条追问</button>
              </div>
              <div v-if="expandedSources[point.key] && point.sources.length > 1" class="guide-src-list">
                <button
                  v-for="src in point.sources"
                  :key="src.id"
                  type="button"
                  class="guide-src-item"
                  :title="sourceTitle(src.ids)"
                  @click="traceTo(src.id, { text: src.text })"
                >
                  <span class="guide-src-page">{{ sourcePage(src.label) || '位置待定' }}</span>
                  <span v-if="sourceQuote(src.label)" class="guide-src-quote">{{ sourceQuote(src.label) }}</span>
                </button>
              </div>
              <!-- 存素材失败要说人话 -->
              <div v-if="saveState.status === 'error'" class="mat-saveerr">
                {{ saveState.message }}
              </div>
              <div v-if="!point.sources.length" class="dead-note">
                由全文综合而成
              </div>
            </div>
          </template>
        </div>

        <!-- ============ 术语 ============ -->
        <div class="tabpane" :class="{ on: assistTab === 'terms' }">
          <div v-if="understandingLoading" class="chips-hint">生成中…</div>
          <div v-else-if="understandingStatus === 'failed'" class="fail-card">
            {{ understandingError || '术语表生成失败' }}
            <button class="btn primary sm" style="margin-top: 8px" @click="retryUnderstanding">重试</button>
          </div>
          <div v-else-if="!termItems.length" class="chips-hint">
            {{ currentTask && currentTask.status === 'completed' ? '暂无术语' : '待翻译完成' }}
          </div>
          <template v-else>
            <!-- ⭐ 合规 #147：整张术语表都是模型生成的。一行一条、每行都挂一颗太吵，
                 所以在表头标一次——标注要看得见，也不该把界面糊满芯片。 -->
            <div class="ai-badge-row"><AiBadge kind="terms" /></div>
            <div class="termlist">
              <div v-for="item in termItems" :key="item.key" class="term">
                <b>{{ item.term }}</b><span class="cn">{{ item.cn }}</span>
                <div class="def">{{ item.definition }}</div>
                <div class="ops">
                  <button @click="locateTerm(item)">{{ item.locate }}</button>
                </div>
              </div>
            </div>
          </template>
        </div>
    </AssistPane>
  </div>
</template>

<script setup>
/**
 * L2 阅读工作区：桌面工具条 / 细进度条 / 提示行 / 左栏（段落精读 · pdf.js）/ 右助手三副页签。
 *
 * **纯搬迁**：模板整段来自 `App.vue` 的「L2 阅读工作区」段，一个类名、一句文案都没改。
 * 状态在 `stores/useReader`（+ `stores/useUi` 的界面零碎事、`stores/useAsk` 的问答线程、
 * `stores/useLibrary` 的任务动作与弹层）。跨视图共享的东西都不在这个组件里。
 *
 * ⚠️ 唯一一个 prop 是 `peekSummary`（手机抽屉收起时那行摘要）：它要读 `useAsk` 的
 * `lastQuestion`，而"摘要留在外壳"是上一轮定下的（放进 `useUi` 会绕成环），
 * 所以由 `App.vue` 算好、当 prop 传进来。
 */
import AgentChat from '../components/AgentChat.vue'
import AssistPane from '../components/AssistPane.vue'
import AiBadge from '../components/AiBadge.vue'
import Icon from '../components/Icon.vue'
import MaterialSaveButton from '../components/MaterialSaveButton.vue'
import PdfPane from '../components/PdfPane.vue'
import {
  askParagraph,
  askPreset,
  probePoint,
} from '../stores/useAsk'
import { canRetryCurrent, openDeletePanel, openPanel, retryCurrent } from '../stores/useLibrary'
// Agent 对话（会自己调工具查库）：状态在 stores/useAgent，页面只传 scope
import {
  agentBusy,
  agentConfigOpen,
  agentError,
  agentMessages,
  loadConfig as loadAgentConfig,
  resetAgentThread,
  sendAgentStream,
} from '../stores/useAgent'
// 埋点 1（译文改动）：入口只在"有译文"的块上给，存下之后打「已人工修改」标记
import { computed, nextTick, onMounted, onUnmounted, ref, watch, watchEffect } from 'vue'
import { returnFocus } from '../focusReturn'
import { navigate } from '../router'
import { pageLabel } from '../pageLabel'
import { parseBlockId } from '../blockLabel'
import { rememberReaderContext } from '../upgradeContext'

const docHeaderTitle = computed(() =>
  String(currentTask.value?.filename || '').replace(/\.pdf$/i, ''),
)

// 细进度条只在翻译进行中（排队/处理中）出现；译完或失败后不再留一条满格横线
const showThinBar = computed(() => {
  const status = currentTask.value && currentTask.value.status
  return status === 'pending' || status === 'in_progress'
})

// 论文标题下只保留页数 / 上传时间等真实信息；档位快慢已无实际差异，不再展示
const docMetaClean = computed(() =>
  String(docMetaLine.value || '')
    .replace(/(?:快档|中档|精档)\s*·\s*[^\s·]+/g, '')
    .replace(/\s*·\s*·\s*/g, ' · ')
    .replace(/^ · | · $/g, ''),
)

// 问答范围：paper = 只问当前文献（带 task_id，助手优先照顾这一篇）；library = 问整个知识库（不带 task_id，助手可跨库检索）
const askScope = ref('paper')
const agentScope = computed(() => {
  if (askScope.value === 'library') return {}
  return { task_id: currentTask.value && currentTask.value.id }
})
const scopeOpen = ref(false)
const askScopeLabel = computed(() => (askScope.value === 'library' ? '全部文献' : '当前文献'))
function chooseAskScope(value) {
  askScope.value = value === 'library' ? 'library' : 'paper'
  scopeOpen.value = false
}
function closeScope() {
  scopeOpen.value = false
}
function onScopeKeydown(event) {
  if (event.key === 'Escape') closeScope()
}

// 导读卡片：多个出处默认收起，只露一个「看原文」；展开后逐条列出页码与句首
const expandedSources = ref({})
function toggleSources(key) {
  expandedSources.value = { ...expandedSources.value, [key]: !expandedSources.value[key] }
}
/** 「第 2 页 ·「句首…」」→ 页码与句首两段，主按钮只留页码，句首留给展开列表。 */
function splitSourceLabel(label) {
  const text = String(label || '')
  const cut = text.indexOf('·')
  if (cut < 0) return { page: text.trim(), quote: '' }
  return {
    page: text.slice(0, cut).trim(),
    quote: text
      .slice(cut + 1)
      .trim()
      .replace(/^「/, '')
      .replace(/」$/, ''),
  }
}
function sourcePage(label) {
  return splitSourceLabel(label).page
}
function sourceQuote(label) {
  return splitSourceLabel(label).quote
}

const GUIDE_QUESTION_MAP = {
  research_question: '这篇论文要解决的核心问题是什么？',
  method: '作者用了什么方法，为什么有效？',
  conclusion: '主要结论是什么，依据可靠吗？',
  innovation: '这篇论文的创新点在哪里？',
  contribution: '它有哪些贡献和局限？',
}
// 推荐问题跟着当前论文的导读要点走；导读未生成时交给 AgentChat 用通用论文问题兜底
const askSuggestions = computed(() => {
  if (!guidePoints.value.length) return []
  const keys = guidePoints.value.map((p) => p.key).filter((k) => GUIDE_QUESTION_MAP[k])
  return keys.slice(0, 3).map((k) => GUIDE_QUESTION_MAP[k])
})
// ============================================================ 正文 / 助手 可拖拽
// 宽度存 localStorage：用户调过一次，下次进阅读页还是那个比例（换文献也该保持）。
const ASSIST_W_KEY = 'docwise_assist_w'
const SPLITTER_MIN = 300
const SPLITTER_MAX = 760
/**
 * AssistPane 暴露的滚动容器：`useUi.assistBodyEl` 原来是直接拿 div 的模板 ref，
 * 现在容器归组件所有，所以在这里同步一份（点出处 / 提问后滚到底要用）。
 */
const assistPaneRef = ref(null)

/** 导读出处按钮的悬停提示：只说原文页码（不把内部块编号 p0_b0 摆到 tooltip 里）。 */
function sourceTitle(ids) {
  const first = Array.isArray(ids) ? ids[0] : ids
  const parsed = parseBlockId(first)
  return parsed ? `原文 · ${pageLabel(parsed.page + 1)}` : '原文段落'
}

/** 切副页签：回到该页签顶部（返工：从导读滚到底再点术语，以前会保留上一个页签的滚动位置）。 */
function onAssistTabChange(key) {
  switchTab(key)
  nextTick(() => {
    const exposed = assistPaneRef.value && assistPaneRef.value.bodyEl
    const el = exposed && exposed.value ? exposed.value : exposed
    if (el && typeof el.scrollTop === 'number') el.scrollTop = 0
  })
  if (key === 'ask') ensureAskGuide()
}

// 打开问答页签时若导读还没生成，后台按需生成一次：推荐问题会随导读要点自动更新
function ensureAskGuide() {
  if (
    currentTask.value &&
    !guidePoints.value.length &&
    !understandingLoading.value &&
    understandingStatus.value !== 'failed'
  ) {
    loadUnderstanding(currentTask.value.id, { generate: true })
  }
}
watchEffect(() => {
  setAssistBody(assistPaneRef.value ? assistPaneRef.value.bodyEl : null)
})

const splitterDragging = ref(false)
const assistWidth = ref(readAssistWidth())
/** 抽屉开关那颗按钮：`Esc` 关抽屉之后把焦点还给它（全端检查 G3）。 */
const assistToggleEl = ref(null)

function readAssistWidth() {
  const saved = Number(localStorage.getItem(ASSIST_W_KEY) || 0)
  // W1 / F-02：恢复时也按当前视口 clamp——曾在大屏拖到 760，换到 1100 视口仍占 760，正文被挤没
  return clampAssistWidth(saved >= SPLITTER_MIN && saved <= SPLITTER_MAX ? saved : 340)
}

const readerBodyStyle = computed(() => ({
  // 用 CSS 变量传给 `.assist`，避免直接写死 flex-basis
  '--assist-w': `${assistWidth.value}px`,
}))

function clampAssistWidth(px) {
  // 上限跟视口走：扣掉左栏（≥860 为 260，以下为 58）与正文最小可用宽 520
  const viewport = typeof window === 'undefined' ? 1280 : window.innerWidth
  const railW = viewport >= 860 ? 260 : 58
  const viewportMax = Math.max(SPLITTER_MIN, viewport - railW - 520)
  return Math.min(Math.max(px, SPLITTER_MIN), Math.min(SPLITTER_MAX, viewportMax))
}

/** 窗口缩小 → 助手宽度跟着收，不让正文被挤到 520 以下。 */
function onAssistResize() {
  const next = clampAssistWidth(assistWidth.value)
  if (next !== assistWidth.value) assistWidth.value = next
}

function startSplitterDrag(event) {
  if (!event || event.button !== 0) return
  splitterDragging.value = true
  const startX = event.clientX
  const startW = assistWidth.value
  const onMove = (moveEvent) => {
    // 往左拖 = 助手变宽（分隔条在右边）
    assistWidth.value = clampAssistWidth(startW + (startX - moveEvent.clientX))
  }
  const onUp = () => {
    splitterDragging.value = false
    localStorage.setItem(ASSIST_W_KEY, String(assistWidth.value))
    window.removeEventListener('pointermove', onMove)
    window.removeEventListener('pointerup', onUp)
    document.body.style.cursor = ''
    document.body.style.userSelect = ''
  }
  window.addEventListener('pointermove', onMove)
  window.addEventListener('pointerup', onUp)
  // 拖拽时别选到正文文字、也别显示 I 形光标
  document.body.style.cursor = 'col-resize'
  document.body.style.userSelect = 'none'
}

function resetSplitter() {
  assistWidth.value = 340
  localStorage.setItem(ASSIST_W_KEY, '340')
}


// 埋点 2（块曝光 N34）：形态 §5 假设 1 的**分母**（修改率 = 被改块数 / 被曝光块数）
import { createExposureReporter } from '../exposure'
import {
  blockHasTranslated,
  editedBlockIds,
  saveBlockEdit,
} from '../stores/useReader'
// 素材卡的写入路径（M2）：三处入口共用它；`saveState` 用来就地反馈失败原因
import { saveState } from '../stores/useMaterials'
import {
  askSelectedSentence,
  assistTabs,
  backToLibrary,
  currentPage,
  currentTask,
  docEmptyText,
  docMetaLine,
  docMode,
  docModeLabel,
  docModeOptions,
  docPageCount,
  docPages,
  docPaneEl,
  docTitle,
  downloadOptions,
  fileAvailability,
  flashId,
  goOutline,
  guidePoints,
  hasBlockTranslations,
  honestNote,
  loadUnderstanding,
  isNativeTask,
  locateKey,
  locateTerm,
  locateText,
  mobileLangLabel,
  mobileOriginalTitle,
  noBlockTranslationNotice,
  noteLineText,
  onBlockClick,
  onDocMouseUp,
  onPaneScroll,
  onPdfAsk,
  onPdfLocate,
  tocItems,
  outlineOpen,
  pageChipText,
  paragraphRows,
  pdfFallbackPage,
  pdfQuickLabel,
  pdfStartPage,
  pickedBlockId,
  pdocRows,
  refreshWorkbench,
  retryUnderstanding,
  runDownload,
  runSearch,
  scannedNotice,
  searchFeedback,
  searchOpen,
  searchTerm,
  selChip,
  setBlockEl,
  setDocMode,
  setPageEl,
  showOutline,
  stageText,
  switchTab,
  taskDetailError,
  termItems,
  thinBar,
  toggleMobileOriginal,
  toggleSearch,
  traceTo,
  understandingError,
  understandingLoading,
  understandingStatus,
} from '../stores/useReader'
import { statusTextMap } from '../stores/useTasks'
import {
  assistBodyClass,
  assistClass,
  assistDrawerOpen,
  assistTab,
  closeAssistDrawer,
  cycleSheet,
  isNarrow,
  locatedHint,
  openMenu,
  pgChipFor,
  pdocStyle,
  setAssistBody,
  sheetGripText,
  sheetState,
  stepFont,
  toggleAssistDrawer,
  toggleMenu,
  togglePgChip,
} from '../stores/useUi'

defineProps({ peekSummary: { type: String, default: '' } })

/** 目录计数（W1 / F-10）：只数**能跳转**的条目；对不上正文块的条目单独说明，不混进「N 节」。 */
const tocJumpCount = computed(() => tocItems.value.filter((item) => item.blockId).length)
const tocDeadCount = computed(() => tocItems.value.filter((item) => !item.blockId).length)

/** 任务详情取失败后点「重试」：只重拉这一篇的详情，不整页刷新。 */
async function reloadCurrentDetail() {
  const task = currentTask.value
  if (!task || !task.id) return
  await refreshWorkbench(task.id)
}

/** 去 WeKnora v2 块管理 / 视觉任务页（地址由 router.js 统一读写）。
 *  W1 / F-07：把当前文献上下文（taskId + 文件名）带过去，块管理页自动带入文档编号并回显文献名。 */
function goWeKnora() {
  const task = currentTask.value
  if (task && task.id) rememberReaderContext({ taskId: task.id, filename: task.filename })
  navigate('weknora')
}

// ============================================================ 埋点 1：改译文

/** 正在改哪一块（`block_id`；空串＝没在改）。同一时刻只开一个编辑框。 */
const editFor = ref('')
/** 编辑框里的草稿（**只有用户敲的东西**，没敲过就是当前译文）。 */
const editDraft = ref('')
/** 存档失败时给用户看的那一句（成功就清空）。 */
const editError = ref('')
const savingEdit = ref(false)

function startEdit(row) {
  editFor.value = row.block.block_id
  editDraft.value = (row.block.translated || '').trim()
  editError.value = ''
}

function cancelEdit() {
  editFor.value = ''
  editDraft.value = ''
  editError.value = ''
}

/**
 * 存下这一改。⚠️ **只有服务端真存下了才动界面**（`saveBlockEdit` 不做乐观更新）——
 * 失败就如实报错、界面仍是旧译文，不假装成功。
 */
async function saveEdit(row) {
  const after = editDraft.value.trim()
  if (!after) {
    editError.value = '译文不能清空；要撤销请重新编辑'
    return
  }
  savingEdit.value = true
  editError.value = ''
  const failure = await saveBlockEdit(row.block.block_id, after)
  savingEdit.value = false
  if (failure) {
    editError.value = failure
    return
  }
  cancelEdit()
}

// ============================================================ 埋点 2：块曝光（N34）
/**
 * ⭐ 形态 §5 假设 1（"用户真的会去改译文"）判据的**分母**就靠这一路：
 * **修改率 ＝ 被改块数 / 被曝光块数**，且 `≥14 天 且 曝光块数 ≥500` 之前一律"继续观测"。
 *
 * ⚠️ 在这之前**前端一处都没上报过**（`block_exposures` 一直是空表）——
 * 也就是说那个分母**永远是 0**，判据永远算不出来。这一小段就是把它接上。
 *
 * 三条纪律（都是"别把后端打爆 / 别拖慢阅读"）：
 * - **一次会话一个 `session_id`**；同一块**只报一次进入**（用户滚来滚去不刷请求）；
 * - 块**离开视口**时再报一次，只推 `left_at`（这是"看了多久"的来源）；
 * - 上报失败一律吞掉——它是旁支数据，挂了不该让用户读不成文献。
 *
 * ⚠️ 观察 `[data-block-id]` 而**不是**挑某一条渲染路径：窄屏时桌面那条仍在 DOM 里、
 * 反之亦然，按选择器猜当前是哪条路径迟早猜错（两条都挂了这个属性）。
 */
const exposure = ref(null)
let exposureObserver = null

function attachExposure() {
  if (typeof window === 'undefined' || typeof IntersectionObserver === 'undefined') return
  const pane = docPaneEl.value
  if (!pane || !currentTask.value) return
  const taskId = currentTask.value.id
  if (!exposure.value || exposure.value.taskId !== taskId) {
    exposure.value?.dispose()
    exposure.value = createExposureReporter({ taskId })
  }
  const reporter = exposure.value
  // 进来先扫一遍：首屏可见的块不一定会触发 observer 的初始回调
  reporter.scan(pane)
  exposureObserver?.disconnect()
  exposureObserver = new IntersectionObserver(
    (entries) => {
      const entered = []
      const left = []
      for (const entry of entries) {
        const id = entry.target.getAttribute('data-block-id')
        if (!id) continue
        if (entry.isIntersecting) entered.push(id)
        else left.push(id)
      }
      if (entered.length) reporter.enter(entered)
      if (left.length) reporter.leave(left)
    },
    // 阈值给 0：进/出视口各一次即可，不需要"露出多少比例"这种细粒度
    { threshold: 0 },
  )
  for (const el of pane.querySelectorAll('[data-block-id]')) exposureObserver.observe(el)
}

/** 页面隐藏 / 关页：普通 fetch 会被取消，用 Beacon 把最后一批送出去。 */
function flushExposureByBeacon() {
  if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
    exposure.value?.beacon()
  }
}

/**
 * `Esc` 关助手抽屉（1024–1099 档）。
 *
 * 为什么要有：抽屉是 `position: fixed` 盖在正文上，没有遮罩，**键盘用户如果没有 Esc
 * 就只能靠鼠标回去点那个按钮**（与收口检查抽屉的 `Esc 可关` 同一口径）。
 * 其余宽度下抽屉根本不存在，这个监听相当于空转（`closeAssistDrawer()` 幂等）。
 */
function onKeydown(event) {
  if (event.key === 'Escape' && assistDrawerOpen.value) {
    closeAssistDrawer()
    // 焦点还回开关（否则键盘用户按 Tab 会从页首重数）；按钮在别的宽度下被 CSS 藏着，
    // 对藏着的元素调 focus() 浏览器自己会忽略 —— 不需要在这里猜"该不该还"
    returnFocus(assistToggleEl.value)
  }
}

onMounted(async () => {
  await nextTick()
  // ⭐ 挂载就把模型配置读一次：默认模式靠它判断（有 key/服务端默认 → 直接进助手），
  // 否则要等用户点到「助手」才加载，默认值永远判断不出来。
  loadAgentConfig()
  attachExposure()
  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', flushExposureByBeacon)
    document.addEventListener('click', closeScope)
    window.addEventListener('pagehide', flushExposureByBeacon)
  }
  if (typeof window !== 'undefined') {
    window.addEventListener('keydown', onKeydown)
    window.addEventListener('keydown', onScopeKeydown)
    window.addEventListener('resize', onAssistResize)
  }
})

// 换页 / 换文献后 DOM 会重建，重新挂一次（`docPages` 变一次就重挂一次）
watch(docPages, async () => {
  await nextTick()
  attachExposure()
})

onUnmounted(() => {
  exposureObserver?.disconnect()
  exposureObserver = null
  if (typeof document !== 'undefined') {
    document.removeEventListener('visibilitychange', flushExposureByBeacon)
    document.removeEventListener('click', closeScope)
    window.removeEventListener('pagehide', flushExposureByBeacon)
  }
  if (typeof window !== 'undefined') {
    window.removeEventListener('keydown', onKeydown)
    window.removeEventListener('keydown', onScopeKeydown)
    window.removeEventListener('resize', onAssistResize)
  }
  // 卸载前最后报一次（把 left_at 推到"我看到这里为止"）
  exposure.value?.beacon()
  exposure.value?.dispose()
  exposure.value = null
})
</script>

<style scoped>
/* ============================================================================
   电脑端精读 + 助手：浅色纸感阅读工作区（仅桌面作用域；手机端样式保持原样）
   背景 #F7F6F3 / 内容 #FFFFFF / 侧栏 #F0EFEC / 强调 #8B83C9 / 浅紫 #EEEBFA
   正文 #34343D / 次级 #777782 / 边框 #E7E5E1
   ============================================================================ */
.dw .screen-reader > .reader-top,
.dw .screen-reader > .thin-bar,
.dw .screen-reader > .note-line,
.dw .doc-pane,
.dw .reader-body > :deep(.assist) {
  --accent: #8B83C9;
  --accent-soft: #EEEBFA;
  --accent-line: rgba(139, 131, 201, 0.38);
  --accent-hi: #766DB8;
  --accent-press: #655CA8;
  --accent-flash: rgba(139, 131, 201, 0.22);
  --up-accent: #8B83C9;
  --up-accent-hi: #766DB8;
  --up-accent-soft: #EEEBFA;
  --up-accent-line: rgba(139, 131, 201, 0.38);
  --ink: #34343D;
  --up-ink: #34343D;
  --up-ink-2: #4E4E59;
  --muted: #777782;
  --up-muted: #777782;
  --up-faint: #9A9AA5;
  --line: #E7E5E1;
  --up-line: #E7E5E1;
  --up-line-soft: #EFEDE9;
  --bg: #F7F6F3;
  --up-bg: #F7F6F3;
  --surface: #FFFFFF;
  --up-surface: #FFFFFF;
  --surface-2: #FBFAF8;
  --up-surface-2: #FBFAF8;
  --surface-3: #F0EFEC;
  --hover: rgba(52, 52, 61, 0.04);
  --cite-fg: #655CA8;
  --cite-bg: #EEEBFA;
  --cite-line: rgba(139, 131, 201, 0.4);
  --ai-line: rgba(139, 131, 201, 0.42);
  --ai-bg: #F5F3FB;
  --r-sm: 9px;
  --r-md: 10px;
  --r-lg: 14px;
  --up-r-sm: 9px;
  --up-r-md: 10px;
  --up-r-lg: 14px;
  --up-shadow-1: 0 1px 2px rgba(52, 52, 61, 0.04), 0 1px 3px rgba(52, 52, 61, 0.05);
  --up-shadow-2: 0 8px 24px rgba(52, 52, 61, 0.08);
  --up-focus: 0 0 0 3px rgba(139, 131, 201, 0.2);
}

/* ---------------------------------------------------------------- 顶部工具条 */
.dw .screen-reader > .reader-top {
  min-height: 54px;
  gap: 8px;
  padding: 10px 18px;
  background: var(--surface);
  border-bottom: 1px solid var(--line);
  color: var(--ink);
  font-size: 14px;
}
.dw .reader-top .fname {
  font-size: 14px;
  font-weight: 600;
  color: var(--ink);
  max-width: min(30vw, 340px);
}
.dw .reader-top .btn,
.dw .reader-top .chip {
  font-size: 13px;
  border-radius: 10px;
}
.dw .reader-top .btn {
  min-height: 32px;
  padding: 5px 10px;
  color: #55555F;
}
.dw .reader-top .btn:hover {
  background: var(--surface-3);
  border-color: transparent;
  color: var(--ink);
}
.dw .reader-top .chip {
  padding: 4px 10px;
  background: var(--surface-3);
  color: #5E5E69;
  border-radius: 999px;
}
.dw .reader-top .chip[role='button'] {
  background: var(--accent-soft);
  color: var(--accent-press);
}
.dw .reader-top .chip[role='button']:hover {
  background: #E4E0F6;
}
.dw .reader-top .menu {
  border-radius: 14px;
  border-color: var(--line);
  padding: 6px;
  box-shadow: 0 8px 24px rgba(52, 52, 61, 0.1);
}
.dw .reader-top .menu button {
  border-radius: 9px;
  font-size: 13px;
  color: var(--ink);
}
.dw .reader-top .menu button:hover {
  background: var(--surface-3);
}

.dw .screen-reader > .thin-bar {
  height: 2px;
  background: #EFEDE9;
}
.dw .screen-reader > .note-line {
  padding: 0 18px;
  background: var(--surface-2);
  color: var(--muted);
  font-size: 13px;
  line-height: 1.65;
}
.dw .screen-reader > .note-line:not(:empty) {
  padding: 8px 18px;
  border-bottom: 1px solid var(--line);
}
.dw .screen-reader > .note-line .search-row {
  padding: 4px 0;
}
.dw .screen-reader > .note-line .search-input {
  border: 1px solid var(--line);
  border-radius: 9px;
  background: var(--surface);
  color: var(--ink);
  font-size: 13px;
  padding: 6px 10px;
}
.dw .screen-reader > .note-line .search-input:focus {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-soft);
  outline: none;
}
.dw .screen-reader > .note-line .btn {
  border-radius: 10px;
  font-size: 12.5px;
  color: #55555F;
}
.dw .screen-reader > .note-line .search-hint {
  font-size: 12px;
  color: var(--muted);
}

/* ---------------------------------------------------------------- 主体两栏 */
.dw .doc-pane {
  background: var(--bg);
  padding: 26px 28px 56px;
  scrollbar-color: transparent transparent;
}
/* PDF 自己负责内边距；外层不再叠一层，把宽度还给页面（computeScale 仍按 -32 计算） */
.dw .doc-pane.pdf-mode {
  padding: 0;
}
.dw .doc-pane:hover {
  scrollbar-color: #D6D2CB transparent;
}
.dw .doc-pane::-webkit-scrollbar {
  width: 8px;
  height: 8px;
}
.dw .doc-pane::-webkit-scrollbar-thumb {
  background: transparent;
  border-radius: 999px;
}
.dw .doc-pane:hover::-webkit-scrollbar-thumb {
  background: #D6D2CB;
}

/* 纸页：白底、14 圆角、极轻阴影 */
.dw .doc-pane .page {
  width: 100%;
  max-width: 900px;
  margin: 0 auto;
  padding: 40px 48px 44px;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 14px;
  box-shadow: 0 1px 2px rgba(52, 52, 61, 0.03);
}
.dw .doc-pane .page + .page {
  margin-top: 20px;
}
.dw .doc-pane .page h3 {
  margin: 0 0 6px;
  font-size: 26px;
  line-height: 1.3;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--ink);
}
.dw .doc-pane .page .authors {
  margin-bottom: 24px;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--line);
  font-size: 13px;
  line-height: 1.65;
  color: var(--muted);
}

/* 双语对照：中文正文 17px / 1.82；英文原文 14px 弱一档，用细线分隔 */
.dw .doc-pane .page .cols {
  max-width: 720px;
  margin: 0 auto;
  font-size: 17px;
  line-height: 1.82;
  color: var(--ink);
  text-align: left;
  letter-spacing: 0.01em;
}
.dw .doc-pane .page .cols p {
  margin: 0 0 18px;
  padding: 1px 2px;
  border-radius: 8px;
  cursor: pointer;
  transition: background 120ms ease;
}
.dw .doc-pane .page .cols p:last-child {
  margin-bottom: 0;
}
.dw .doc-pane .page .cols .en {
  display: block;
  margin-bottom: 6px;
  padding-left: 10px;
  border-left: 2px solid var(--line);
  font-size: 14px;
  line-height: 1.65;
  color: var(--muted);
  letter-spacing: 0;
}
.dw .doc-pane .page .cols p.pg-title {
  margin-bottom: 10px;
  font-size: 24px;
  line-height: 1.35;
  font-weight: 600;
  color: var(--ink);
}
.dw .doc-pane .page .cols p.pg-title .en {
  font-size: 14px;
  font-weight: 400;
}
.dw .doc-pane .page .cols p.pg-heading {
  margin-top: 12px;
  font-size: 1.08em;
  font-weight: 600;
  color: var(--ink);
}
.dw .doc-pane .page .cols p.pg-caption {
  font-size: 14px;
  line-height: 1.7;
  color: var(--muted);
}
.dw .doc-pane .page .cols p.pg-caption .en {
  font-size: 13px;
}
.dw .doc-pane .page .cols p:not(.sel):hover {
  background: rgba(139, 131, 201, 0.06);
}
.dw .doc-pane .page .cols p.sel {
  background: var(--accent-soft);
  box-shadow: inset 0 -2px 0 var(--accent-line);
}
.dw .doc-pane .page .cols p.anchor.flash {
  background: var(--accent-flash);
  outline: 2px solid var(--accent-line);
}
.dw .doc-pane .pg-edited {
  margin-left: 8px;
  padding: 1px 8px;
  border: 1px solid var(--accent-line);
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent-press);
  font-size: 12px;
  line-height: 1.6;
  white-space: nowrap;
  vertical-align: 2px;
}
.dw .doc-pane .page .ai-badge {
  margin-left: 6px;
  vertical-align: 2px;
}

/* 提示卡（扫描件 / 无块级译文 / 空态）：对齐纸页宽度，左侧一条轻强调线 */
.dw .doc-pane > .doc-note {
  max-width: 900px;
  margin: 0 auto 14px;
  padding: 13px 16px;
  border: 1px solid var(--line);
  border-left: 3px solid var(--accent);
  border-radius: 14px;
  background: var(--surface);
  color: #5E5E69;
  font-size: 13.5px;
  line-height: 1.75;
  text-align: left;
}
.dw .doc-pane > .doc-note .btn {
  margin-left: 8px;
  border-radius: 10px;
  font-size: 12.5px;
}

/* 行内操作条（点段落 / 划词） */
.dw .doc-pane .selchip {
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #FFFFFF;
  color: #34343D;
  font-size: 13px;
  padding: 6px 11px;
  box-shadow: 0 4px 12px rgba(52, 52, 61, 0.1);
}
.dw .doc-pane .selchip:hover {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent-press);
}
.dw .doc-pane .selchip-row {
  gap: 8px;
  margin: 2px 0 18px;
}
.dw .doc-pane .selchip-row .mat-save {
  border-radius: 999px;
  font-size: 12px;
}

/* 目录 */
.dw .doc-pane .toc {
  max-width: 900px;
  margin: 0 auto 16px;
  border: 1px solid var(--line);
  border-radius: 14px;
  background: var(--surface);
  overflow: hidden;
}
.dw .doc-pane .toc-head {
  padding: 10px 14px;
  font-size: 13px;
  color: #55555F;
}
.dw .doc-pane .toc-head:hover {
  background: var(--surface-2);
}
.dw .doc-pane .toc-head i {
  font-size: 12px;
  color: var(--accent-press);
}
.dw .doc-pane .toc-list {
  padding: 6px 0 8px;
  border-top: 1px solid var(--line);
}
.dw .doc-pane .toc-item {
  padding: 6px 14px;
  font-size: 13.5px;
  color: #44444E;
}
.dw .doc-pane .toc-item:hover {
  background: var(--accent-soft);
  color: var(--accent-press);
}
.dw .doc-pane .toc-page {
  font-size: 12.5px;
  color: var(--muted);
}
.dw .doc-pane .toc-title .toc-text {
  font-weight: 600;
}

/* ---------------------------------------------------------------- 右栏助手骨架 */
.dw .reader-body > :deep(.assist) {
  flex: 0 0 var(--assist-w, 340px);
  background: var(--surface-3);
  border-left: 1px solid var(--line);
  min-width: 0;
}
.dw .reader-body :deep(.assist.assist-pane > .tabs) {
  gap: 4px;
  padding: 12px 14px 0;
  background: var(--surface-3);
  border-bottom: 1px solid var(--line);
}
.dw .reader-body :deep(.assist.assist-pane > .tabs > button) {
  padding: 9px 12px;
  font-size: 14px;
  color: var(--muted);
  border-radius: 10px 10px 0 0;
  border-bottom: 2px solid transparent;
}
.dw .reader-body :deep(.assist.assist-pane > .tabs > button:hover) {
  color: var(--ink);
}
.dw .reader-body :deep(.assist.assist-pane > .tabs > button.on) {
  color: var(--accent-press);
  border-bottom-color: var(--accent);
  font-weight: 600;
}
.dw .reader-body :deep(.assist .tabbody) {
  background: var(--surface-3);
}
.dw .reader-body :deep(.assist .tabbody > .tabpane.on:not(:has(.agent-pane))) {
  padding: 14px 14px 18px;
}
.dw .reader-body :deep(.assist .assist-close) {
  color: var(--muted);
}
.dw .reader-body :deep(.assist .assist-close:hover) {
  color: var(--ink);
}
.dw .reader-body :deep(.assist .honest) {
  margin: 0 0 12px;
  padding: 9px 12px;
  border: 1px solid #F0E1C6;
  border-radius: 10px;
  background: #FDF8EF;
  color: #8A5202;
  font-size: 12.5px;
  line-height: 1.65;
}

/* 分隔条：更轻的暖灰 */
.dw .splitter::before {
  border-radius: 999px;
}
.dw .splitter i {
  background: #DCD8D1;
}
.dw .splitter:hover::before,
.dw .splitter.dragging::before {
  background: var(--accent);
  opacity: 0.45;
}

/* 导读 / 术语：白卡片，13-14px 正文，不用解释小字 */
.dw .reader-body :deep(.assist .chips-hint) {
  margin: 2px 0 12px;
  font-size: 16px;
  line-height: 1.6;
  color: var(--muted);
}
.dw .reader-body :deep(.assist .fail-card) {
  margin-bottom: 12px;
  padding: 12px 14px;
  border: 1px solid #F0D5D5;
  border-radius: 14px;
  background: #FDF7F7;
  color: #8F2D2D;
  font-size: 13px;
  line-height: 1.7;
}
.dw .reader-body :deep(.assist .fail-card .btn) {
  border-radius: 10px;
  font-size: 12.5px;
}
.dw .reader-body :deep(.assist .ai-badge-row) {
  margin-bottom: 10px;
}
.dw .reader-body :deep(.assist .ai-badge) {
  font-size: 12px;
  border-radius: 9px;
  padding: 0 6px;
}
.dw .reader-body :deep(.assist .guide-card) {
  margin-bottom: 12px;
  padding: 14px 16px;
  border: 1px solid var(--line);
  border-radius: 14px;
  background: var(--surface);
  box-shadow: 0 1px 2px rgba(52, 52, 61, 0.03);
}
.dw .reader-body :deep(.assist .guide-card .k) {
  margin-bottom: 6px;
  font-size: 14px;
  font-weight: 600;
  color: var(--ink);
}
.dw .reader-body :deep(.assist .guide-card .v) {
  font-size: 14px;
  line-height: 1.75;
  color: #4A4A55;
}
.dw .reader-body :deep(.assist .guide-card .ops) {
  gap: 8px 14px;
  margin-top: 10px;
}
.dw .reader-body :deep(.assist .guide-card .ops button) {
  font-size: 13px;
  color: var(--accent-press);
  line-height: 1.6;
}
.dw .reader-body :deep(.assist .guide-card .ops button:hover) {
  color: var(--accent-hi);
}
.dw .reader-body :deep(.assist .guide-card .ops .dead),
.dw .reader-body :deep(.assist .guide-card .ops .dead:hover) {
  color: #A0A0AA;
}
.dw .reader-body :deep(.assist .guide-card .ops .guide-src-more) {
  color: #777782;
}
.dw .reader-body :deep(.assist .guide-card .ops .guide-src-more:hover) {
  color: #4E4E59;
}
.dw .reader-body :deep(.assist .guide-card .guide-src-list) {
  display: flex;
  flex-direction: column;
  gap: 1px;
  margin-top: 8px;
  padding: 6px 8px;
  border: 1px solid #EFEDE9;
  border-radius: 10px;
  background: #FBFAF8;
}
.dw .reader-body :deep(.assist .guide-src-item) {
  display: flex;
  align-items: baseline;
  gap: 8px;
  width: 100%;
  padding: 5px 4px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.dw .reader-body :deep(.assist .guide-src-item:hover) {
  background: #F3F1ED;
}
.dw .reader-body :deep(.assist .guide-src-page) {
  flex: 0 0 auto;
  font-size: 12px;
  font-weight: 600;
  color: #655CA8;
  white-space: nowrap;
}
.dw .reader-body :deep(.assist .guide-src-quote) {
  min-width: 0;
  overflow: hidden;
  font-size: 12.5px;
  line-height: 1.55;
  color: #6F6F79;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.dw .reader-body :deep(.assist .dead-note) {
  margin-top: 6px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--muted);
}
.dw .reader-body :deep(.assist .mat-saveerr) {
  margin-top: 8px;
  font-size: 12.5px;
  color: var(--danger-ink, #A01F1F);
}
.dw .reader-body :deep(.assist .termlist) {
  gap: 10px;
}
.dw .reader-body :deep(.assist .term) {
  padding: 13px 15px;
  border: 1px solid var(--line);
  border-radius: 14px;
  background: var(--surface);
}
.dw .reader-body :deep(.assist .term b) {
  font-size: 15px;
  line-height: 1.5;
  color: var(--ink);
}
.dw .reader-body :deep(.assist .term .cn) {
  font-size: 13px;
  color: var(--accent-press);
}
.dw .reader-body :deep(.assist .term .def) {
  margin-top: 4px;
  font-size: 14px;
  line-height: 1.72;
  color: #5E5E69;
}
.dw .reader-body :deep(.assist .term .ops) {
  margin-top: 6px;
}
.dw .reader-body :deep(.assist .term .ops button) {
  font-size: 13px;
  color: var(--accent-press);
  line-height: 1.6;
}
.dw .reader-body :deep(.assist .term .ops button:hover) {
  color: var(--accent-hi);
}

/* ---------------------------------------------------------------- 窄桌面（仍 ≥1024） */
@media (max-width: 1279px) {
  .dw .screen-reader > .reader-top {
    flex-wrap: wrap;
    row-gap: 6px;
    gap: 6px;
    padding: 8px 14px;
  }
  .dw .reader-top .btn {
    padding: 5px 8px;
  }
  .dw .doc-pane {
    padding: 22px 22px 48px;
  }
  .dw .doc-pane.pdf-mode {
    padding: 0;
  }
  .dw .doc-pane .page {
    padding: 34px 36px 38px;
  }
  .dw .doc-pane .page .cols {
    font-size: 16px;
    line-height: 1.8;
  }
  .dw .doc-pane .page .cols .en {
    font-size: 13px;
  }
}

/* 提问范围：收进输入区底部工具行，做成和模型选择同级的轻量下拉 */
.dw .assist .ask-scope-wrap {
  position: relative;
  min-width: 0;
}
.dw .assist .ask-scope-btn {
  padding: 4px 7px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: #6F6F79;
  font: inherit;
  font-size: 12.5px;
  line-height: 1.5;
  white-space: nowrap;
  cursor: pointer;
}
.dw .assist .ask-scope-btn:hover {
  background: #F3F1ED;
  color: #34343D;
}
.dw .assist .ask-scope-caret {
  margin-left: 2px;
  font-size: 10px;
  color: #9A9AA5;
}
.dw .assist .ask-scope-menu {
  position: absolute;
  left: 0;
  bottom: calc(100% + 8px);
  z-index: 30;
  width: 208px;
  padding: 6px;
  border: 1px solid #E7E5E1;
  border-radius: 14px;
  background: #FFFFFF;
  box-shadow: 0 10px 28px rgba(52, 52, 61, 0.12);
}
.dw .assist .ask-scope-menu button {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 1px;
  width: 100%;
  padding: 7px 9px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: #34343D;
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.dw .assist .ask-scope-menu button:hover {
  background: #F5F3EF;
}
.dw .assist .ask-scope-menu button.on {
  background: #F3F0FC;
}
.dw .assist .ask-scope-name {
  font-size: 13px;
  font-weight: 600;
  color: #34343D;
}
.dw .assist .ask-scope-menu button.on .ask-scope-name {
  color: #5E569E;
}
.dw .assist .ask-scope-desc {
  font-size: 11.5px;
  color: #8A8A93;
}

/* ============ 左右分栏：左栏独立头部 + 右栏页签顶到最上，竖线通到底 ============ */
.dw .reader-body {
  align-items: stretch;
}
.dw .reader-left {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: #F1EFEA;
}
.dw .reader-left .reader-top {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: nowrap;
  align-items: center;
  gap: 6px;
  padding: 11px 18px;
  border: 0;
  border-radius: 0;
  background: #F1EFEA;
  color: #34343D;
}
.dw .reader-left .reader-top .fname {
  flex: 0 1 auto;
  min-width: 0;
  max-width: 34%;
  overflow: hidden;
  color: #34343D;
  font-size: 14.5px;
  font-weight: 600;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.dw .reader-left .reader-top .btn {
  flex: 0 0 auto;
  min-height: 30px;
  padding: 4px 9px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: #6F6F79;
  font-size: 12.5px;
  line-height: 1.4;
  white-space: nowrap;
}
.dw .reader-left .reader-top .btn:hover {
  background: #E8E5DF;
  color: #34343D;
}
.dw .reader-left .reader-top .mode-chip {
  flex: 0 0 auto;
  padding: 4px 10px;
  border: 1px solid #E7E5E1;
  border-radius: 8px;
  background: #FFFFFF;
  color: #55555F;
  font-size: 12.5px;
  line-height: 1.4;
  white-space: nowrap;
  cursor: pointer;
}
.dw .reader-left .reader-top .mode-chip:hover {
  border-color: #CFC9E8;
  background: #F7F5FD;
  color: #5E569E;
}
.dw .reader-left .thin-bar {
  flex: 0 0 auto;
  height: 2px;
  margin: 0 18px;
  border-radius: 999px;
  background: #E4E1DB;
}
.dw .reader-left .note-line {
  flex: 0 0 auto;
  padding: 0 18px;
  background: #F1EFEA;
  color: #777782;
  font-size: 12.5px;
}
.dw .reader-left .note-line:not(:empty) {
  padding: 7px 18px;
  border-bottom: 1px solid #E7E5E1;
}
.dw .reader-left .doc-pane {
  flex: 1 1 auto;
  min-height: 0;
  padding: 18px 24px 48px;
  background: #F1EFEA;
}
.dw .doc-ai-line {
  display: flex;
  justify-content: flex-end;
  max-width: 920px;
  margin: 0 auto 10px;
}
.dw .pdoc-ai-line {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 8px;
}
/* 竖线：分隔条本身变成从顶到底的 1px 细线，不再被跨栏横条切断 */
.dw .reader-body > .splitter {
  position: relative;
  flex: 0 0 7px;
  align-self: stretch;
  height: auto;
  background: transparent;
}
.dw .reader-body > .splitter::before {
  content: '';
  position: absolute;
  top: 0;
  bottom: 0;
  left: 3px;
  width: 1px;
  border-radius: 0;
  background: #E4E1DB;
  opacity: 1;
  transition: background 140ms ease;
}
.dw .reader-body > .splitter:hover::before,
.dw .reader-body > .splitter.dragging::before {
  background: #8B83C9;
  opacity: 0.8;
}
.dw .reader-body > .splitter i {
  display: none;
}
@media (min-width: 1024px) {
  .dw .reader-body > .assist {
    border-left: 0;
    background: #FFFFFF;
  }
  .dw .reader-body > .assist .tabs {
    flex: 0 0 auto;
    min-height: 52px;
    align-items: flex-end;
    gap: 4px;
    padding: 12px 16px 0;
    background: #FFFFFF;
    border-bottom: 1px solid #E7E5E1;
  }
  .dw .reader-body > .assist .tabs button {
    padding: 8px 12px 10px;
    font-size: 14px;
  }
}
</style>
