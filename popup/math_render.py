"""Typeset LaTeX mathematics for the translation popup.

The popup renders prose with ``QTextEdit``/Markdown, which has no math
support at all: ``$\\frac{1}{2}$`` used to lose its dollar delimiters and
show raw linear text. This module parses the LaTeX subset found in book
translation output (fractions, roots, big operators with limits,
sub/superscripts, accents, delimiters, matrices) and paints it with Qt
fonts onto a transparent image, using ordinary TeX box layout: numerator
above a rule, denominator below, limits over/under a summation, scripts
raised/lowered at the side. The image is inserted inline (or as a centered
display block) and carries a linearized text alternative for Copy, so the
typeset form never replaces the words the reader may need elsewhere.

No new dependency: matplotlib is excluded from the frozen build, and a
WebEngine/KaTeX view would be a second rendering surface in a widget whose
speech, copy, and click-to-listen offsets all key off the text document.
"""
from __future__ import annotations

import math
import re
from collections import OrderedDict
from dataclasses import dataclass

from PySide6.QtCore import QRectF, QPointF, Qt
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QFontMetricsF, QImage, QPainter,
    QPainterPath, QPen,
)

_SUPERSET = frozenset("0123456789+-=()abcdefghijklmnoprstuvwxyz")
_SUBSET = frozenset("0123456789+-=()aehijklmnopstuvx")

_SYMBOLS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ",
    "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ", "eta": "η",
    "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ",
    "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π",
    "rho": "ρ", "sigma": "σ", "varsigma": "ς", "tau": "τ",
    "upsilon": "υ", "phi": "φ", "varphi": "φ", "chi": "χ",
    "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ",
    "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ",
    "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    "infty": "∞", "partial": "∂", "nabla": "∇", "angle": "∠",
    "triangle": "△", "ell": "ℓ", "hbar": "ℏ", "Re": "ℜ",
    "Im": "ℑ", "aleph": "ℵ", "wp": "℘", "prime": "′",
    "times": "×", "div": "÷", "cdot": "·", "pm": "±", "mp": "∓",
    "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "neq": "≠",
    "ne": "≠", "approx": "≈", "equiv": "≡", "sim": "∼",
    "simeq": "≃", "cong": "≅", "propto": "∝", "perp": "⊥",
    "parallel": "∥", "mid": "∣", "ast": "∗", "star": "⋆",
    "bullet": "•", "circ": "°", "degree": "°",
    "cup": "∪", "cap": "∩", "setminus": "∖", "emptyset": "∅",
    "in": "∈", "notin": "∉", "ni": "∋", "subset": "⊂",
    "supset": "⊃", "subseteq": "⊆", "supseteq": "⊇",
    "forall": "∀", "exists": "∃", "neg": "¬", "not": "¬",
    "land": "∧", "lor": "∨", "vee": "∨", "wedge": "∧",
    "to": "→", "rightarrow": "→", "leftarrow": "←",
    "leftrightarrow": "↔", "uparrow": "↑", "downarrow": "↓",
    "Rightarrow": "⇒", "Leftarrow": "⇐", "Leftrightarrow": "⇔",
    "implies": "⇒", "iff": "⇔", "mapsto": "↦",
    "oplus": "⊕", "otimes": "⊗", "odot": "⊙", "ominus": "⊖",
    "flat": "♭", "sharp": "♯", "natural": "♮",
    "cdots": "⋯", "vdots": "⋮", "ddots": "⋱",
    "ldots": "…", "dots": "…",
}
_GREEK_NAMES = frozenset({
    "alpha", "beta", "gamma", "delta", "epsilon", "varepsilon",
    "zeta", "eta", "theta", "vartheta", "iota", "kappa", "lambda",
    "mu", "nu", "xi", "pi", "rho", "sigma", "varsigma", "tau",
    "upsilon", "phi", "varphi", "chi", "psi", "omega",
    "Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma",
    "Upsilon", "Phi", "Psi", "Omega",
})
_BIG_OPS = {
    "sum": "∑", "prod": "∏", "coprod": "∐", "int": "∫",
    "iint": "∬", "iiint": "∭", "oint": "∮", "oiint": "∯",
    "bigcup": "⋃", "bigcap": "⋂", "bigoplus": "⨁",
    "bigotimes": "⨂", "bigodot": "⨀", "biguplus": "⨄",
}
_INTEGRALS = frozenset({"int", "iint", "iiint", "oint", "oiint"})
_FUNC_NAMES = frozenset({
    "sin", "cos", "tan", "cot", "sec", "csc", "sinh", "cosh", "tanh",
    "coth", "log", "ln", "exp", "min", "max", "det", "gcd", "arg",
    "deg", "hom", "ker", "dim", "limsup", "liminf", "Pr", "sup",
    "inf", "mmod",
})
_ACCENTS = frozenset({
    "hat", "widehat", "bar", "vec", "dot", "ddot", "tilde",
    "widetilde", "acute", "grave", "breve", "check", "overline",
    "underline", "overbrace", "underbrace",
})
_STYLES = {
    "mathbf": "bold", "boldsymbol": "boldit", "bm": "boldit",
    "mathrm": "roman", "mathit": "italic", "mathsf": "sans",
    "mathtt": "mono", "operatorname": "roman",
    "mathbb": "bb", "mathcal": "italic", "mathfrak": "roman",
    "mathscr": "italic", "text": "text", "textrm": "text",
    "textit": "text", "textbf": "text", "textup": "text",
    "emph": "text", "mbox": "text",
}
_FRACTIONS = frozenset({"frac", "dfrac", "tfrac", "cfrac"})
_DELIM_NAMES = {
    "{": "{", "}": "}", "|": "|", "Vert": "‖", "vert": "|",
    "langle": "⟨", "rangle": "⟩", "lfloor": "⌊", "rfloor": "⌋",
    "lceil": "⌈", "rceil": "⌉", "backslash": "\\", "/": "/",
    "uparrow": "↑", "downarrow": "↓", "updownarrow": "↕",
    "Uparrow": "⇑", "Downarrow": "⇓", "Updownarrow": "⇕",
}
_ENV_NAMES = (
    "array", "tabular", "matrix", "pmatrix", "bmatrix", "Bmatrix",
    "vmatrix", "Vmatrix", "smallmatrix", "cases", "dcases",
    "aligned", "alignedat", "align", "gather", "gathered",
    "equation", "multline", "split",
)
_MATH_ENVS = frozenset(_ENV_NAMES)
_OPERATOR_PAD = frozenset("=<>+-×÷±≤≥≠≈↔→∈∉⊂⊃⊆⊇∪∩∧∨⇒⇔≡∝∼")
_COMPLEX_COMMAND = re.compile(
    r"\\(?:frac|dfrac|cfrac|sqrt|sum|prod|coprod|int|iint|iiint|oint|"
    r"bigcup|bigcap|bigoplus|bigotimes|bigodot|biguplus|begin|left|"
    r"hat|widehat|bar|vec|dot|ddot|tilde|widetilde|overline|underline|"
    r"overbrace|underbrace|acute|grave|breve|check|boxed|lim|phantom)\b")


