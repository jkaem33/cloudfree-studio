"""TeX formulas as MathML, for the texts Studio renders itself (`markdown_html.py`) and the Office files (`office_math.py`).

Covers what answers use: letters, numbers, operators, super- and subscripts, fractions, roots, sums and integrals,
Greek letters, accents, brackets that grow, matrices, cases and equations over several lines. A formula with anything
else raises `Unsupported`; `math_html` then shows its source, `office_math.source_text` a readable form of it.
"""

from __future__ import annotations

import html
import re


def esc(text: str) -> str:
    return html.escape(text, quote=True)


class Unsupported(Exception):
    """TeX outside the subset: the caller falls back to the source."""


GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ϵ", "varepsilon": "ε", "zeta": "ζ",
    "eta": "η", "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν",
    "xi": "ξ", "pi": "π", "varpi": "ϖ", "rho": "ρ", "varrho": "ϱ", "sigma": "σ", "varsigma": "ς", "tau": "τ",
    "upsilon": "υ", "phi": "ϕ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ",
    "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    # letters that are no Greek ones but behave the same
    "ell": "ℓ", "hbar": "ℏ", "Re": "ℜ", "Im": "ℑ", "aleph": "ℵ", "wp": "℘", "imath": "ı", "jmath": "ȷ",
}
OPERATORS = {
    "cdot": "⋅", "times": "×", "div": "÷", "pm": "±", "mp": "∓", "ast": "∗", "star": "⋆", "circ": "∘", "bullet": "∙",
    "oplus": "⊕", "ominus": "⊖", "otimes": "⊗", "odot": "⊙", "dagger": "†", "dag": "†", "uplus": "⊎", "diamond": "⋄",
    "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "neq": "≠", "ne": "≠", "approx": "≈", "sim": "∼", "lt": "<", "gt": ">",
    "leqslant": "⩽", "geqslant": "⩾", "lesssim": "≲", "gtrsim": "≳", "cong": "≅", "doteq": "≐", "asymp": "≍",
    "coloneqq": "≔", "triangleq": "≜", "prec": "≺", "succ": "≻", "preceq": "⪯", "succeq": "⪰",
    "simeq": "≃", "equiv": "≡", "propto": "∝", "ll": "≪", "gg": "≫",
    "to": "→", "rightarrow": "→", "leftarrow": "←", "gets": "←", "Rightarrow": "⇒", "Leftarrow": "⇐",
    "leftrightarrow": "↔", "Leftrightarrow": "⇔", "implies": "⟹", "impliedby": "⟸", "iff": "⟺", "mapsto": "↦",
    "longrightarrow": "⟶", "longleftarrow": "⟵", "Longrightarrow": "⟹", "Longleftarrow": "⟸", "Longleftrightarrow": "⟺",
    "uparrow": "↑", "downarrow": "↓", "updownarrow": "↕", "Uparrow": "⇑", "Downarrow": "⇓", "nearrow": "↗", "searrow": "↘",
    "rightleftharpoons": "⇌", "rightharpoonup": "⇀", "hookrightarrow": "↪",
    "in": "∈", "notin": "∉", "ni": "∋", "subset": "⊂", "subseteq": "⊆", "supset": "⊃", "supseteq": "⊇",
    "subsetneq": "⊊", "supsetneq": "⊋", "cup": "∪", "cap": "∩", "setminus": "∖", "emptyset": "∅", "varnothing": "∅",
    "complement": "∁", "forall": "∀", "exists": "∃", "nexists": "∄", "neg": "¬", "lnot": "¬", "top": "⊤", "bot": "⊥",
    "land": "∧", "lor": "∨", "wedge": "∧", "vee": "∨", "models": "⊨", "vdash": "⊢", "partial": "∂", "nabla": "∇", "infty": "∞",
    "ldots": "…", "cdots": "⋯", "dots": "…", "dotsc": "…", "dotsb": "⋯", "vdots": "⋮", "ddots": "⋱", "prime": "′", "degree": "°",
    "angle": "∠", "triangle": "△", "square": "□", "blacksquare": "■", "perp": "⊥", "parallel": "∥", "mid": "∣", "nmid": "∤",
    "therefore": "∴", "because": "∵", "checkmark": "✓", "colon": ":", "surd": "√",
    "langle": "⟨", "rangle": "⟩", "lfloor": "⌊", "rfloor": "⌋", "lceil": "⌈", "rceil": "⌉", "vert": "|", "Vert": "‖",
    "lvert": "|", "rvert": "|", "lVert": "‖", "rVert": "‖", "lbrace": "{", "rbrace": "}", "lbrack": "[", "rbrack": "]",
    "backslash": "\\", "{": "{", "}": "}", "|": "‖", "%": "%", "#": "#", "&": "&", "_": "_", "$": "$",
}
SIGNS = {*OPERATORS.values(), "−", "·"}  # a model also writes them as they are: "a ≤ b"
LARGE_OPS = {"sum": "∑", "prod": "∏", "int": "∫", "iint": "∬", "iiint": "∭", "oint": "∮", "bigcup": "⋃",
             "bigcap": "⋂", "coprod": "∐", "bigoplus": "⨁", "bigotimes": "⨂", "bigvee": "⋁", "bigwedge": "⋀"}
