"""Recognize complete OCR structures; keep comparison keys out of the transcript."""
import html
import re

from math_validation import math_plain as _formula, verified_math


# Restrict HTML to balanced table tags. HTMLParser repairs malformed end tags
# and treats <td/> like <td></td>, which can silently change the cell mapping.
_PARENTS = {
    "table": (None,),
    "thead": ("table",), "tbody": ("table",), "tfoot": ("table",),
    "tr": ("table", "thead", "tbody", "tfoot"),
    "td": ("tr",), "th": ("tr",),
}
_TAGS = re.compile(r"<(/?)(table|thead|tbody|tfoot|tr|th|td)\s*>|([^<]+)|(<)", re.I)


def _html_rows(raw):
    stack, rows = [], []
    for part in _TAGS.finditer(raw):
        end, tag, text, malformed = part.groups()
        if malformed:
            return []
        parent = stack[-1] if stack else None
        if text is not None:
            if parent in ("td", "th"):
                rows[-1][-1] += html.unescape(text)
            elif text.strip():
                return []
            continue
        tag = tag.lower()
        if end:
            if tag != parent:
                return []
            stack.pop()
            if not stack and part.end() != len(raw):
                return []
        else:
            if parent not in _PARENTS[tag]:
                return []
            stack.append(tag)
            if tag == "tr":
                rows.append([])
            elif tag in ("td", "th"):
                rows[-1].append("")
    return [] if stack else rows


_PIPE = re.compile(r"(?<!\\)\|")


def markdown_cells(line):
    # Remove at most one border per side; a second pipe is an empty cell.
    body = line.strip().removeprefix("|")
    if not body.endswith(r"\|"):
        body = body.removesuffix("|")
    return [cell.strip().replace(r"\|", "|") for cell in _PIPE.split(body)]


def divider(cells):
    return all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells)


def table_start(lines, i):
    # Two adjoining unframed rows could be a table with a damaged divider.
    # Quarantine them as a unit even when they do not pass table_rows().
    return (lines[i].lstrip().startswith("|") or
            (i + 1 < len(lines) and _PIPE.search(lines[i]) is not None
             and _PIPE.search(lines[i + 1]) is not None))


def native_rows(block):
    # A PDF cell can itself contain a literal pipe or a physical line break.
    # The delimited fallback is only for older, simple native payloads.
    if "cells" in block:
        return block["cells"]
    return [line.split("|") for line in block["text"].splitlines()]


def table_rows(s):
    raw = s.strip()
    if raw.lower().startswith("<table"):
        rows = _html_rows(raw)
    else:
        # More than one backslash immediately before a pipe is ambiguous.
        if r"\\|" in raw:
            return []
        rows = [markdown_cells(line) for line in raw.splitlines()]
        if len(rows) < 3 or len(rows[1]) != len(rows[0]) or not divider(rows[1]):
            return []
        del rows[1]
        if any(divider(row) for row in rows):
            return []
    if len(rows) < 2 or len(rows[0]) < 2 or any(len(row) != len(rows[0]) for row in rows):
        return []
    return rows


def math_plain(s):
    canonical = _formula(s)
    # Keep invalid structures distinct for repeat detection. compatible() and
    # valid_inline() always reject them, even if both sources are identical.
    return canonical if canonical is not None else "\0" + s


def valid_inline(s):
    # Do not reinterpret the two dollar signs in "from $5 to $10" as math.
    return _formula(s) is not None and not re.search(r"^\s*\d+\s+[A-Za-z]{2,}\s*$", s)


def table_key(t):
    """Use intact cell boundaries for matches, repetitions and column anchors."""
    if t.get("table_issue") or t.get("unverifiable"):
        return None
    if "cells" in t:
        rows = t["cells"]
    elif "valid" in t:
        rows = table_rows(t.get("rendering", t["text"]))
    else:
        rows = native_rows(t)
    return tuple(tuple(" ".join(cell.split()) for cell in row) for row in rows)


def compatible(n, o):
    if n.get("unverifiable") or not o["valid"] or n["kind"] != o["kind"]:
        return False
    raw = o["text"].strip()
    if n["kind"] == "math":
        return verified_math(n.get("fingerprint", n["text"]), raw[2:-2])
    if n["kind"] != "table":
        return False

    grid = table_key(n)
    return bool(grid) and grid == table_key(o)


_HTML = re.compile(r"^</?(?:table|thead|tbody|tfoot|tr|th|td)\b", re.I)
_ENV = re.compile(r"^\\begin\{(equation\*?|align\*?|aligned|gather\*?|tabular)\}")


def _start(s):
    return s.startswith(("$$", r"\[", r"\]")) or _HTML.match(s) or _ENV.match(s)


_TABLE_BOUNDARY = re.compile(r"<(/?)table\b", re.I)


def _html_end(lines, start):
    # A nested table is not supported. Keep it inside the parent so its
    # cells cannot be re-used as a separate, independently verified table.
    depth, i = 0, start
    while i < len(lines):
        if i > start and (lines[i].strip().startswith(("$$", r"\[")) or table_start(lines,i)):
            return i
        if not lines[i].strip():
            blank = i
            while i < len(lines) and not lines[i].strip():
                i += 1
            if i == len(lines) or not _HTML.match(lines[i].strip()):
                return blank
        for boundary in _TABLE_BOUNDARY.finditer(lines[i]):
            depth += -1 if boundary[1] else 1
        i += 1
        if depth <= 0 and (depth < 0 or "</table" in lines[i-1].lower()):
            break
    return i


def parse(text, *, read_table=table_rows):
    """Segment OCR once. Block IDs and inclusive line ranges are page-local."""
    lines = text.splitlines()
    blocks = []

    def emit(kind, start, end, valid=True):
        blocks.append(dict(id=f"o{len(blocks)}", kind=kind, lines=[start+1, end],
                           text="\n".join(lines[start:end]), valid=valid))

    def emit_table(start, end):
        rows = read_table("\n".join(lines[start:end]))
        emit("table", start, end, bool(rows))
        if rows:
            blocks[-1]["cells"] = rows

    i = 0
    while i < len(lines):
        s = lines[i].strip()
        if not s:
            i += 1
            continue
        start = i
        i += 1
        if _HTML.match(s):
            i = _html_end(lines, start)
            emit_table(start, i)
        elif _start(s):
            env = _ENV.match(s)
            if env:
                close = r"\end{" + env[1] + "}"
            else:
                close = "$$" if s.startswith("$$") else r"\]"
            # Stop an unclosed display at the next paragraph boundary.
            first = s[2:] if close == "$$" else s
            closed = close in first
            while i < len(lines) and not closed:
                line = lines[i].strip()
                if not line or _HTML.match(line) or (not env and table_start(lines,i)):
                    break
                if not env and (line.startswith(r"\[") or
                                (line.startswith("$$") and (close != "$$" or line != "$$"))):
                    break
                closed = close in line
                i += 1
            if env:
                # Unsupported environments stay atomic and are never flattened.
                emit("table" if env[1] == "tabular" else "math", start, i, False)
            else:
                raw = "\n".join(lines[start:i]).strip()
                ok = (closed and raw.startswith(("$$", r"\[")) and raw.endswith(close)
                      and _formula(raw[2:-2]) is not None)
                emit("math", start, i, ok)
        elif table_start(lines, start):
            while i < len(lines) and _PIPE.search(lines[i]) and not _start(lines[i].strip()):
                i += 1
            emit_table(start, i)
        else:
            while (i < len(lines) and lines[i].strip() and not table_start(lines, i)
                   and not _start(lines[i].strip())):
                i += 1
            emit("text", start, i)
    return blocks