@dataclass
class MathSegment:
    placeholder: str
    latex: str
    display: bool
    alt: str


def linearize_math(latex: str) -> str:
    """Readable one-line form of a formula (Copy text / speech fallback)."""
    from translators.chain import _normalize_latex_inline, normalize_latex_output

    if "\\begin{" in latex:
        text = normalize_latex_output(latex)
        text = re.sub(r"```[^\n]*\n?", " ", text)
    else:
        text = _normalize_latex_inline(latex)
    return re.sub(r"\s+", " ", text).strip()


def _script_spans(latex: str) -> list[tuple[int, int, int, str]]:
    """(marker_index, arg_start, arg_end, arg) for each unescaped ^/_."""
    spans = []
    index = 0
    while index < len(latex):
        character = latex[index]
        if character == "\\":
            index += 2
            continue
        if character in "^_":
            start = index + 1
            if start < len(latex) and latex[start] == "{":
                depth = 0
                cursor = start
                while cursor < len(latex):
                    if latex[cursor] == "{":
                        depth += 1
                    elif latex[cursor] == "}":
                        depth -= 1
                        if depth == 0:
                            break
                    cursor += 1
                spans.append((index, start + 1, cursor, latex[start + 1:cursor]))
                index = cursor + 1
                continue
            if start < len(latex):
                spans.append((index, start, start + 1, latex[start]))
                index = start + 1
                continue
        index += 1
    return spans


def is_complex_math(latex: str) -> bool:
    """True when inline linearization would mangle or flatten the formula."""
    if _COMPLEX_COMMAND.search(latex):
        return True
    if "&" in latex or (chr(92) * 2) in latex:
        return True
    spans = _script_spans(latex)
    previous_end = None
    for marker_index, _start, end, arg in spans:
        alphabet = _SUPERSET if latex[marker_index] == "^" else _SUBSET
        if not arg or "\\" in arg or "{" in arg or "}" in arg:
            return True
        if any(character not in alphabet for character in arg):
            return True
        if previous_end is not None and not latex[previous_end:marker_index].strip():
            return True  # two scripts on the same base, e.g. A_k^*
        previous_end = end
    return False


# --------------------------------------------------------------------------
# Markdown scanning: split math segments out, keep simple inline math as
# linearized text (speakable, selectable), complex/display math as tokens.
# --------------------------------------------------------------------------

def _escape_markdown_text(text: str) -> str:
    return re.sub(r"([*_`[\]$<])", r"\\\1", text)


def prepare_math_markdown(markdown: str) -> tuple[str, list[MathSegment]]:
    segments: list[MathSegment] = []
    output: list[str] = []
    index = 0
    length = len(markdown)

    def placeholder_for(latex: str, display: bool) -> str:
        token = f"MATHSEGMENT{len(segments)}X"
        segments.append(MathSegment(
            placeholder=token, latex=latex, display=display,
            alt=linearize_math(latex)))
        return token

    def emit_inline(latex: str) -> None:
        if is_complex_math(latex):
            output.append(placeholder_for(latex, False))
        else:
            output.append(_escape_markdown_text(linearize_math(latex)))

    def emit_display(latex: str) -> None:
        output.append(f"\n\n{placeholder_for(latex, True)}\n\n")

    while index < length:
        # Fenced code: copy verbatim.
        if markdown.startswith(("```", "~~~"), index):
            fence = markdown[index:index + 3]
            closing = markdown.find(fence, index + 3)
            end = length if closing < 0 else closing + 3
            output.append(markdown[index:end])
            index = end
            continue
        # Inline code span: copy verbatim.
        if markdown[index] == "`":
            run = 1
            while index + run < length and markdown[index + run] == "`":
                run += 1
            ticks = "`" * run
            closing = markdown.find(ticks, index + run)
            if closing >= 0:
                output.append(markdown[index:closing + run])
                index = closing + run
                continue
        # Display delimiters.
        if markdown.startswith("$$", index):
            closing = markdown.find("$$", index + 2)
            if closing >= 0:
                emit_display(markdown[index + 2:closing].strip())
                index = closing + 2
                continue
        if markdown.startswith(r"\[", index):
            closing = markdown.find(r"\]", index + 2)
            if closing >= 0:
                emit_display(markdown[index + 2:closing].strip())
                index = closing + 2
                continue
        if markdown.startswith(r"\(", index):
            closing = markdown.find(r"\)", index + 2)
            if closing >= 0:
                emit_inline(markdown[index + 2:closing].strip())
                index = closing + 2
                continue
        # Bare math environment.
        if markdown.startswith(r"\begin{", index):
            env_match = re.match(r"\\begin\{([A-Za-z*]+)\}", markdown[index:])
            if env_match and env_match.group(1) in _MATH_ENVS:
                end_marker = "\\end{%s}" % env_match.group(1)
                closing = markdown.find(end_marker, index)
                if closing >= 0:
                    end = closing + len(end_marker)
                    emit_display(markdown[index:end])
                    index = end
                    continue
        # Inline dollar math, currency-safe: the closing dollar is the first
        # dollar on the line and must be preceded by a non-space, so
        # "Prices $5 and $10" never pairs up.
        if markdown[index] == "$" and index + 1 < length:
            following = markdown[index + 1]
            if not following.isspace() and following != "$":
                cursor = index + 1
                closing = -1
                while cursor < length and markdown[cursor] != "\n":
                    if markdown[cursor] == "$" and markdown[cursor - 1] != "\\":
                        closing = cursor
                        break
                    cursor += 1
                if closing > index + 1 and not markdown[closing - 1].isspace():
                    emit_inline(markdown[index + 1:closing].strip())
                    index = closing + 1
                    continue
        output.append(markdown[index])
        index += 1
    return "".join(output), segments


# --------------------------------------------------------------------------
# Tokenizer + parser producing a TeX-like box tree.
# --------------------------------------------------------------------------