FUNCTIONS = {"sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh", "coth",
             "log", "ln", "lg", "exp", "lim", "max", "min", "sup", "inf", "det", "gcd", "deg", "dim", "ker", "hom",
             "arg", "Pr", "mod", "bmod"}
LIMIT_FUNCTIONS = {"lim", "max", "min", "sup", "inf", "lim sup", "lim inf", "arg max", "arg min"}
SPACES = {",": "0.1667em", ":": "0.2222em", ">": "0.2222em", ";": "0.2778em", "quad": "1em", "qquad": "2em", " ": "0.25em",
          "!": "0em", "thinspace": "0.1667em", "enspace": "0.5em", "space": "0.25em"}
ACCENTS = {"hat": "^", "bar": "¯", "vec": "→", "dot": "˙", "ddot": "¨", "tilde": "~", "overline": "¯", "widehat": "^",
           "widetilde": "~", "overrightarrow": "→", "check": "ˇ", "breve": "˘", "acute": "´", "grave": "`", "mathring": "˚"}
FONTS = {"mathrm": "normal", "mathbf": "bold", "mathit": "italic", "mathbb": "double-struck",
         "mathcal": "script", "mathscr": "script", "mathfrak": "fraktur", "mathsf": "sans-serif", "mathtt": "monospace",
         "boldsymbol": "bold", "bm": "bold", "pmb": "bold"}
IGNORED = {"big", "Big", "bigg", "Bigg", "bigl", "bigr", "bigm", "Bigl", "Bigr", "Bigm", "biggl", "biggr", "Biggl", "Biggr",
           "displaystyle", "limits", "nolimits", "textstyle", "scriptstyle", "scriptscriptstyle", "nonumber", "notag", "hline", "right",
           "displaylimits", "centering", "allowbreak", "nobreak", "protect"}
TEXTS = {"text", "textrm", "textit", "textbf", "textsf", "texttt", "textnormal", "mbox", "hbox", "emph"}
# environments over several rows and what stands around them; the letters say how the columns are aligned, the last ones repeat
FENCED = {"matrix": ("", ""), "smallmatrix": ("", ""), "pmatrix": ("(", ")"), "bmatrix": ("[", "]"), "Bmatrix": ("{", "}"),
          "vmatrix": ("|", "|"), "Vmatrix": ("‖", "‖"), "cases": ("{", ""), "dcases": ("{", ""), "rcases": ("", "}"), "array": ("", "")}
ROWS = {"aligned": "rl", "align": "rl", "alignat": "rl", "alignedat": "rl", "split": "rl", "eqnarray": "rcl",
        "gathered": "c", "gather": "c", "equation": "c", "multline": "c"}
