/**
 * 块文本 / 公式文本的显示清理（纯函数、无依赖，供段落精读、块详情、素材卡共用）。
 *
 * 背景（真机数据实测）：
 * 1. 文字层回填块里混有 TeX 符号字体（`txexs` 等）按码位直出的控制字符
 *    （`\x00`–`\x15` 的大括号/方括号/天花板括号）与求和号码位 `Í`（0xCD）。
 *    这些控制字符在浏览器里**零宽不可见**——既像"公式符号缺成空位"，又和后面的字黏在一起乱码。
 *    下表映射均用原 PDF 逐式渲染图核对过（`=` 两侧括号与公式截图一致），不臆造字符。
 * 2. 少数图像内嵌字（如 CambriaMath 部分字形缺 ToUnicode）抽出来是 U+FFFD 替换符串
 *    （`R M A`、`����...Adaptively`）。U+FFFD 本身不携带任何可读信息，显示时去掉并收拢空白。
 * 3. 数学字母 Unicode 区（U+1D400–1D7FF，如 `𝐴/𝑚/𝜅`）在缺字体的机器上会显示成空白方框，
 *    统一 NFKC 还原成普通字母/希腊字母（语义不变）。
 */

/** 已用原 PDF 渲染核对过的 TeX 扩展字体定界符码位。 */
const TEX_DELIMITER_MAP = {
  0x00: '(',
  0x01: ')',
  0x02: '[',
  0x03: ']',
  0x06: '⌈',
  0x07: '⌉',
  0x10: '[',
  0x11: ']',
  0x12: '(',
  0x13: ')',
  0x14: '[',
  0x15: ']',
}

/**
 * 清理要显示给用户的块文字。
 * @param {unknown} value 原始文本
 * @param {{texFont?: boolean}} [opts] `texFont=true` 时把 `Í`（TeX 求和号字体码位）还原为 `∑`；
 *   默认开启（普通中西文散文几乎不含大写 Í，且翻译正文极少出现；若有顾虑可对纯译文传 false）。
 */
export function cleanBlockText(value, { texFont = true } = {}) {
  const raw = String(value ?? '')
  let out = ''
  for (const ch of raw) {
    const code = ch.codePointAt(0)
    if (Object.prototype.hasOwnProperty.call(TEX_DELIMITER_MAP, code)) {
      out += TEX_DELIMITER_MAP[code]
    } else if (code === 0xcd && texFont) {
      out += '∑'
    } else {
      out += ch
    }
  }
  // 只对数学字母区 / 字母样符号 / 连字与兼容汉字做 NFKC——
  // 不做整串 NFKC，否则中文全角标点（：？（））会被折成半角，阅读体验变差。
  const normalized = out.replace(
    /[\u2100-\u214F\u{1D400}-\u{1D7FF}\uFB00-\uFB06\uF900-\uFAFF]/gu,
    (ch) => ch.normalize('NFKC'),
  )
  return normalized
    .replace(/�+/g, '') // 缺映射的替换符本身无信息，不摆到界面上
    // 除已映射外的 C0/C1 控制字符（保留换行与制表，下面统一折成空格）
    .replace(/[\x00-\x08\x0B-\x1F\x7F-\x9F]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}

/**
 * 块文本清理（按块元数据决定是否按 TeX 字体码位还原 `Í`）：
 * 回填块 / 公式区直接用 texFont；普通翻译正文只清控制符与数学字母字形。
 */
export function cleanBlockFields(text, block = {}) {
  const source = String(block?.source || '')
  const region = String(block?.region || '')
  const useTexFont = source === 'text-layer-backfill' || region.includes('formula') || source === ''
  return cleanBlockText(text, { texFont: useTexFont })
}
