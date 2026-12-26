"""读懂侧场景：对话框里问文献 / 问知识库。

⭐ 这个文件就是"加一个入口"的样板：加写作助手时，照着建 `write_compose.py`，
`runtime.py` 一行都不用改。
"""

from __future__ import annotations

from ..contracts import Scene, ToolContext
from ..outputs import AskAnswer
from ..verify_read import verify_sources

_SYSTEM = """你是「读懂」页里的文献助手，服务对象是正在读论文的学生/研究者。

你能做的事（通过工具，不要凭空说）：
- 在用户自己的知识库里检索段落（search_library）：可以跨多篇文献；
- 读某篇文献的指定段落（read_blocks）。

硬规则：
1. 回答必须基于工具返回的内容。**不许编造文献、页码、段落编号**；
2. 引用出处时用工具返回的 block_id（例如 p0_b4），放进 source_block_ids；
3. 工具没查到就直说"库里没找到"，不要用常识替代原文；
4. 中文回答，简洁；不要复述整段原文，给出要点 + 出处；
5. **回答正文里不要出现 p0_b4 这类块编号，也不要写「见 p2_b27、p3_b35」这类出处列举**——
   出处只放进 source_block_ids，界面会自己展示。
"""


def _context(ctx: ToolContext) -> str:
    """场景自己决定带哪些上下文：在看哪一篇 + 有哪些技能。

    ⚠️ 技能只给**索引**（名字 + 一句话何时用），正文要模型自己调 `use_skill` 取。
    """
    from ..skills import skill_index_prompt

    task_id = ctx.scope.get("task_id")
    parts: list[str] = []
    if task_id:
        parts.append(
            f"用户当前正在读 task_id={task_id} 这篇；回答可以跨库，但要优先照顾这一篇。"
        )
    else:
        parts.append("用户当前没有指定某一篇文献（可以跨库检索）。")

    index = skill_index_prompt("read_ask")
    if index:
        parts.append(index)
    return "\n\n".join(parts)


SCENE = Scene(
    id="read_ask",
    title="读懂 · 问这篇文献",
    system_prompt=_SYSTEM,
    output_type=AskAnswer,
    packs=(
        "library",
        "terms",
        "tasks",
        # 翻译进度/重译交给界面（有进度条与重译按钮），把名额让给技能
        # 偏好/记忆只读不再给（界面设置里能看到）；名额让给知识库集合
        "outline",
        "compare",
        "figures",
        "matrix",
        # 知识库集合：列 / 建 / 归类（用户明确要求"agent 能管知识库"）
        "collections",
        # 板块专属知识（精读/出处/术语/结构/对比/译文核对），按需加载
        "skills",
    ),
    default_tier="standard",
    build_context=_context,
    # 收尾校验：剔掉格式不对的出处，并给出「出处可定位率」
    verify=verify_sources,
    status="ready",
)
