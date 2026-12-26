/**
 * 回答正文清理：模型偶尔把内部块编号（p2_b27）当"出处"写进正文，
 * 比如「……见 p2_b27、p2_b28、p3_b35。」——用户看到的是一串乱码，而且每答一小点就挂一串，很吵。
 *
 * 出处应该只放在 `source_block_ids` 里，由界面统一展示；
 * 这里在**显示前**把正文里的块编号及「见 …」列举清理掉（不改数据、不改落库内容）。
 */

const REF = String.raw`p\d+_b\d+`
const LIST = `(?:${REF})(?:\\s*[、,，/;；和及]\\s*(?:${REF}))*`

export function stripBlockRefs(value) {
  let text = String(value ?? '')

  // 1) 括号里的出处列举：（见 p2_b27、p3_b35） / [p2_b27] / (p2_b27)
  text = text.replace(
    new RegExp(`[（(\\[【]\\s*(?:见|参见|详见|出处[:：]?)?\\s*${LIST}\\s*[）)\\]】]`, 'g'),
    '',
  )

  // 2) 句末「，见 p2_b27、p3_b35。」整段去掉
  text = text.replace(
    new RegExp(`[，,;；]?\\s*(?:见|参见|详见|出处[:：]?)\\s*${LIST}[。.；;]?`, 'g'),
    '',
  )

  // 3) 兜底：残留的孤立块编号直接去掉（绝不把内部编号露给用户）
  text = text.replace(new RegExp(REF, 'g'), '')

  // 4) 流式输出中途的半截「见 p2_b…」先藏起来，等整段到达再判断
  text = text.replace(/[，,;；]?\s*(?:见|参见|详见)\s*(?:p[\d_]*b?\d*)?$/, '')

  return text
    .replace(/[ \t]+\n/g, '\n')
    .replace(/\n{3,}/g, '\n\n')
    .replace(/[ \t]{2,}/g, ' ')
    .replace(/[（(]\s*[）)]/g, '')
    .replace(/\s+([。，；：])/g, '$1')
    .trim()
}
