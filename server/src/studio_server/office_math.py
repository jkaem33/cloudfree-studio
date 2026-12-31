"""Formulas for Word, Excel and PowerPoint, from the MathML of `tex_math.py`.

`omml` writes a formula as Word stores it (Office Math), so that it looks set and can be edited there. `readable` writes
it in one line of text for everything that has no formulas: "1064,60 / 24 ≈ 44,36". `source_text` does what it can with
TeX that `tex_math` does not read.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from xml.sax.saxutils import escape, quoteattr

from . import i18n
from .i18n import msg
from .tex_math import GREEK, LARGE_OPS, LIMIT_FUNCTIONS, OPERATORS, SPACES

i18n.register({"office.choose": {"en": "choose", "de": "über"}})


class Node:
    """An element of a formula."""

    def __init__(self, tag: str, attrs: dict[str, str | None] | None = None) -> None:
        self.tag, self.attrs = tag, attrs or {}
        self.children: list[Node] = []
        self.data = ""


SUM = set(LARGE_OPS.values())
RELATIONS = set("=≠<>≤≥⩽⩾≲≳≈∼≃≅≐≍≔≜≡∝≪≫≺≻→←⇒⇐↔⇔⟹⟸⟺⟶⟵↦⇌∈∉∋⊂⊆⊃⊇⊊⊋⊨⊢∣∤∥⊥∴∵") | {"=\u0338", "∈\u0338"}
BINARY = set("+−±∓×⋅·÷∗⋆∘∙⊕⊖⊗⊙⊎∪∩∖∧∨")
SIGNS = set("+−±∓¬")
OPEN, CLOSE = set("([{⟨⌊⌈"), set(")]}⟩⌋⌉")
ACCENT = {"^": "\u0302", "¯": "\u0305", "→": "\u20d7", "˙": "\u0307", "¨": "\u0308", "~": "\u0303", "ˇ": "\u030c", "˘": "\u0306",
          "´": "\u0301", "`": "\u0300", "˚": "\u030a"}
DOUBLE = dict(zip("CHNPQRZ", "ℂℍℕℙℚℝℤ", strict=True))
RAISED = str.maketrans("0123456789+−=()abcdefghijklmnoprstuvwxyzT", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻᵀ")
LOWERED = str.maketrans("0123456789+−=()aehijklmnoprstuvx", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ")


# ---- What both need ----------------------------------------------------------------------------
def _flat(nodes: Sequence[Node]) -> list[Node]:
    """Without groups that only hold one thing together, and with what `\\mathrm{…}` and the like say about it."""
    out: list[Node] = []
    for node in nodes:
        if node.tag in ("math", "semantics"):
            out += _flat(node.children)
        elif node.tag == "mrow" and len(node.children) == 1:
            out += _flat(node.children)
        elif node.tag != "annotation":
            out.append(node)
    return out


def _word(node: Node) -> str:
    return node.data if node.tag in ("mi", "mo", "mn", "mtext") else ""


def _large(node: Node) -> bool:
    return node.tag == "mo" and node.data in SUM


def _limit(node: Node) -> bool:
    return node.tag == "mi" and node.data in LIMIT_FUNCTIONS


def _scripted(node: Node) -> tuple[Node, list[Node], list[Node]] | None:
    """(base, below, above) of anything with a script or a limit."""
    if node.tag not in ("msub", "msup", "msubsup"):
        return None
    base, *rest = node.children
    base = (_flat([base]) or [base])[0] if len(_flat([base])) < 2 else base
    below = [rest[0]] if node.tag != "msup" else []
    above = [rest[-1]] if node.tag != "msub" else []
    return base, below, above


def _space(node: Node) -> float:
    return float((node.attrs.get("width") or "0").removesuffix("em") or 0)


# ---- One line of text --------------------------------------------------------------------------
def readable(node: Node) -> str:
    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in _say(_flat([node]), False).split("\n")]
    return "\n".join(line for line in lines if line)


_NAME = re.compile(r"[A-Za-z]{2,}|[√∑∏∫∬∭∮]")  # of a function, or a sign that starts something new
_NAME_END = re.compile(r"[A-Za-z]{2,}[⁰-₎]*$")


def _say(nodes: list[Node], tight: bool) -> str:
    """`tight`: inside a script, without spaces around operators."""
    out = ""
    operand = False  # something stands before that an operator can belong to
    for i, node in enumerate(nodes):
        following = nodes[i + 1] if i + 1 < len(nodes) else None
        sign = _word(node) if node.tag == "mo" else ""
        if node.tag == "mspace":
            out += "" if tight or not _space(node) else "   " if _space(node) >= 1 else " "
            continue
        if sign and not _large(node):
            if sign in RELATIONS or sign in BINARY or sign == ":":
                binary = operand or sign in RELATIONS
                out += sign if tight or not binary else f" {sign} "
                operand = False
            elif sign in (",", ";"):
                number = re.search(r"\d$", out) and following is not None and following.tag == "mn"
                out += sign if tight or number else sign + " "
                operand = False
            else:
                out += sign
                operand = sign not in OPEN and not (sign in "|‖" and not operand)
            continue
        text = _atom(node, tight)
        if node.tag == "mfrac" and node.attrs.get("linethickness") != "0" and not tight:
            beside = following is not None and following.tag != "mspace" and (following.tag != "mo" or _word(following) in OPEN or _large(following))
            if beside or (operand and re.search(r"[\w)⁰-₎]$", out)):
                text = f"({text.replace(' / ', '/')}) "
        beside = not tight and node.tag != "mtext" and i and nodes[i - 1].tag != "mtext"
        if beside and (_NAME.match(text) and re.search(r"[\w)⁰-₎]$", out) or _NAME_END.search(out) and re.match(r"[\w√]", text)):
            out += " "  # "2 sin x"
        out += text
        operand = not (_large(node) or node.tag == "mtext" and not text.strip())
    return out


def _simple(text: str) -> bool:
    return bool(re.fullmatch(r"∂?[\w.,°′%\u0300-\u036f\u20d0-\u20ff⁰-₎]*!?|\([^()]*\)|[−+]?[\d.,]+", text))


def _script(text: str, signs: dict[int, int], mark: str) -> str:
    text = text.strip()
    if not text:
        return ""
    if mark == "^" and text in ("∘", "°"):
        return "°"
    if re.fullmatch("[′]+", text):
        return text
    letters = re.sub(r"[\d+−=(),]", "", text)
    if all(ord(c) in signs or c == "," for c in text) and len(letters) <= 2:
        return text.translate(signs)
    alone = re.fullmatch(r"\w|[A-Za-z]{3,}|\d+(?:[.,]\d+)?|\([^()]*\)", text)
    return mark + (text if alone else f"({text})")


def _atom(node: Node, tight: bool) -> str:
    tag, inside = node.tag, node.children
    if tag in ("mi", "mn", "mo", "mtext"):
        return node.data
    if tag == "mrow":
        return _group(node, tight)
    if tag == "mstyle":
        text = _say(_flat(inside), tight)
        return "".join(DOUBLE.get(c, c) for c in text) if node.attrs.get("mathvariant") == "double-struck" else text
    if tag == "mfrac":
        top, bottom = (_say(_flat([part]), tight).strip() for part in inside)
        if node.attrs.get("linethickness") == "0":
            return f"{top} {msg('office.choose')} {bottom}"
        top, bottom = (text if _simple(text) else f"({text})" for text in (top, bottom))
        return f"{top}/{bottom}" if tight else f"{top} / {bottom}"
    if tag in ("msqrt", "mroot"):
        text = _say(_flat(inside[:1]), tight).strip()
        index = _script(_say(_flat(inside[1:]), True), RAISED, "") if tag == "mroot" else ""
        return f"{index}√{text if _simple(text) else f'({text})'}"
    if found := _scripted(node):
        base, below, above = found
        low, high = (_say(_flat(part), True).strip() for part in (below, above))
        if _large(base) or _limit(base):
            limits = " … ".join(filter(None, (_say(_flat(below), False).strip(), _say(_flat(above), False).strip())))
            return f"{_word(base)} ({limits}) "
        text = _atom(base, tight).strip() if base.tag != "mrow" else _group(base, tight).strip()
        if text and not _simple(text) and _word(base) == "" and not re.fullmatch(r"[(\[{|‖⌊⌈⟨].*[)\]}|‖⌋⌉⟩]", text, re.S):
            text = f"({text})"
        return text + _script(low, LOWERED, "_") + _script(high, RAISED, "^")
    if tag in ("mover", "munder", "munderover"):
        base = _say(_flat(inside[:1]), tight).strip()
        mark = "".join(_word(n) for n in _flat(inside[1:2]))
        if node.attrs.get("accent") and mark in ACCENT:
            sign = ACCENT[mark]
            return "".join(c + sign for c in base) if mark == "¯" else base + sign
        if mark in ("⏞", "⏟", "_"):
            return base
        marks = " … ".join(filter(None, (_say(_flat([part]), True).strip() for part in inside[1:])))
        arrow = base in RELATIONS
        return (f" {base} " if arrow else base + " ") + (f"({marks}) " if marks else "")
    if tag == "mtable":
        return "\n".join(_rows(node, tight)) if not tight else ", ".join(_rows(node, tight))
    return _say(_flat(inside), tight)


def _rows(node: Node, tight: bool, between: str = " ") -> list[str]:
    return [between.join(filter(None, (_say(_flat([cell]), tight).strip().rstrip(",") for cell in row.children))) for row in node.children]


def _group(node: Node, tight: bool) -> str:
    table = next((n for n in node.children if n.tag == "mtable"), None)
    if table is None or len(node.children) > 3 or not any(n.tag == "mo" for n in node.children):
        return _say(_flat(node.children), tight)
    first, last = (_word(n) if n.tag == "mo" else "" for n in (node.children[0], node.children[-1]))
    cases = not (first and last)
    return f"{first}{' ' if cases else ''}{'; '.join(_rows(table, tight, ', '))}{last}"


def source_text(tex: str) -> str:
    """TeX that `tex_math` cannot read, without its commands."""
    def command(found: re.Match[str]) -> str:
        name = found[1]
        return SPACES.get(name) and " " or GREEK.get(name) or OPERATORS.get(name) or LARGE_OPS.get(name) or ("" if len(name) == 1 else f" {name} ")

    text = re.sub(r"\\(?:begin|end)\{[^{}]*\}(?:\[[^\]]*\]|\{[^{}]*\})?|\\(?:left|right|displaystyle|limits|hline)(?![A-Za-z])", " ", tex)
    text = re.sub(r"\\\\(?:\[[^\]]*\])?", "\n", text)
    text = re.sub(r"\\(?:text|mathrm|mathbf|operatorname|textbf|textit)\s*\{([^{}]*)\}", r"\1", text)
    for _ in range(4):
        text = re.sub(r"\\[dtc]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"(\1) / (\2)", text)
    text = re.sub(r"\\[A-Za-z]+\s*(?=\{)", " ", text)  # says how the group behind it looks
    text = re.sub(r"\\([A-Za-z]+|.)", command, text)
    text = re.sub(r"(?<!\\)[{}$&]", " ", re.sub(r"\{([.,])\}", r"\1", text))
    return "\n".join(line for part in text.split("\n") if (line := " ".join(part.split())))


# ---- Word --------------------------------------------------------------------------------------
FONT = '<w:rPr><w:rFonts w:ascii="Cambria Math" w:hAnsi="Cambria Math"/></w:rPr>'
VARIANTS = {"normal": '<m:sty m:val="p"/>', "bold": '<m:sty m:val="b"/>', "italic": '<m:sty m:val="i"/>', "double-struck": '<m:scr m:val="double-struck"/><m:sty m:val="p"/>',
            "script": '<m:scr m:val="script"/><m:sty m:val="p"/>', "fraktur": '<m:scr m:val="fraktur"/><m:sty m:val="p"/>',
            "sans-serif": '<m:scr m:val="sans-serif"/><m:sty m:val="p"/>', "monospace": '<m:scr m:val="monospace"/><m:sty m:val="p"/>'}
EMPTY = "\u200b"  # Word shows a dotted box where nothing stands


def omml(node: Node, display: bool) -> str:
    """The formula as a part of a Word paragraph."""
    inside = f"<m:oMath>{_set(_flat([node]), '')}</m:oMath>"
    return f"<m:oMathPara>{inside}</m:oMathPara>" if display else inside


def _run(text: str, look: str) -> str:
    text = re.sub(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", text)
    return f'<m:r>{f"<m:rPr>{look}</m:rPr>" if look else ""}{FONT}<m:t xml:space="preserve">{escape(text)}</m:t></m:r>' if text else ""


def _part(tag: str, nodes: Sequence[Node], look: str) -> str:
    return f"<m:{tag}>{_set(_flat(nodes), look) or _run(EMPTY, '')}</m:{tag}>"


def _set(nodes: list[Node], look: str) -> str:
    out: list[str] = []
    text, style = "", ""

    def flush() -> None:
        nonlocal text
        out.append(_run(text, style))
        text = ""

    i = 0
    while i < len(nodes):
        node = nodes[i]
        i += 1
        plain, own = None, look
        if node.tag in ("mi", "mn", "mo") and not _large(node):
            plain = node.data
            if node.tag == "mi" and len(plain) > 1 and not look:
                own = VARIANTS["normal"]  # "sin"
        elif node.tag == "mtext":
            plain, own = node.data, "<m:nor/>"
        elif node.tag == "mspace":
            wide = _space(node)
            plain, own = "\u2003" * round(wide) if wide >= 1 else "\u2005" if wide > 0.2 else "\u2009" if wide else "", style
        if plain is not None:
            if node.tag == "mo" and plain in OPEN and (end := _closing(nodes, i)) is not None and any(map(_tall, nodes[i:end])):
                flush()
                out.append(_brackets(plain, nodes[i:end], nodes[end].data, look))
                i = end + 1
                continue
            if own != style:
                flush()
                style = own
            text += plain
            continue
        flush()
        base = _scripted(node)
        if _large(node) or (base and _large(base[0])):
            # what belongs to the sum stands in it, up to the next relation
            end = next((n for n in range(i, len(nodes)) if _word(nodes[n]) in RELATIONS and nodes[n].tag == "mo" or _word(nodes[n]) in CLOSE), len(nodes))
            out.append(_sum(node if _large(node) else base[0], *(base[1:] if base else ([], [])), nodes[i:end], look))
            i = end
        else:
            out.append(_element(node, look))
    flush()
    return "".join(out)


def _tall(node: Node) -> bool:
    return node.tag in ("mfrac", "mtable", "mover", "munder", "munderover") or _large(node) or any(map(_tall, node.children))


def _closing(nodes: list[Node], start: int) -> int | None:
    depth = 0
    for n in range(start, len(nodes)):
        sign = _word(nodes[n]) if nodes[n].tag == "mo" else ""
        if sign in OPEN:
            depth += 1
        elif sign in CLOSE:
            if not depth:
                return n
            depth -= 1
    return None


def _brackets(opening: str, inside: Sequence[Node], closing: str, look: str) -> str:
    return (f"<m:d><m:dPr><m:begChr m:val={quoteattr(opening)}/><m:endChr m:val={quoteattr(closing)}/></m:dPr>"
            f"{_part('e', inside, look)}</m:d>")


def _sum(sign: Node, below: Sequence[Node], above: Sequence[Node], inside: list[Node], look: str) -> str:
    place = "subSup" if sign.data in "∫∬∭∮" else "undOvr"
    hidden = "".join(f'<m:{name}Hide m:val="1"/>' for name, part in (("sub", below), ("sup", above)) if not part)
    limits = "".join(_part(name, part, look) if part else f"<m:{name}/>" for name, part in (("sub", below), ("sup", above)))
    return (f'<m:nary><m:naryPr><m:chr m:val="{sign.data}"/><m:limLoc m:val="{place}"/>{hidden}</m:naryPr>{limits}'
            f"{_part('e', inside, look)}</m:nary>")


def _element(node: Node, look: str) -> str:
    tag, inside = node.tag, node.children
    if tag == "mrow":
        marks = [n for n in (inside[:1] + inside[-1:]) if n.tag == "mo"]
        if len(inside) > 1 and inside[0].tag == "mo" and inside[0].attrs.get("stretchy") == "true" and len(marks) == 2 and len(inside) > 2:
            return _brackets(inside[0].data, inside[1:-1], inside[-1].data, look)
        if any(n.tag == "mtable" for n in inside) and len(inside) == 2:  # cases: a bracket on one side only
            first = inside[0].tag == "mo"
            return _brackets(inside[0].data if first else "", inside[1:] if first else inside[:1], "" if first else inside[1].data, look)
        return _set(_flat(inside), look)
    if tag == "mstyle":
        return _set(_flat(inside), VARIANTS.get(node.attrs.get("mathvariant") or "", look))
    if tag == "mfrac":
        kind = '<m:fPr><m:type m:val="noBar"/></m:fPr>' if node.attrs.get("linethickness") == "0" else ""
        return f"<m:f>{kind}{_part('num', inside[:1], look)}{_part('den', inside[1:], look)}</m:f>"
    if tag == "msqrt":
        return f'<m:rad><m:radPr><m:degHide m:val="1"/></m:radPr><m:deg/>{_part("e", inside, look)}</m:rad>'
    if tag == "mroot":
        return f"<m:rad>{_part('deg', inside[1:], look)}{_part('e', inside[:1], look)}</m:rad>"
    if found := _scripted(node):
        base, below, above = found
        if _limit(base):
            text = _part("e", [base], look)
            if below:
                text = f"<m:limLow>{text}{_part('lim', below, look)}</m:limLow>"
            if above:
                text = f"<m:limUpp>{f'<m:e>{text}</m:e>' if below else text}{_part('lim', above, look)}</m:limUpp>"
            return text
        name = "sSubSup" if below and above else "sSub" if below else "sSup"
        return (f"<m:{name}>{_part('e', [base], look)}" + (_part("sub", below, look) if below else "")
                + (_part("sup", above, look) if above else "") + f"</m:{name}>")
    if tag in ("mover", "munder"):
        mark = "".join(_word(n) for n in _flat(inside[1:]))
        if node.attrs.get("accent") and mark in ACCENT:
            if mark == "¯" and len(readable(inside[0])) > 1:
                return f'<m:bar><m:barPr><m:pos m:val="top"/></m:barPr>{_part("e", inside[:1], look)}</m:bar>'
            return f'<m:acc><m:accPr><m:chr m:val="{ACCENT[mark]}"/></m:accPr>{_part("e", inside[:1], look)}</m:acc>'
        if mark == "_":
            return f'<m:bar><m:barPr><m:pos m:val="bot"/></m:barPr>{_part("e", inside[:1], look)}</m:bar>'
        if mark in ("⏞", "⏟"):
            place = f'<m:groupChrPr><m:chr m:val="{mark}"/><m:pos m:val="top"/><m:vertJc m:val="bot"/></m:groupChrPr>' if mark == "⏞" else ""
            return f"<m:groupChr>{place}{_part('e', inside[:1], look)}</m:groupChr>"
        name = "limUpp" if tag == "mover" else "limLow"
        return f"<m:{name}>{_part('e', inside[:1], look)}{_part('lim', inside[1:], look)}</m:{name}>"
    if tag == "munderover":
        low = f"<m:limLow>{_part('e', inside[:1], look)}{_part('lim', inside[1:2], look)}</m:limLow>"
        return f"<m:limUpp><m:e>{low}</m:e>{_part('lim', inside[2:], look)}</m:limUpp>"
    if tag == "mtable":
        return _matrix(node, look)
    if tag == "menclose":
        strike = "" if node.attrs.get("notation") == "box" else (
            '<m:borderBoxPr><m:hideTop m:val="1"/><m:hideBot m:val="1"/><m:hideLeft m:val="1"/><m:hideRight m:val="1"/>'
            '<m:strikeBLTR m:val="1"/></m:borderBoxPr>')
        return f"<m:borderBox>{strike}{_part('e', inside, look)}</m:borderBox>"
    return _set(_flat(inside), look)


def _matrix(node: Node, look: str) -> str:
    sides = [re.sub(r".*:", "", cell.attrs.get("style") or "center") for cell in node.children[0].children]
    # equations one below the other: the columns stand close, so that "a" and "= b" stay one line
    close = '<m:cGpRule m:val="3"/><m:cGp m:val="60"/>' if sides[:2] == ["right", "left"] else ""
    columns = "".join(f'<m:mc><m:mcPr><m:count m:val="1"/><m:mcJc m:val="{side}"/></m:mcPr></m:mc>' for side in sides)
    rows = "".join("<m:mr>" + "".join(f"<m:e>{_set(_flat([cell]), look)}</m:e>" for cell in row.children) + "</m:mr>" for row in node.children)
    return f'<m:m><m:mPr><m:plcHide m:val="1"/>{close}<m:mcs>{columns}</m:mcs></m:mPr>{rows}</m:m>'
