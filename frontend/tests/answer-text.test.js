import { describe, expect, it } from 'vitest'

import { stripBlockRefs } from '../src/answerText'

describe('回答正文清理：内部块编号不露给用户', () => {
  it('去掉句末「，见 p2_b27、p3_b35。」整段', () => {
    const raw = '作者提出 Transformer，完全基于注意力机制。见 p2_b27、p2_b28、p3_b35、p4_b45。'
    expect(stripBlockRefs(raw)).toBe('作者提出 Transformer，完全基于注意力机制。')
  })

  it('去掉括号 / 方括号里的出处列举', () => {
    expect(stripBlockRefs('方法分三步（见 p0_b1、p0_b2）。')).toBe('方法分三步。')
    expect(stripBlockRefs('结论如下 [p9_b105]。')).toBe('结论如下。')
  })

  it('残留的孤立块编号也直接去掉，绝不裸露', () => {
    const out = stripBlockRefs('编码器堆叠 6 层 p2_b27，每层两个子层。')
    expect(out).not.toMatch(/p\d+_b\d+/)
    expect(out).toContain('编码器堆叠 6 层')
  })

  it('正常正文不动；流式半截「见 p2_b…」先藏起来', () => {
    expect(stripBlockRefs('见 3.1 节的方法说明。')).toBe('见 3.1 节的方法说明。')
    expect(stripBlockRefs('注意力机制是核心，见 p2_b')).toBe('注意力机制是核心')
  })

  it('不改写普通英文与数字', () => {
    const raw = 'BLEU 28.4，训练更快；见 p7_b86、p7_b87。'
    expect(stripBlockRefs(raw)).toBe('BLEU 28.4，训练更快')
  })
})
