"""Conservative lexical alignment. Intervals are half-open token indices."""
from difflib import SequenceMatcher
import re
import unicodedata

TOKEN = re.compile(r"[\u3400-\u9fff\u3040-\u30ff]|[^\W_\u3400-\u9fff\u3040-\u30ff]+|[^\s]")
LIMIT_TOKENS = 400


def key(s):
    return unicodedata.normalize("NFKC", s).casefold()


def tokens(s):
    return TOKEN.findall(s)


def _can_join(word, first, second):
    # A change in spacing must not alter a number, a symbol or a CJK boundary.
    return (len(first) >= 2 and len(second) >= 2 and word.isascii()
            and word.isalpha() and first + second == word)


def spacing_map(x, y):
    """Only reversible 1:2/2:1 spacing changes with exact flanking tokens.

    Used for unequal lengths or a pair of opposite spacing changes. Require
    unambiguous anchors, disallow adjacent repairs, and consume every token.
    """
    if abs(len(x) - len(y)) > 2 or "".join(x) != "".join(y):
        return None
    spans = []
    i = j = changes = 0
    while i < len(x) and j < len(y):
        if x[i] == y[j]:
            u = v = 1
        elif not spans or spans[-1][1] - spans[-1][0] != 1 or spans[-1][3] - spans[-1][2] != 1:
            return None
        elif j+1 < len(y) and _can_join(x[i], y[j], y[j+1]):
            u, v = 1, 2
        elif i+1 < len(x) and _can_join(y[j], x[i], x[i+1]):
            u, v = 2, 1
        else:
            return None
        if u != v:
            changes += 1
            if changes > 2 or i+u >= len(x) or j+v >= len(y) or x[i+u] != y[j+v]:
                return None
        spans.append((i, i+u, j, j+v))
        i += u
        j += v
    if i != len(x) or j != len(y) or not changes:
        return None
    return spans


def compact_map(spans, x, y):
    """Compress consecutive 1:1 equal token matches, without hiding differences."""
    result = []
    for i, end, j, stop in spans:
        kind = ("ocr_split" if stop-j > 1 else "ocr_merge" if end-i > 1 else
                "equal" if x[i] == y[j] else "substitute")
        if kind == "equal" and result and result[-1]["op"] == "equal":
            result[-1]["native"][1] = end
            result[-1]["ocr"][1] = stop
        else:
            result.append(dict(op=kind, native=[i, end], ocr=[j, stop]))
    return result


def gap_diagnostic(native, ocr):
    """Explain a single rejected pair only. Never promote a gap to output text."""
    left, right = tokens(native), tokens(ocr)
    x, y = [key(t) for t in left], [key(t) for t in right]
    if min(len(x), len(y)) < 4 or max(len(x), len(y)) > LIMIT_TOKENS or x == y:
        return None
    # Use only for an isolated 1:1 gap bounded by the monotone path.
    matcher = SequenceMatcher(None, x, y, autojunk=False)
    if matcher.ratio() < .76:
        return None
    edits = []
    for op, i, end, j, stop in matcher.get_opcodes():
        if op != "equal":
            edits.append(dict(op=op, native=[i, end], ocr=[j, stop],
                              native_tokens=left[i:end], ocr_tokens=right[j:stop]))
    return edits
