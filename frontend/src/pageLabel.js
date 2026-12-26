/**
 * 页码文案的唯一口径（W0 设计系统升级层 / F-14、F-15）。
 *
 * 为什么单独一个函数：目录、出处芯片、诊断面板、素材 toast 各自拼「第 X 页」，
 * 对 null / undefined / '' / NaN 的判断各不相同，结果出现「第 null 页」「第 NaN 页」。
 * 这里定死：**只有正整数页码才渲染**，其余一律返回空串（由调用方决定省略还是写「页码待定」）。
 *
 * 注意：调用方传入的 page 是**从 1 开始的展示页号**（后端有的字段 0 起、有的 1 起，
 * 由调用方先换算好再传进来——本函数不猜）。
 */
export function pageLabel(page) {
  const n = Number(page)
  if (!Number.isFinite(n) || n <= 0 || !Number.isInteger(n)) return ''
  return `第 ${n} 页`
}

/** 页码缺失时的统一说法（素材卡等需要占位的场景）。 */
export const PAGE_UNKNOWN_TEXT = '页码待定'
