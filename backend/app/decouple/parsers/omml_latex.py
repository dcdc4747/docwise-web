"""OMML（Word 公式）→ LaTeX 最小转换（纯 stdlib，不新增依赖）。

覆盖常用结构：分式 `m:f`、上下标 `m:sSup/m:sSub/m:sSubSup/m:sPre`、根式
`m:rad`、括号 `m:d`、大型运算符 `m:nary`、函数 `m:func`、重音/上划线 `m:acc/m:bar`、
方程组 `m:eqArr`、矩阵 `m:m`、`m:limLow/m:limUpp`、`m:box/m:borderBox` 等。
遇到未知结构返回 `ok=False`，调用方保留原文并写 warning（不编造公式）。
"""

from __future__ import annotations

from xml.etree import ElementTree as ET

M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

_SKIP_TAGS = {
    "rPr",
    "fPr",
    "radPr",
    "dPr",
    "naryPr",
    "funcPr",
    "accPr",
    "barPr",
    "sSupPr",
    "sSubPr",
    "sSubSupPr",
    "sPrePr",
    "limLowPr",
    "limUppPr",
    "eqArrPr",
    "mPr",
    "groupChrPr",
    "boxPr",
    "borderBoxPr",
    "oMathParaPr",
    "ctrlPr",
}

_ACCENTS = {
    "\u0302": r"\hat",
    "^": r"\hat",
    "\u0304": r"\bar",
    "\u00af": r"\bar",
    "\u2015": r"\bar",
    "\u0305": r"\bar",
    "\u20d7": r"\vec",
    "\u2192": r"\vec",
    "\u0307": r"\dot",
    "\u0308": r"\ddot",
    "\u0303": r"\tilde",
    "\u0301": r"\acute",
    "\u0300": r"\grave",
}

_NARY_OPS = {
    "\u2211": r"\sum",
    "\u220f": r"\prod",
    "\u2210": r"\coprod",
    "\u222b": r"\int",
    "\u222c": r"\iint",
    "\u222d": r"\iiint",
    "\u222e": r"\oint",
    "\u22c3": r"\bigcup",
    "\u22c2": r"\bigcap",
    "\u22c1": r"\bigvee",
    "\u22c0": r"\bigwedge",
}

_TEX_ESCAPES = {
    "\\": r"\backslash ",
    "{": r"\{",
    "}": r"\}",
    "_": r"\_",
    "%": r"\%",
    "&": r"\&",
    "#": r"\#",
    "$": r"\$",
    "~": r"\sim ",
}


class OmmlUnsupported(Exception):
    """遇到未支持的 OMML 结构（调用方保留原文 + warning）。"""

    def __init__(self, tag: str) -> None:
        super().__init__(tag)
        self.tag = tag


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _m(tag: str) -> str:
    return f"{{{M_NS}}}{tag}"


def _escape_text(text: str) -> str:
    out: list[str] = []
    for ch in text:
        out.append(_TEX_ESCAPES.get(ch, ch))
    return "".join(out)


def _val(parent: ET.Element, tag: str, default: str) -> str:
    node = parent.find(_m(tag))
    if node is None:
        return default
    val = node.get(_m("val"))
    if val is None:
        val = node.get(f"{{{W_NS}}}val")
    return default if val is None else val


def _child_text(el: ET.Element, tag: str) -> str:
    node = el.find(_m(tag))
    if node is None:
        return ""
    return "".join(t.text or "" for t in node.iter() if _local(t.tag) == "t")


def _convert_children(el: ET.Element) -> str:
    parts: list[str] = []
    for child in el:
        tag = _local(child.tag)
        if tag in _SKIP_TAGS:
            continue
        if child.tag.startswith(f"{{{W_NS}}}"):
            # Word 层面的属性/书签标签忽略，不参与公式
            continue
        parts.append(_convert(child))
    return "".join(parts)