def _tokenize(latex: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    index = 0
    while index < len(latex):
        character = latex[index]
        if character == "\\":
            if index + 1 >= len(latex):
                break
            following = latex[index + 1]
            if following.isalpha():
                cursor = index + 1
                while cursor < len(latex) and latex[cursor].isalpha():
                    cursor += 1
                tokens.append(("cmd", latex[index + 1:cursor]))
                index = cursor
                while index < len(latex) and latex[index] == " ":
                    index += 1
            else:
                tokens.append(("cmd", following))
                index += 2
        elif character == "^":
            tokens.append(("caret", character))
            index += 1
        elif character == "_":
            tokens.append(("under", character))
            index += 1
        elif character == "{":
            tokens.append(("lbrace", character))
            index += 1
        elif character == "}":
            tokens.append(("rbrace", character))
            index += 1
        elif character == "&":
            tokens.append(("amp", character))
            index += 1
        elif character == "~":
            tokens.append(("cmd", "nbsp"))
            index += 1
        elif character.isspace():
            while index < len(latex) and latex[index].isspace():
                index += 1
            tokens.append(("space", " "))
        else:
            tokens.append(("char", character))
            index += 1
    return tokens


class _Box:
    __slots__ = (
        "kind", "text", "style", "children", "num", "den", "content",
        "base", "sub", "sup", "index", "left", "right", "rows", "aligns",
        "env", "limits", "integral", "accent", "phantom_mode",
        "w", "h", "d", "placements", "pad_l", "pad_r", "size",
        "bar_thick", "bar_by", "left_w", "top_pad", "delim_top",
        "delim_height", "factor",
    )

    def __init__(self, kind: str, **kwargs) -> None:
        self.kind = kind
        self.text = kwargs.get("text", "")
        self.style = kwargs.get("style", "roman")
        self.children = kwargs.get("children") or []
        self.num = kwargs.get("num")
        self.den = kwargs.get("den")
        self.content = kwargs.get("content")
        self.base = kwargs.get("base")
        self.sub = kwargs.get("sub")
        self.sup = kwargs.get("sup")
        self.index = kwargs.get("index")
        self.left = kwargs.get("left", "")
        self.right = kwargs.get("right", "")
        self.rows = kwargs.get("rows") or []
        self.aligns = kwargs.get("aligns")
        self.env = kwargs.get("env", "")
        self.limits = kwargs.get("limits", "auto")
        self.integral = kwargs.get("integral", False)
        self.accent = kwargs.get("accent", "")
        self.phantom_mode = kwargs.get("phantom_mode", "full")
        self.factor = kwargs.get("factor", 0.0)
        self.w = self.h = self.d = 0.0
        self.placements: list[tuple[_Box, float, float]] = []
        self.pad_l = self.pad_r = 0.0
        self.size = 0.0
        self.bar_thick = 0.0
        self.bar_by = 0.0
        self.left_w = 0.0
        self.top_pad = 0.0
        self.delim_top = 0.0
        self.delim_height = 0.0

    # -- measuring ------------------------------------------------------
    def measure(self, ctx: "_Context", level: int = 0, in_frac: bool = False) -> None:
        kind = self.kind
        if kind == "text":
            self.size = ctx.size_at(level) * (self.factor or 1.0)
            advance, ascent, descent = ctx.metrics(
                self.text, self.style, self.size)
            self.pad_l = self.pad_r = 0.0
            if len(self.text) == 1 and self.text in _OPERATOR_PAD:
                self.pad_l = self.pad_r = self.size * 0.16
            elif self.style == "italic":
                self.pad_r = self.size * 0.05
            self.w = advance + self.pad_l + self.pad_r
            self.h, self.d = ascent, descent
            self.placements = []
        elif kind == "seq":
            placements = []
            x = 0.0
            for child in self.children:
                child.measure(ctx, level, in_frac)
                placements.append((child, x, 0.0))
                x += child.w
            self.placements = placements
            self.w = x
            self._finish_extent()
        elif kind == "space":
            self.w = self.factor * ctx.size_at(level)
            self.h = self.d = 0.0
            self.placements = []
        elif kind == "frac":
            self.size = ctx.size_at(level)
            child_level = level if (ctx.display and level == 0 and not in_frac) else level + 1
            self.num.measure(ctx, child_level, True)
            self.den.measure(ctx, child_level, True)
            self.bar_thick = max(1.0, self.size * 0.045)
            gap = self.size * 0.20
            axis = self.size * 0.25
            pad = self.size * 0.16
            self.bar_by = -axis
            inner = max(self.num.w, self.den.w)
            self.w = inner + 2 * pad
            self.placements = [
                (self.num, (self.w - self.num.w) / 2,
                 -(axis + self.bar_thick / 2 + gap + self.num.d)),
                (self.den, (self.w - self.den.w) / 2,
                 -axis + self.bar_thick / 2 + gap + self.den.h),
            ]
            self._finish_extent()
        elif kind == "sqrt":
            self.size = ctx.size_at(level)
            self.content.measure(ctx, level, in_frac)
            if self.index is not None:
                self.index.measure(ctx, level + 2, in_frac)
            self.top_pad = self.size * 0.20
            index_w = (self.index.w + self.size * 0.10) if self.index else 0.0
            self.left_w = self.size * 0.62 + index_w
            self.w = self.left_w + self.content.w + self.size * 0.08
            self.placements = [(self.content, self.left_w, 0.0)]
            if self.index is not None:
                self.placements.append((
                    self.index, 0.0,
                    -(self.content.h * 0.80) - self.index.d))
            self._finish_extent(force_h=self.content.h + self.top_pad)
        elif kind == "bigop":
            if self.text == "lim":
                factor = 1.0
            else:
                factor = 1.55 * (1.0 if ctx.display else 0.88)
            self.size = ctx.size_at(level) * factor
            advance, ascent, descent = ctx.metrics(
                self.text, "roman", self.size)
            self.w, self.h, self.d = advance, ascent, descent
            self.placements = []
        elif kind == "script":
            self._measure_script(ctx, level, in_frac)
        elif kind == "accent":
            self.size = ctx.size_at(level)
            self.base.measure(ctx, level, in_frac)
            self.w = self.base.w
            extra_top = self.size * 0.30
            extra_bottom = 0.0
            if self.accent == "underline":
                extra_top, extra_bottom = 0.0, self.size * 0.24
            elif self.accent == "underbrace":
                extra_top, extra_bottom = 0.0, self.size * 0.34
            elif self.accent == "overbrace":
                extra_top = self.size * 0.38
            self.placements = [(self.base, 0.0, 0.0)]
            self.h = self.base.h + extra_top
            self.d = self.base.d + extra_bottom
        elif kind == "delim":
            self.size = ctx.size_at(level)
            self.content.measure(ctx, level, in_frac)
            pad = self.size * 0.20
            total_h = self.content.h + self.content.d + 2 * pad
            self.left_w = _delim_width(self.left, total_h, self.size) if self.left else 0.0
            right_w = _delim_width(self.right, total_h, self.size) if self.right else 0.0
            self.delim_height = total_h
            self.delim_top = -(self.content.h + pad)
            gap = self.size * 0.07 if (self.left or self.right) else 0.0
            self.w = self.left_w + right_w + self.content.w + 2 * gap
            self.placements = [(self.content, self.left_w + gap, 0.0)]
            self.h = self.content.h + pad
            self.d = self.content.d + pad
        elif kind == "matrix":
            self._measure_matrix(ctx, level, in_frac)
        elif kind == "phantom":
            self.base.measure(ctx, level, in_frac)
            self.h, self.d = self.base.h, self.base.d
            self.w = 0.0 if self.phantom_mode == "vphantom" else self.base.w
            self.placements = []
        elif kind == "boxed":
            self.size = ctx.size_at(level)
            self.base.measure(ctx, level, in_frac)
            pad = self.size * 0.18
            self.placements = [(self.base, pad, 0.0)]
            self.w = self.base.w + 2 * pad
            self.h = self.base.h + pad
            self.d = self.base.d + pad
        else:  # pragma: no cover - defensive
            self.w = self.h = self.d = 0.0
            self.placements = []

    def _finish_extent(self, force_h: float = 0.0) -> None:
        ascent = force_h
        descent = 0.0
        for child, _dx, by in self.placements:
            ascent = max(ascent, -by + child.h)
            descent = max(descent, by + child.d)
        self.h, self.d = ascent, descent

    def _measure_script(self, ctx: "_Context", level: int, in_frac: bool) -> None:
        self.size = ctx.size_at(level)
        self.base.measure(ctx, level, in_frac)
        if self.sub is not None:
            self.sub.measure(ctx, level + 1, in_frac)
        if self.sup is not None:
            self.sup.measure(ctx, level + 1, in_frac)
        base = self.base
        if base.kind == "bigop":
            mode = base.limits
            if mode == "auto":
                above = ctx.display and not base.integral
                mode = "above" if above else "side"
            if mode == "above":
                gap = self.size * 0.12
                width = base.w
                if self.sub is not None:
                    width = max(width, self.sub.w)
                if self.sup is not None:
                    width = max(width, self.sup.w)
                self.w = width
                self.placements = [(base, (width - base.w) / 2, 0.0)]
                if self.sup is not None:
                    self.placements.append((
                        self.sup, (width - self.sup.w) / 2,
                        -(base.h + gap + self.sup.d)))
                if self.sub is not None:
                    self.placements.append((
                        self.sub, (width - self.sub.w) / 2,
                        base.d + gap + self.sub.h))
                self._finish_extent()
                return
        # Heights come from glyph ink (see _Context.metrics); an accent's
        # box is taller than its letter, so measure the letter itself.
        glyph_top = base.base.h if (base.kind == "accent" and base.base) else base.h
        glyph_bottom = base.base.d if (base.kind == "accent" and base.base) else base.d
        placements = [(base, 0.0, 0.0)]
        script_x = base.w - self.size * 0.02
        width = base.w
        if self.sup is not None:
            lift = self.sub.h * 0.15 if self.sub is not None else 0.0
            sup_by = -(glyph_top * 0.55 + self.size * 0.08) - self.sup.d - lift
            placements.append((self.sup, script_x, sup_by))
            width = max(width, script_x + self.sup.w)
        if self.sub is not None:
            sub_by = (self.sub.h + self.size * 0.06
                      + glyph_bottom * 0.40)
            placements.append((self.sub, script_x, sub_by))
            width = max(width, script_x + self.sub.w)
        self.placements = placements
        self.w = width
        self._finish_extent()

    def _measure_matrix(self, ctx: "_Context", level: int, in_frac: bool) -> None:
        self.size = ctx.size_at(level)
        cell_level = level if ctx.display else level + 1
        rows = self.rows or [[_Box("seq", children=[])]]
        ncols = max((len(row) for row in rows), default=1)
        col_w = [0.0] * ncols
        row_h: list[float] = []
        row_d: list[float] = []
        for row in rows:
            height = depth = 0.0
            for column in range(ncols):
                cell = row[column] if column < len(row) else _Box("seq", children=[])
                cell.measure(ctx, cell_level, in_frac)
                col_w[column] = max(col_w[column], cell.w)
                height = max(height, cell.h)
                depth = max(depth, cell.d)
            row_h.append(height)
            row_d.append(depth)
        col_gap = self.size * 0.60
        row_gap = self.size * 0.42
        cells_w = sum(col_w) + col_gap * max(0, ncols - 1)
        cells_h = sum(h + d for h, d in zip(row_h, row_d)) + row_gap * max(0, len(rows) - 1)
        left, right = _matrix_delims(self.env)
        pad = self.size * 0.16 if (left or right) else 0.0
        self.left_w = _delim_width(left, cells_h, self.size) if left else 0.0
        right_w = _delim_width(right, cells_h, self.size) if right else 0.0
        self.left, self.right = left, right
        self.delim_height = cells_h + 2 * pad
        axis = self.size * 0.25
        self.h = cells_h / 2 + axis + pad
        self.d = max(0.0, cells_h / 2 - axis + pad)
        self.delim_top = -self.h
        self.w = self.left_w + right_w + cells_w + (2 * pad if (left or right) else 0.0)
        aligns = self.aligns or _default_aligns(self.env, ncols)
        placements = []
        col_x: list[float] = []
        cursor_x = self.left_w + pad
        for column in range(ncols):
            col_x.append(cursor_x)
            cursor_x += col_w[column] + col_gap
        cursor_y = -self.h + pad
        for row_index, row in enumerate(rows):
            baseline = cursor_y + row_h[row_index]
            for column in range(ncols):
                cell = row[column] if column < len(row) else None
                if cell is None:
                    continue
                align = aligns[column] if column < len(aligns) else "c"
                if align == "l":
                    dx = col_x[column]
                elif align == "r":
                    dx = col_x[column] + col_w[column] - cell.w
                else:
                    dx = col_x[column] + (col_w[column] - cell.w) / 2
                placements.append((cell, dx, baseline))
            cursor_y += row_h[row_index] + row_d[row_index] + row_gap
        self.placements = placements

    # -- painting --------------------------------------------------------
    def paint(self, painter: QPainter, x: float, baseline: float, ctx: "_Context") -> None:
        kind = self.kind
        if kind == "text":
            painter.setFont(ctx.font(self.style, self.size))
            painter.setPen(ctx.color)
            painter.drawText(QPointF(x + self.pad_l, baseline), self.text)
        elif kind == "seq":
            for child, dx, by in self.placements:
                child.paint(painter, x + dx, baseline + by, ctx)
        elif kind == "frac":
            for child, dx, by in self.placements:
                child.paint(painter, x + dx, baseline + by, ctx)
            pen = QPen(ctx.color, self.bar_thick)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawLine(
                QPointF(x + self.size * 0.03, baseline + self.bar_by),
                QPointF(x + self.w - self.size * 0.03, baseline + self.bar_by))
        elif kind == "sqrt":
            for child, dx, by in self.placements:
                child.paint(painter, x + dx, baseline + by, ctx)
            content = self.content
            top_y = baseline - content.h - self.top_pad
            bottom_y = baseline + content.d + self.size * 0.05
            vertex_x = x + self.left_w * 0.55
            shoulder_x = x + self.left_w * 0.95
            path = QPainterPath()
            path.moveTo(x + self.left_w * 0.38, top_y + (content.h + self.top_pad) * 0.42)
            path.lineTo(vertex_x, bottom_y)
            path.lineTo(shoulder_x, top_y)
            path.lineTo(x + self.w - self.size * 0.04, top_y)
            pen = QPen(ctx.color, max(1.0, self.size * 0.05))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        elif kind == "bigop":
            painter.setFont(ctx.font("roman", self.size))
            painter.setPen(ctx.color)
            painter.drawText(QPointF(x, baseline), self.text)
        elif kind == "script":
            for child, dx, by in self.placements:
                child.paint(painter, x + dx, baseline + by, ctx)
        elif kind == "accent":
            self.base.paint(painter, x, baseline, ctx)
            _paint_accent(painter, self, x, baseline, ctx)
        elif kind == "delim":
            for child, dx, by in self.placements:
                child.paint(painter, x + dx, baseline + by, ctx)
            top = baseline + self.delim_top
            if self.left:
                _paint_delim(painter, self.left, x, top, self.left_w,
                             self.delim_height, self.size, ctx.color)
            if self.right:
                _paint_delim(painter, self.right, x + self.w - _delim_width(
                    self.right, self.delim_height, self.size), top,
                    _delim_width(self.right, self.delim_height, self.size),
                    self.delim_height, self.size, ctx.color)
        elif kind == "matrix":
            for child, dx, by in self.placements:
                child.paint(painter, x + dx, baseline + by, ctx)
            top = baseline + self.delim_top
            if self.left:
                _paint_delim(painter, self.left, x, top, self.left_w,
                             self.delim_height, self.size, ctx.color)
            if self.right:
                width = _delim_width(self.right, self.delim_height, self.size)
                _paint_delim(painter, self.right, x + self.w - width, top,
                             width, self.delim_height, self.size, ctx.color)
        elif kind == "boxed":
            for child, dx, by in self.placements:
                child.paint(painter, x + dx, baseline + by, ctx)
            pen = QPen(ctx.color, max(1.0, self.size * 0.045))
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            from PySide6.QtCore import QRectF
            painter.drawRect(QRectF(
                x + 1, baseline - self.h + 1,
                self.w - 2, self.h + self.d - 2))
        # space / phantom paint nothing.


def _delim_width(char: str, total_h: float, size: float) -> float:
    if not char or char == ".":
        return 0.0
    if char == "|":
        return size * 0.18
    if char == "‖":
        return size * 0.30
    if char in "⟨⟩":
        return max(size * 0.42, total_h * 0.34)
    if char == "/":
        return max(size * 0.40, total_h * 0.42)
    return max(size * 0.36, total_h * 0.30)


def _matrix_delims(env: str) -> tuple[str, str]:
    return {
        "pmatrix": ("(", ")"), "bmatrix": ("[", "]"),
        "Bmatrix": ("{", "}"), "vmatrix": ("|", "|"),
        "Vmatrix": ("‖", "‖"), "cases": ("{", ""), "dcases": ("{", ""),
    }.get(env, ("", ""))


def _default_aligns(env: str, ncols: int) -> list[str]:
    if env in ("aligned", "align", "alignedat", "split"):
        return ["r" if column % 2 == 0 else "l" for column in range(ncols)]
    if env in ("cases", "dcases"):
        return ["l"] * ncols
    return ["c"] * ncols


def _paint_delim(painter: QPainter, char: str, x: float, top: float,
                 width: float, height: float, size: float, color: QColor) -> None:
    if width <= 0 or height <= 0 or char == ".":
        return
    bottom = top + height
    mid = top + height / 2
    pen = QPen(color, max(1.0, size * 0.06))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    path = QPainterPath()
    if char == "(":
        path.moveTo(x + width * 0.88, top)
        path.quadTo(QPointF(x, top + height * 0.28), QPointF(x + width * 0.16, mid))
        path.quadTo(QPointF(x, top + height * 0.72), QPointF(x + width * 0.88, bottom))
    elif char == ")":
        path.moveTo(x + width * 0.12, top)
        path.quadTo(QPointF(x + width, top + height * 0.28), QPointF(x + width * 0.84, mid))
        path.quadTo(QPointF(x + width, top + height * 0.72), QPointF(x + width * 0.12, bottom))
    elif char == "[":
        points = [(0.92, 0.0), (0.28, 0.0), (0.14, 0.5), (0.28, 1.0), (0.92, 1.0)]
        _polyline(path, x, top, width, height, points)
    elif char == "]":
        points = [(0.08, 0.0), (0.72, 0.0), (0.86, 0.5), (0.72, 1.0), (0.08, 1.0)]
        _polyline(path, x, top, width, height, points)
    elif char == "{":
        points = [(0.92, 0.0), (0.38, 0.07), (0.48, 0.30), (0.10, 0.5),
                  (0.48, 0.70), (0.38, 0.93), (0.92, 1.0)]
        _polyline(path, x, top, width, height, points)
    elif char == "}":
        points = [(0.08, 0.0), (0.62, 0.07), (0.52, 0.30), (0.90, 0.5),
                  (0.52, 0.70), (0.62, 0.93), (0.08, 1.0)]
        _polyline(path, x, top, width, height, points)
    elif char == "|":
        path.moveTo(x + width / 2, top)
        path.lineTo(x + width / 2, bottom)
    elif char == "‖":
        for fraction in (0.32, 0.68):
            path.moveTo(x + width * fraction, top)
            path.lineTo(x + width * fraction, bottom)
    elif char == "⟨":
        points = [(0.92, 0.0), (0.10, 0.5), (0.92, 1.0)]
        _polyline(path, x, top, width, height, points)
    elif char == "⟩":
        points = [(0.08, 0.0), (0.90, 0.5), (0.08, 1.0)]
        _polyline(path, x, top, width, height, points)
    elif char == "⌊":
        points = [(0.92, 0.0), (0.16, 0.0), (0.16, 1.0), (0.92, 1.0)]
        _polyline(path, x, top, width, height, points)
    elif char == "⌋":
        points = [(0.08, 0.0), (0.84, 0.0), (0.84, 1.0), (0.08, 1.0)]
        _polyline(path, x, top, width, height, points)
    elif char == "⌈":
        points = [(0.92, 1.0), (0.16, 1.0), (0.16, 0.0), (0.92, 0.0)]
        _polyline(path, x, top, width, height, points)
    elif char == "⌉":
        points = [(0.08, 1.0), (0.84, 1.0), (0.84, 0.0), (0.08, 0.0)]
        _polyline(path, x, top, width, height, points)
    elif char == "/":
        path.moveTo(x + width * 0.85, bottom)
        path.lineTo(x + width * 0.15, top)
    elif char == "\\":
        path.moveTo(x + width * 0.15, bottom)
        path.lineTo(x + width * 0.85, top)
    else:
        font = QFont("Times New Roman")
        font.setPixelSize(max(1, int(height)))
        painter.setFont(font)
        painter.setPen(color)
        painter.drawText(QPointF(x, baseline_of(top, height, font)), char)
        return
    painter.drawPath(path)


def baseline_of(top: float, height: float, font: QFont) -> float:  # helper for fallback delim
    return top + QFontMetricsF(font).ascent()


def _polyline(path: QPainterPath, x: float, top: float, width: float,
              height: float, points: list[tuple[float, float]]) -> None:
    for index, (fx, fy) in enumerate(points):
        point = QPointF(x + width * fx, top + height * fy)
        if index == 0:
            path.moveTo(point)
        else:
            path.lineTo(point)


def _paint_accent(painter: QPainter, box: _Box, x: float, baseline: float,
                  ctx: "_Context") -> None:
    base = box.base
    size = box.size
    center_x = x + base.w / 2
    top_y = baseline - base.h
    pen = QPen(ctx.color, max(1.0, size * 0.055))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    kind = box.accent
    if kind in ("hat", "widehat"):
        half = max(base.w * 0.34, size * 0.26)
        path = QPainterPath()
        path.moveTo(center_x - half, top_y - size * 0.04)
        path.lineTo(center_x, top_y - size * 0.30)
        path.lineTo(center_x + half, top_y - size * 0.04)
        painter.drawPath(path)
    elif kind in ("bar", "overline"):
        painter.drawLine(QPointF(x + base.w * 0.06, top_y - size * 0.12),
                         QPointF(x + base.w * 0.94, top_y - size * 0.12))
    elif kind == "underline":
        painter.drawLine(QPointF(x + base.w * 0.06, baseline + base.d + size * 0.14),
                         QPointF(x + base.w * 0.94, baseline + base.d + size * 0.14))
    elif kind == "dot":
        painter.setBrush(ctx.color)
        radius = size * 0.06
        painter.drawEllipse(QPointF(center_x, top_y - size * 0.18), radius, radius)
    elif kind == "ddot":
        painter.setBrush(ctx.color)
        radius = size * 0.06
        for offset in (-size * 0.12, size * 0.12):
            painter.drawEllipse(
                QPointF(center_x + offset, top_y - size * 0.18), radius, radius)
    elif kind == "vec":
        y = top_y - size * 0.16
        start_x = center_x - size * 0.24
        end_x = center_x + size * 0.24
        path = QPainterPath()
        path.moveTo(start_x, y)
        path.lineTo(end_x, y)
        path.moveTo(end_x - size * 0.13, y - size * 0.09)
        path.lineTo(end_x, y)
        path.lineTo(end_x - size * 0.13, y + size * 0.09)
        painter.drawPath(path)
    elif kind == "overbrace":
        y = top_y - size * 0.10
        path = QPainterPath()
        path.moveTo(x + base.w * 0.05, y)
        path.lineTo(center_x - size * 0.10, y)
        path.lineTo(center_x, y - size * 0.22)
        path.lineTo(center_x + size * 0.10, y)
        path.lineTo(x + base.w * 0.95, y)
        painter.drawPath(path)
    elif kind == "underbrace":
        y = baseline + base.d + size * 0.12
        path = QPainterPath()
        path.moveTo(x + base.w * 0.05, y)
        path.lineTo(center_x - size * 0.10, y)
        path.lineTo(center_x, y + size * 0.22)
        path.lineTo(center_x + size * 0.10, y)
        path.lineTo(x + base.w * 0.95, y)
        painter.drawPath(path)
    elif kind in ("tilde", "widetilde", "acute", "grave", "breve", "check"):
        glyph = {"tilde": "~", "widetilde": "~", "acute": "´",
                 "grave": "`", "breve": "˘", "check": "ˇ"}[kind]
        font = ctx.font("italic", size * 0.85)
        painter.setFont(font)
        metrics = QFontMetricsF(font)
        advance = metrics.horizontalAdvance(glyph)
        painter.drawText(
            QPointF(center_x - advance / 2, top_y - size * 0.02), glyph)


class _Context:
    def __init__(self, font_px: float, display: bool, family: str,
                 color: QColor) -> None:
        self.font_px = font_px
        self.display = display
        self.family = family
        self.color = color
        self._fonts: dict[tuple[str, int], QFont] = {}

    def size_at(self, level: int) -> float:
        return self.font_px * (0.70 ** level)

    def font(self, style: str, size_px: float) -> QFont:
        key = (style, max(1, int(round(size_px))))
        cached = self._fonts.get(key)
        if cached is not None:
            return cached
        family = self.family
        if style == "sans":
            family = "Arial"
        elif style == "mono":
            family = "Consolas"
        font = QFont(family)
        font.setPixelSize(max(1, int(round(size_px))))
        if style in ("italic", "boldit"):
            font.setItalic(True)
        if style in ("bold", "boldit"):
            font.setBold(True)
        self._fonts[key] = font
        return font

    def metrics(self, text: str, style: str, size_px: float) -> tuple[float, float, float]:
        """Advance width plus tight glyph ascent/descent.

        Font ascent is the em box, not the ink: using it for scripts put
        ``Â_n``'s subscript far below the baseline and left numerators
        floating above their fraction bar. TeX layout works from glyph
        heights, so the bounding rect does the same here.
        """
        metrics = QFontMetricsF(self.font(style, size_px))
        rect = metrics.tightBoundingRect(text)
        return (metrics.horizontalAdvance(text),
                float(-rect.top()), float(rect.bottom()))


def _seq(boxes: list[_Box]) -> _Box:
    return _Box("seq", children=boxes)


def _text_box(text: str, style: str = "roman") -> _Box | None:
    if not text:
        return None
    return _Box("text", text=text, style=style)


def _space_box(factor: float) -> _Box:
    return _Box("space", factor=factor)


def _bb_char(character: str) -> str:
    specific = {
        "C": "ℂ", "H": "ℍ", "N": "ℕ", "P": "ℙ", "Q": "ℚ", "R": "ℝ",
        "Z": "ℤ",
    }
    return specific.get(character, character)


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]]) -> None:
        self.tokens = tokens
        self.pos = 0

    def _peek(self) -> tuple[str, str] | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _next(self) -> tuple[str, str] | None:
        token = self._peek()
        if token is not None:
            self.pos += 1
        return token

    def _skip_spaces(self) -> None:
        while self._peek() is not None and self._peek()[0] == "space":
            self.pos += 1

    def parse(self) -> _Box:
        return _seq(self.parse_sequence())

    def parse_sequence(self, *, stop_amp: bool = False, stop_row: bool = False,
                       stop_right: bool = False,
                       stop_rbracket: bool = False) -> list[_Box]:
        boxes: list[_Box] = []
        while True:
            token = self._peek()
            if token is None:
                break
            kind, value = token
            if kind == "rbrace":
                break
            if kind == "amp" and stop_amp:
                break
            if kind == "cmd" and value == "\\" and stop_row:
                break
            if kind == "cmd" and value == "end":
                break
            if kind == "cmd" and value == "right" and stop_right:
                break
            if kind == "char" and value == "]" and stop_rbracket:
                break
            if kind == "space":
                self._next()
                continue
            if kind in ("caret", "under"):
                self._next()
                argument = self.parse_argument()
                if not boxes:
                    boxes.append(_seq([]))
                last = boxes[-1]
                slot = "sup" if kind == "caret" else "sub"
                if last.kind == "script" and getattr(last, slot) is None:
                    setattr(last, slot, argument)
                else:
                    script = _Box("script", base=last)
                    setattr(script, slot, argument)
                    boxes[-1] = script
                continue
            if kind == "cmd" and value in ("limits", "nolimits"):
                self._next()
                if boxes:
                    target = boxes[-1]
                    if target.kind == "script" and target.base is not None \
                            and target.base.kind == "bigop":
                        target = target.base
                    if target.kind == "bigop":
                        target.limits = "above" if value == "limits" else "side"
                continue
            if kind == "lbrace":
                self._next()
                inner = self.parse_sequence()
                if self._peek() is not None and self._peek()[0] == "rbrace":
                    self._next()
                boxes.append(_seq(inner))
                continue
            atom = self.parse_atom()
            if atom is not None:
                boxes.append(atom)
        return boxes

    def parse_argument(self) -> _Box:
        self._skip_spaces()
        token = self._peek()
        if token is None:
            return _seq([])
        if token[0] == "lbrace":
            self._next()
            inner = self.parse_sequence()
            if self._peek() is not None and self._peek()[0] == "rbrace":
                self._next()
            return _seq(inner)
        atom = self.parse_atom()
        return atom if atom is not None else _seq([])

    def parse_raw_group_text(self) -> str:
        self._skip_spaces()
        token = self._peek()
        if token is None:
            return ""
        if token[0] != "lbrace":
            self._next()
            if token[0] == "cmd":
                return _SYMBOLS.get(token[1], token[1])
            return token[1]
        self._next()
        parts: list[str] = []
        depth = 1
        while True:
            token = self._next()
            if token is None:
                break
            kind, value = token
            if kind == "lbrace":
                depth += 1
                continue
            if kind == "rbrace":
                depth -= 1
                if depth == 0:
                    break
                continue
            if kind == "space":
                parts.append(" ")
            elif kind == "cmd":
                parts.append(_SYMBOLS.get(value, value if len(value) == 1 else ""))
            elif kind in ("caret", "under", "amp"):
                parts.append(value)
            else:
                parts.append(value)
        return "".join(parts)

    def parse_delim(self) -> str:
        self._skip_spaces()
        token = self._next()
        if token is None:
            return ""
        kind, value = token
        if kind == "char":
            return value
        if kind == "cmd":
            return _DELIM_NAMES.get(value, _SYMBOLS.get(value, ""))
        if kind == "lbrace":
            return "{"
        return ""

    def parse_atom(self) -> _Box | None:
        token = self._next()
        if token is None:
            return None
        kind, value = token
        if kind == "char":
            if value == "~":
                return _space_box(0.33)
            style = "italic" if (
                (value.isalpha() and value.isascii())
                or 0x370 <= ord(value) <= 0x3FF
            ) else "roman"
            return _text_box(value, style)
        if kind != "cmd":
            return None
        name = value
        if name in _FRACTIONS:
            numerator = self.parse_argument()
            denominator = self.parse_argument()
            return _Box("frac", num=numerator, den=denominator)
        if name == "sqrt":
            self._skip_spaces()
            index = None
            peeked = self._peek()
            if peeked is not None and peeked == ("char", "["):
                self._next()
                index = _seq(self.parse_sequence(stop_rbracket=True))
                if self._peek() == ("char", "]"):
                    self._next()
            return _Box("sqrt", content=self.parse_argument(), index=index)
        if name in _STYLES:
            raw = self.parse_raw_group_text()
            if name == "mathbb":
                raw = "".join(_bb_char(c) for c in raw)
            return _text_box(raw, _STYLES[name])
        if name == "left":
            left = self.parse_delim()
            content = _seq(self.parse_sequence(stop_right=True))
            right = ""
            peeked = self._peek()
            if peeked is not None and peeked == ("cmd", "right"):
                self._next()
                right = self.parse_delim()
            return _Box("delim", left=left, right=right, content=content)
        if name == "right":
            return None
        if name == "begin":
            env = self.parse_raw_group_text().strip()
            return self._parse_environment(env)
        if name == "end":
            self.parse_raw_group_text()
            return None
        if name in _BIG_OPS:
            return _Box("bigop", text=_BIG_OPS[name],
                        integral=name in _INTEGRALS)
        if name == "lim":
            return _Box("bigop", text="lim")
        if name in _FUNC_NAMES:
            return _text_box(name, "roman")
        if name in _ACCENTS:
            return _Box("accent", accent=name, base=self.parse_argument())
        if name == "boxed":
            return _Box("boxed", base=self.parse_argument())
        if name in ("phantom", "hphantom", "vphantom"):
            return _Box("phantom", base=self.parse_argument(),
                        phantom_mode=name)
        if name == "tag":
            tag = self.parse_raw_group_text().strip().strip("()")
            return _seq([_space_box(0.7), _text_box(f"({tag})", "roman")])
        if name == "quad":
            return _space_box(1.0)
        if name == "qquad":
            return _space_box(2.0)
        if name in ("enspace", "nobreakspace"):
            return _space_box(0.5)
        if name == "thinspace":
            return _space_box(0.17)
        if name == "hspace":
            raw = self.parse_raw_group_text().strip()
            try:
                factor = float(raw[:-2]) if raw.endswith("em") else 0.5
            except ValueError:
                factor = 0.5
            return _space_box(factor if 0 < factor < 10 else 0.5)
        if name == ",":
            return _space_box(0.17)
        if name == ";":
            return _space_box(0.28)
        if name == ":":
            return _space_box(0.22)
        if name == "!":
            return _space_box(-0.12)
        if name == " ":
            return _space_box(0.33)
        if name == "nbsp":
            return _space_box(0.33)
        if name == "color":
            self.parse_raw_group_text()
            return None
        if name == "textcolor":
            self.parse_raw_group_text()
            return self.parse_argument()
        if name in ("label", "cite"):
            self.parse_raw_group_text()
            return None
        if name in ("ref", "eqref"):
            return _text_box(self.parse_raw_group_text(), "roman")
        if name in ("hline", "toprule", "midrule", "bottomrule", "vline"):
            return None
        if name == "cline":
            self.parse_raw_group_text()
            return None
        if name in ("displaystyle", "textstyle", "scriptstyle",
                    "scriptscriptstyle", "small", "large", "Large",
                    "normalsize", "tiny", "footnotesize", "big", "Big",
                    "bigg", "Bigg", "limits", "nolimits"):
            return None
        if name == "\\":
            return None
        if name in _DELIM_NAMES:
            return _text_box(_DELIM_NAMES[name], "roman")
        if name in _SYMBOLS:
            style = "italic" if name in _GREEK_NAMES else "roman"
            return _text_box(_SYMBOLS[name], style)
        if len(name) == 1:
            return _text_box(name, "roman")
        # Unknown command: keep a following braced group's contents.
        peeked = self._peek()
        if peeked is not None and peeked[0] == "lbrace":
            return self.parse_argument()
        return None

    def _parse_environment(self, env: str) -> _Box:
        aligns = None
        if env in ("array", "tabular"):
            self._skip_spaces()
            peeked = self._peek()
            if peeked is not None and peeked == ("char", "["):
                self._next()
                while (token := self._peek()) is not None and token != ("char", "]"):
                    self._next()
                if self._peek() is not None:
                    self._next()
            spec = self.parse_raw_group_text()
            letters = [c for c in spec if c in "lcr"]
            aligns = letters or None
        rows = self._parse_matrix_rows()
        peeked = self._peek()
        if peeked is not None and peeked == ("cmd", "end"):
            self._next()
            self.parse_raw_group_text()
        return _Box("matrix", rows=rows, env=env, aligns=aligns)

    def _parse_matrix_rows(self) -> list[list[_Box]]:
        rows: list[list[_Box]] = []
        current: list[_Box] = []
        while True:
            token = self._peek()
            if token is None or token == ("cmd", "end"):
                break
            current.append(_seq(self.parse_sequence(stop_amp=True, stop_row=True)))
            token = self._peek()
            if token is not None and token[0] == "amp":
                self._next()
                continue
            if token is not None and token == ("cmd", "\\"):
                self._next()
                rows.append(current)
                current = []
                continue
            break
        if current:
            rows.append(current)
        return rows or [[_seq([])]]


