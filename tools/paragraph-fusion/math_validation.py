"""Conservative structural keys for matching PDF symbols to OCR math markup."""
import re
import unicodedata

# Interpret whole TeX control words before dropping whitespace. For instance
# \times b is multiplication but \timesb is a different, unknown command.
_COMMANDS = {
    r"\times": "×", r"\cdot": "⋅", r"\pm": "±",
    r"\le": "≤", r"\leq": "≤", r"\ge": "≥", r"\geq": "≥",
    r"\ne": "≠", r"\neq": "≠", r"\approx": "≈",
    r"\sum": "∑", r"\prod": "∏", r"\int": "∫", r"\infty": "∞",
    r"\alpha": "α", r"\beta": "β", r"\gamma": "γ", r"\delta": "δ",
    r"\theta": "θ", r"\lambda": "λ", r"\mu": "μ", r"\pi": "π",
    r"\rho": "ρ", r"\sigma": "σ", r"\tau": "τ", r"\omega": "ω",
    r"\nu": "ν", r"\chi": "χ", r"\Sigma": "Σ", r"\Delta": "Δ", r"\Omega": "Ω",
    r"\sqrt": r"\sqrt",
    r"\frac": r"\frac", r"\dfrac": r"\frac", r"\tfrac": r"\frac",
}
_SUB = "₀₁₂₃₄₅₆₇₈₉₊₋₌ₐₑₒₓₕₖₗₘₙₚₛₜᵢⱼ"
_SUP = "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼ⁱⁿ"
_LEXEME = re.compile(rf"\\[a-zA-Z]+|[{_SUB}]+|[{_SUP}]+|\S")
_PAIRS = {"(": ")", "[": "]", "{": "}"}
_SINGLE_SCRIPT = re.compile(r"([_^])\{([^\W_]|[+=-])\}")
_GLYPHS = {kind: {unicodedata.normalize("NFKC", c).replace("−", "-"): c for c in chars}
           for kind, chars in (("_", _SUB), ("^", _SUP))}


def printed_scripts(key):
    """Suggest printed glyphs for an inline key. The source span must still match."""
    def replace(match):
        glyphs = _GLYPHS[match[1]]
        body = match[2] or match[3]
        if all(c in glyphs for c in body):
            return "".join(glyphs[c] for c in body)
        return match.group()
    return re.sub(r"([_^])(?:\{([^{}]+)\}|(.))", replace, key)


def math_plain(body):
    """Return a case-sensitive comparison key, or None for unsupported markup.

    Only explicitly scripted Unicode runs get compatibility normalization.
    NFKC on the whole formula would silently equate x², x₂ and x2.
    """
    # Never turn distinct number tokens into a new observation by
    # stripping whitespace, even when both transcriptions look alike.
    if re.search(r"\d\s+\d", body):
        return None
    parts = []
    for token in _LEXEME.findall(body):
        if token.startswith("\\"):
            if token not in _COMMANDS:
                return None
            token = _COMMANDS[token]
        elif token in ("$", "%", "#", "&", "~") or ord(token[0]) < 32:
            return None
        elif token[0] in _SUB or token[0] in _SUP:
            kind = "_" if token[0] in _SUB else "^"
            token = kind + "{" + unicodedata.normalize("NFKC", token) + "}"
        parts.append(token)
    value = "".join(parts).replace("−", "-")
    if not value:
        return None

    # Pair delimiters without recursion and remember argument boundaries. Never
    # flatten groups or infer a fraction from a sequence of words and a slash.
    stack = []
    ends = {}
    for i, char in enumerate(value):
        if char in _PAIRS:
            stack.append(i)
        elif char in ")]}":
            if not stack or _PAIRS[value[stack[-1]]] != char:
                return None
            start = stack.pop()
            if start + 1 == i:
                return None
            ends[start] = i + 1
        elif char in "_^":
            if i == 0 or value[i - 1] in "({[=+-*/" or i + 1 == len(value):
                return None
            if not (value[i + 1].isalnum() or value[i + 1] in "{+-="):
                return None
    if stack:
        return None
    # Each base can take one subscript and one superscript, in either order.
    attached = {}
    for match in re.finditer(r"[_^]", value):
        used = attached.pop(match.start(), "")
        if match.group() in used:
            return None
        end = ends.get(match.end(), match.end() + 1)
        attached[end] = used + match.group()
    for match in re.finditer(r"\\frac", value):
        pos = match.end()
        for _ in range(2):
            if not value.startswith("{", pos):
                return None
            pos = ends[pos]
    for match in re.finditer(r"\\sqrt", value):
        pos = match.end()
        if pos == len(value) or not (value[pos].isalnum() or value[pos] == "{"):
            return None
    # x_{1}2 and x_12 have the same TeX scope. x_{12} has a different one.
    return _SINGLE_SCRIPT.sub(r"\1\2", value)


def verified_math(native, ocr):
    candidate = math_plain(ocr)
    return candidate is not None and candidate == math_plain(native)