def _convert(el: ET.Element) -> str:
    tag = _local(el.tag)
    if not el.tag.startswith(f"{{{M_NS}}}"):
        return ""
    if tag in ("oMath", "oMathPara"):
        return _convert_children(el)
    if tag == "r":
        pieces: list[str] = []
        for child in el:
            ctag = _local(child.tag)
            if ctag == "t":
                pieces.append(_escape_text(child.text or ""))
            elif ctag in ("br",):
                pieces.append(" ")
        return "".join(pieces)
    if tag == "t":
        return _escape_text(el.text or "")
    if tag == "f":
        num = _convert_el(el.find(_m("num")))
        den = _convert_el(el.find(_m("den")))
        return rf"\frac{{{num}}}{{{den}}}"
    if tag == "sSup":
        base = _convert_el(el.find(_m("e")))
        sup = _convert_el(el.find(_m("sup")))
        return f"{{{base}}}^{{{sup}}}"
    if tag == "sSub":
        base = _convert_el(el.find(_m("e")))
        sub = _convert_el(el.find(_m("sub")))
        return f"{{{base}}}_{{{sub}}}"
    if tag == "sSubSup":
        base = _convert_el(el.find(_m("e")))
        sub = _convert_el(el.find(_m("sub")))
        sup = _convert_el(el.find(_m("sup")))
        return f"{{{base}}}_{{{sub}}}^{{{sup}}}"
    if tag == "sPre":
        sub = _convert_el(el.find(_m("sub")))
        sup = _convert_el(el.find(_m("sup")))
        base = _convert_el(el.find(_m("e")))
        return f"{{}}_{{{sub}}}^{{{sup}}}{{{base}}}"
    if tag == "rad":
        deg = _convert_el(el.find(_m("deg")))
        body = _convert_el(el.find(_m("e")))
        pr = el.find(_m("radPr"))
        hide = False
        if pr is not None:
            hide = _val(pr, "degHide", "0") in ("1", "on", "true")
        if not deg or hide:
            return rf"\sqrt{{{body}}}"
        return rf"\sqrt[{deg}]{{{body}}}"
    if tag == "d":
        pr = el.find(_m("dPr"))
        beg = _val(pr, "begChr", "(") if pr is not None else "("
        end = _val(pr, "endChr", ")") if pr is not None else ")"
        sep = _val(pr, "sepChr", "|") if pr is not None else "|"
        beg = "." if beg == "" else beg
        end = "." if end == "" else end
        inner_parts = [
            _convert(child)
            for child in el
            if _local(child.tag) == "e"
        ]
        inner = f" {sep} ".join(inner_parts)
        return rf"\left{beg}{inner}\right{end}"
    if tag == "nary":
        pr = el.find(_m("naryPr"))
        chr_ = _val(pr, "chr", "\u222b") if pr is not None else "\u222b"
        op = _NARY_OPS.get(chr_, rf"\mathop{{{_escape_text(chr_)}}}")
        sub = _convert_el(el.find(_m("sub")))
        sup = _convert_el(el.find(_m("sup")))
        body = _convert_el(el.find(_m("e")))
        sub_hide = (
            _val(pr, "subHide", "0") in ("1", "on", "true")
            if pr is not None
            else False
        )
        sup_hide = (
            _val(pr, "supHide", "0") in ("1", "on", "true")
            if pr is not None
            else False
        )
        out = op
        if sub and not sub_hide:
            out += f"_{{{sub}}}"
        if sup and not sup_hide:
            out += f"^{{{sup}}}"
        return f"{out} {body}".rstrip()
    if tag == "func":
        name = _convert_el(el.find(_m("fName")))
        body = _convert_el(el.find(_m("e")))
        return f"{name}{{{body}}}"
    if tag == "acc":
        pr = el.find(_m("accPr"))
        chr_ = _val(pr, "chr", "\u0302") if pr is not None else "\u0302"
        cmd = _ACCENTS.get(chr_)
        body = _convert_el(el.find(_m("e")))
        if not cmd:
            return rf"\overset{{{_escape_text(chr_)}}}{{{body}}}"
        return f"{cmd}{{{body}}}"
    if tag == "bar":
        pr = el.find(_m("barPr"))
        pos = _val(pr, "pos", "top") if pr is not None else "top"
        body = _convert_el(el.find(_m("e")))
        cmd = r"\overline" if pos != "bot" else r"\underline"
        return f"{cmd}{{{body}}}"
    if tag == "groupChr":
        pr = el.find(_m("groupChrPr"))
        pos = _val(pr, "pos", "bot") if pr is not None else "bot"
        body = _convert_el(el.find(_m("e")))
        cmd = r"\underbrace" if pos == "bot" else r"\overbrace"
        return f"{cmd}{{{body}}}"
    if tag == "limLow":
        base = _convert_el(el.find(_m("e")))
        lim = _convert_el(el.find(_m("lim")))
        return f"{{{base}}}_{{{lim}}}"
    if tag == "limUpp":
        base = _convert_el(el.find(_m("e")))
        lim = _convert_el(el.find(_m("lim")))
        return f"{{{base}}}^{{{lim}}}"
    if tag == "eqArr":
        rows = [_convert_el(child) for child in el if _local(child.tag) == "e"]
        inner = r" \\ ".join(rows)
        return rf"\begin{{aligned}}{inner}\end{{aligned}}"
    if tag == "m":
        rows: list[str] = []
        for mr in el:
            if _local(mr.tag) != "mr":
                continue
            cells = [_convert_el(c) for c in mr if _local(c.tag) == "e"]
            rows.append(" & ".join(cells))
        inner = r" \\ ".join(rows)
        return rf"\begin{{matrix}}{inner}\end{{matrix}}"
    if tag in ("box", "borderBox", "phant"):
        e = el.find(_m("e"))
        if e is None:
            children = [c for c in el if _local(c.tag) == "e"]
            return "".join(_convert(c) for c in children)
        return _convert(e)
    if tag == "e":
        return _convert_children(el)
    if tag in _SKIP_TAGS:
        return ""
    raise OmmlUnsupported(tag)


def _convert_el(el: ET.Element | None) -> str:
    if el is None:
        return ""
    return _convert_children(el) if _local(el.tag) != "r" else _convert(el)


def omml_plain_text(element: ET.Element) -> str:
    """OMML 元素的纯文本（`m:t` / `w:t` 拼接），转换失败时保留原文用。"""
    parts: list[str] = []
    for node in element.iter():
        if _local(node.tag) == "t" and (
            node.tag.startswith(f"{{{M_NS}}}")
            or node.tag.startswith(f"{{{W_NS}}}")
        ):
            parts.append(node.text or "")
    return "".join(parts)


def omml_to_latex(element: ET.Element) -> tuple[str, bool]:
    """返回 `(latex, ok)`；未知结构或异常时 `ok=False`（不抛给调用方）。"""
    try:
        latex = _convert(element).strip()
        return latex, bool(latex)
    except (OmmlUnsupported, RecursionError):
        return omml_plain_text(element), False


__all__ = ["M_NS", "OmmlUnsupported", "omml_plain_text", "omml_to_latex"]