_SERIF_CACHE: str | None = None


def _serif_family() -> str:
    global _SERIF_CACHE
    if _SERIF_CACHE is None:
        families = QFontDatabase.families()
        _SERIF_CACHE = "Times New Roman" if (
            not families or "Times New Roman" in families) else "serif"
    return _SERIF_CACHE


_IMAGE_CACHE: OrderedDict[tuple, tuple[QImage, float, float]] = OrderedDict()
_SUPERSAMPLE = 3


def render_math_image(
    latex: str, *, display: bool, font_px: float, color: QColor,
    family: str | None = None, center_offset: float | None = None,
) -> tuple[QImage, float, float]:
    """Render one formula; returns (image, logical width, logical height).

    ``center_offset`` (the text baseline's distance below the line center,
    in logical pixels) is used for inline images placed with
    ``AlignMiddle``: transparent padding is distributed so the formula's
    baseline lands on the surrounding text baseline instead of floating
    by its descent, which is all Qt's bottom-on-baseline default would do.
    """
    family = family or _serif_family()
    font_px = max(1.0, float(font_px or 1.0))
    cache_key = (
        latex, display, round(font_px, 1), color.name(), family,
        None if center_offset is None else round(center_offset, 1))
    cached = _IMAGE_CACHE.get(cache_key)
    if cached is not None:
        _IMAGE_CACHE.move_to_end(cache_key)
        return cached
    scale = _SUPERSAMPLE
    ctx = _Context(font_px * scale * (1.08 if display else 1.0),
                   display, family, color)
    root = _Parser(_tokenize(latex)).parse()
    root.measure(ctx, 0)
    size = ctx.font_px
    side_pad = size * 0.14
    pad_top = size * 0.22
    pad_bottom = size * 0.22
    if center_offset is not None and not display:
        center = center_offset * scale
        difference = 2 * center - (root.h - root.d)
        if difference > 0:
            pad_top += difference
        else:
            pad_bottom += -difference
    width = int(math.ceil(root.w + 2 * side_pad)) or 1
    height = int(math.ceil(root.h + root.d + pad_top + pad_bottom)) or 1
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    root.paint(painter, side_pad, pad_top + root.h, ctx)
    painter.end()
    result = (image, width / scale, height / scale)
    _IMAGE_CACHE[cache_key] = result
    _IMAGE_CACHE.move_to_end(cache_key)
    while len(_IMAGE_CACHE) > 200:
        _IMAGE_CACHE.popitem(last=False)
    return result