TALL = re.compile(r"<(?:mfrac|mtable|munder|mover|msqrt|mroot)|largeop")
MATH_MAX = 2000
CELLS_MAX = 400
_COMMA = re.compile(r"\{([.,])\}(?=\d)")  # "1064{,}60": a decimal comma without the space TeX puts behind a comma


def math_html(tex: str, display: bool) -> str:
    """MathML for a TeX subset, else the TeX source as <code class="math">."""
    tex = tex.strip()
    if not tex:
        return ""
    try:
        if len(tex) > MATH_MAX:
            raise Unsupported("too long")
        body = _TexParser(tex).parse()
    except (Unsupported, IndexError, RecursionError):
        cls = "math math-display" if display else "math"
        code = f'<code class="{cls}">{esc(tex)}</code>'
        return f'<div class="math-block">{code}</div>' if display else code
    attr = ' display="block"' if display else ""
    return (
        f'<math xmlns="http://www.w3.org/1998/Math/MathML"{attr}><semantics><mrow>{body}</mrow>'
        f'<annotation encoding="application/x-tex">{esc(tex)}</annotation></semantics></math>'
    )


class _TexParser:
    def __init__(self, tex: str) -> None:
        self.s = tex
        self.i = 0
        self.depth = 0

    def parse(self) -> str:
        rows = self._rows(None, "c")
        if self.i < len(self.s):
            raise Unsupported("trailing")
        return rows

    def _skip_ws(self) -> None:
        while self.i < len(self.s) and self.s[self.i].isspace():
            self.i += 1

    def _at(self, text: str) -> bool:
        """The text stands here, as a whole command."""
        end = self.i + len(text)
        return self.s.startswith(text, self.i) and not (text[-1:].isalpha() and self.s[end:end + 1].isalpha())

    def _row(self, end: str | None, stops: tuple[str, ...] = ()) -> str:
        """Up to `end`, which is taken, or one of `stops`, which is left."""
        parts: list[str] = []
        while True:
            self._skip_ws()
            if self.i >= len(self.s):
                if end is not None:
                    raise Unsupported("unclosed group")
                break
            if end is not None and self._at(end):
                self.i += len(end)
                break
            if any(self._at(stop) for stop in stops):
                break
            if self.s[self.i] == "}":
                raise Unsupported("stray brace")
            atom = self._atom()
            if atom is None:
                continue
            parts.append(self._scripts(atom))
        return "".join(parts)

    def _rows(self, end: str | None, align: str) -> str:
        """Rows with cells, up to `end`. One row with one cell is that cell."""
        table: list[list[str]] = [[]]
        stops = ("\\\\", "\\cr", "\\newline", *(("&", end) if end else ()))
        while True:
            table[-1].append(self._row(None, stops))
            if sum(map(len, table)) > CELLS_MAX:
                raise Unsupported("too many cells")
            if self.i >= len(self.s):
                if end:
                    raise Unsupported("unclosed environment")
                break
            if end and self._at(end):
                self.i += len(end)
                break
            if self.s[self.i] == "&":
                self.i += 1
                continue
            self.i += 2 if self.s.startswith("\\\\", self.i) else 3 if self._at("\\cr") else 8
            if gap := re.compile(r"\*?\s*\[[^\]\s]{1,12}\]").match(self.s, self.i):  # "\\[4pt]"
                self.i = gap.end()
            table.append([])
        if len(table) > 1 and not any(table[-1]):
            table.pop()
        if len(table) == 1 and len(table[0]) == 1 and align == "c":
            return table[0][0]
        most = max(map(len, table))
        sides = [{"l": "left", "r": "right"}.get(align[n] if n < len(align) else align[n % len(align)], "center") for n in range(most)]
        rows = "".join("<mtr>" + "".join(f'<mtd style="text-align:{side}">{cell}</mtd>' for cell, side in zip(row + [""] * (most - len(row)), sides, strict=True))
                       + "</mtr>" for row in table)
        return f'<mtable displaystyle="true">{rows}</mtable>'

    def _scripts(self, base: str) -> str:
        sub = sup = None
        marks = ""
        while True:
            self._skip_ws()
            if self.i >= len(self.s):
                break
            c = self.s[self.i]
            if c == "^" and (sup is None or marks):
                self.i += 1
                sup = f"<mrow>{marks}{self._argument()}</mrow>" if marks else self._argument()
                marks = ""
            elif c == "_" and sub is None:
                self.i += 1
                sub = self._argument()
            elif c == "'" and sup is None:
                primes = 0
                while self.i < len(self.s) and self.s[self.i] == "'":
                    primes += 1
                    self.i += 1
                sup = marks = "<mo>" + "′" * primes + "</mo>"
            elif c == "\\" and (self._at("\\limits") or self._at("\\nolimits")):
                self.i += len("\\limits") if self._at("\\limits") else len("\\nolimits")
            else:
                break
        if sub is not None and sup is not None:
            return f"<msubsup>{base}{sub}{sup}</msubsup>"
        if sub is not None:
            return f"<msub>{base}{sub}</msub>"
        if sup is not None:
            return f"<msup>{base}{sup}</msup>"
        return base

    def _argument(self) -> str:
        """One argument: {group} or a single atom, wrapped in mrow."""
        self._skip_ws()
        if self.i >= len(self.s):
            raise Unsupported("missing argument")
        if self.s[self.i] == "{":
            self.i += 1
            return f"<mrow>{self._group_body()}</mrow>"
        if self.s[self.i].isdigit():  # "\frac12" is 1/2
            self.i += 1
            return f"<mrow><mn>{self.s[self.i - 1]}</mn></mrow>"
        atom = self._atom()
        if atom is None:
            raise Unsupported("empty argument")
        return f"<mrow>{atom}</mrow>"

    def _group_body(self, end: str = "}") -> str:
        self.depth += 1
        if self.depth > 40:
            raise Unsupported("too deep")
        try:
            return self._row(end=end)
        finally:
            self.depth -= 1

    def _raw_group(self) -> str:
        """{text} as raw text (for \\text)."""
        self._skip_ws()
        if self.i >= len(self.s) or self.s[self.i] != "{":
            raise Unsupported("expected {")
        depth = 0
        start = self.i + 1
        while self.i < len(self.s):
            c = self.s[self.i]
            if c == "\\":
                self.i += 2
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    text = self.s[start:self.i]
                    self.i += 1
                    return text
            self.i += 1
        raise Unsupported("unclosed text")

    def _option(self) -> str | None:
        """[…] behind a command."""
        self._skip_ws()
        if self.i >= len(self.s) or self.s[self.i] != "[":
            return None
        end = self.s.find("]", self.i)
        if end == -1:
            raise Unsupported("unclosed option")
        text = self.s[self.i + 1:end]
        self.i = end + 1
        return text

    def _fence(self) -> str:
        """The bracket behind \\left, \\right and \\middle; "" for a dot."""
        self._skip_ws()
        c = self.s[self.i]
        if c == "\\":
            found = re.compile(r"\\([A-Za-z]+|.)").match(self.s, self.i)
            if not found or found[1] not in OPERATORS:
                raise Unsupported("fence")
            self.i = found.end()
            return OPERATORS[found[1]]
        self.i += 1
        if c not in "()[]|/.<>":
            raise Unsupported("fence")
        return {".": "", "<": "⟨", ">": "⟩"}.get(c, c)

    def _left(self) -> str:
        """\\left( … \\right): the brackets grow with what stands between them."""
        opening = self._fence()
        parts = [self._until_right()]
        while self._at("\\middle"):
            self.i += len("\\middle")
            parts += [f'<mo stretchy="true">{esc(self._fence())}</mo>', self._until_right()]
        self.i += len("\\right")
        return _fenced(opening, "".join(parts), self._fence())

    def _until_right(self) -> str:
        self.depth += 1
        if self.depth > 40:
            raise Unsupported("too deep")
        row = self._row(None, ("\\right", "\\middle"))
        self.depth -= 1
        if self.i >= len(self.s):
            raise Unsupported("no right")
        return row

    def _environment(self) -> str:
        name = self._raw_group().strip()
        plain = name.rstrip("*")
        align = ROWS.get(plain, "c")
        if plain == "array":
            self._option()
            align = re.sub(r"[^lcr]", "", re.sub(r"[@!pmb>]\{[^{}]*\}", "", self._raw_group())) or "c"
        elif plain in ("alignat", "alignedat"):
            self._raw_group()
        elif plain in ("cases", "dcases", "rcases"):
            align = "ll"
        elif plain not in FENCED and plain not in ROWS:
            raise Unsupported(f"environment {name}")
        self.depth += 1
        if self.depth > 40:
            raise Unsupported("too deep")
        rows = self._rows("\\end{" + name + "}", align)
        self.depth -= 1
        return _fenced(FENCED[plain][0], rows, FENCED[plain][1]) if plain in FENCED else rows

    def _atom(self) -> str | None:
        s = self.s
        c = s[self.i]
        if c == "{":
            self.i += 1
            return f"<mrow>{self._group_body()}</mrow>"
        if c == "\\":
            return self._command()
        if c.isdigit() or (c == "." and self.i + 1 < len(s) and s[self.i + 1].isdigit()):
            number = ""
            while self.i < len(s):
                if comma := _COMMA.match(s, self.i):
                    number += comma[1]
                    self.i = comma.end()
                elif s[self.i].isdigit() or (s[self.i] == "." and self.i + 1 < len(s) and s[self.i + 1].isdigit()):
                    number += s[self.i]
                    self.i += 1
                else:
                    break
            return f"<mn>{esc(number)}</mn>"
        if c.isalpha():
            self.i += 1
            return f"<mi>{esc(c)}</mi>"
        if c in "+-=<>()[]|,;:!/.*?%@#\"`":
            self.i += 1
            ch = {"-": "−", "*": "∗"}.get(c, c)
            if c in "()[]|":
                return f'<mo stretchy="false">{esc(ch)}</mo>'
            return f"<mo>{esc(ch)}</mo>"
        if c in "&~":
            if c == "&":
                raise Unsupported("alignment")
            self.i += 1
            return '<mspace width="0.25em"></mspace>'
        if ord(c) > 127:
            self.i += 1
            if c in LARGE_OPS.values():
                return f'<mo largeop="true">{c}</mo>'
            return f"<mo>{c}</mo>" if c in SIGNS else f"<mi>{esc(c)}</mi>"
        raise Unsupported(f"char {c!r}")

    def _command(self) -> str | None:
        s = self.s
        self.i += 1
        if self.i >= len(s):
            raise Unsupported("lone backslash")
        if not s[self.i].isalpha():
            name = s[self.i]
            self.i += 1
        else:
            j = self.i
            while j < len(s) and s[j].isalpha():
                j += 1
            name = s[self.i:j]
            self.i = j
        if name == "\\":
            raise Unsupported("line break")
        if name in SPACES:
            return f'<mspace width="{SPACES[name]}"></mspace>'
        if name in IGNORED:
            return None
        if name in GREEK:
            return f"<mi>{GREEK[name]}</mi>"
        if name in OPERATORS:
            return f"<mo>{esc(OPERATORS[name])}</mo>"
        if name in LARGE_OPS:
            return f'<mo largeop="true">{LARGE_OPS[name]}</mo>'
        if name in FUNCTIONS:
            return f"<mi>{'mod' if name == 'bmod' else name}</mi>"
        if name in ("limsup", "liminf"):
            return f"<mi>lim {name[3:]}</mi>"
        if name in ("frac", "dfrac", "tfrac", "cfrac"):
            num = self._argument()
            den = self._argument()
            return f"<mfrac>{num}{den}</mfrac>"
        if name in ("binom", "dbinom", "tbinom"):
            top = self._argument()
            bottom = self._argument()
            return (f'<mrow><mo>(</mo><mfrac linethickness="0">{top}{bottom}</mfrac><mo>)</mo></mrow>')
        if name == "sqrt":
            index = self._option()
            if index is not None:
                inside = _TexParser(index).parse()
                return f"<mroot>{self._argument()}<mrow>{inside}</mrow></mroot>"
            return f"<msqrt>{self._argument()}</msqrt>"
        if name == "left":
            return self._left()
        if name == "begin":
            return self._environment()
        if name in TEXTS:
            return f"<mtext>{esc(_text(self._raw_group()))}</mtext>"
        if name in ("operatorname", "mathop"):
            if self._at("*"):
                self.i += 1
            return f"<mi>{esc(_text(self._raw_group()))}</mi>"
        if name in FONTS:
            return f'<mstyle mathvariant="{FONTS[name]}">{self._argument()}</mstyle>'
        if name in ACCENTS:
            return f'<mover accent="true">{self._argument()}<mo>{ACCENTS[name]}</mo></mover>'
        if name in ("overbrace", "underbrace", "underline"):
            tag, mark = {"overbrace": ("mover", "⏞"), "underbrace": ("munder", "⏟"), "underline": ("munder", "_")}[name]
            inside = f"<{tag}>{self._argument()}<mo stretchy=\"true\">{mark}</mo></{tag}>"
            self._skip_ws()
            if name != "underline" and self.i < len(s) and s[self.i] == ("^" if name == "overbrace" else "_"):
                self.i += 1
                inside = f"<{tag}>{inside}{self._argument()}</{tag}>"
            return inside
        if name in ("overset", "stackrel", "underset"):
            mark = self._argument()
            tag = "munder" if name == "underset" else "mover"
            return f"<{tag}>{self._argument()}{mark}</{tag}>"
        if name in ("xrightarrow", "xleftarrow"):
            below = self._option()
            above = self._argument()
            arrow = f'<mo stretchy="true">{"→" if name == "xrightarrow" else "←"}</mo>'
            if below:
                return f"<munderover>{arrow}<mrow>{_TexParser(below).parse()}</mrow>{above}</munderover>"
            return f"<mover>{arrow}{above}</mover>"
        if name == "substack":
            self._skip_ws()
            if s[self.i:self.i + 1] != "{":
                raise Unsupported("expected {")
            self.i += 1
            return self._rows("}", "c")
        if name in ("boxed", "fbox"):
            return f'<menclose notation="box">{self._argument()}</menclose>'
        if name in ("cancel", "bcancel", "xcancel"):
            return f'<menclose notation="updiagonalstrike">{self._argument()}</menclose>'
        if name in ("pmod", "pod"):
            return f'<mrow><mo stretchy="false">(</mo><mi>mod</mi><mspace width="0.25em"></mspace>{self._argument()}<mo stretchy="false">)</mo></mrow>'
        if name in ("textcolor", "colorbox"):
            self._raw_group()
            return self._argument()
        if name in ("color", "label", "vspace"):
            self._raw_group()
            return None
        if name in ("hspace", "hphantom", "phantom"):
            self._raw_group()
            return '<mspace width="1em"></mspace>'
        if name == "tag":
            return f'<mspace width="2em"></mspace><mtext>({esc(_text(self._raw_group()))})</mtext>'
        if name == "not":
            following = self._atom()
            if following is None or not (sign := re.fullmatch(r"(<m[io][^>]*>)([^<&]+)(</m[io]>)", following)):
                raise Unsupported("not")
            return f"{sign[1]}{sign[2]}\u0338{sign[3]}"
        raise Unsupported(f"command {name}")


def _text(raw: str) -> str:
    """What \\text{…} shows: signs without their backslash, formulas in it without their dollars."""
    text = re.sub(r"\\[ ,:;]|~", " ", raw if "\\$" in raw else raw.replace("$", ""))
    return re.sub(r"\\([%&_#${}])", r"\1", text)


def _fenced(opening: str, inside: str, closing: str) -> str:
    stretch = "true" if TALL.search(inside) else "false"
    marks = [f'<mo stretchy="{stretch}">{esc(mark)}</mo>' if mark else "" for mark in (opening, closing)]
    return f"<mrow>{marks[0]}{inside}{marks[1]}</mrow>"
