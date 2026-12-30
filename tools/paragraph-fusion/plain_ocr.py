"""Recover simple structures when plain Tesseract independently confirms every cell.

Never reformat untrusted OCR as Markdown. The original OCR lines remain in the
audit. A new, explicitly labelled rendering comes from the native region only.
"""
from collections import Counter, defaultdict
import re

from structures import math_plain, table_rows


def native_rendering(block):
    if block.get("unverifiable") or block.get("table_issue"):
        return None
    if block["kind"] == "math":
        s = block["text"].strip()
        # One scalar left hand side, no TeX, grouping, subscripts or fractions.
        if (block.get("fingerprint") or not re.fullmatch(
                r"[A-Za-z] *= *[A-Za-z0-9.+*/ −-]{1,70}",s)
                or re.search(r"\d\s+\d",s) or re.search(r"[+*/.−-]$",s)):
            return None
        return (math_plain(s),), "$$" + s + "$$"
    if block["kind"] != "table":
        return None
    rows = block.get("cells", [])
    if not 2 <= len(rows) <= 40 or not 2 <= len(rows[0]) <= 12:
        return None
    # No missing cells, whitespace-bearing labels, escaping, merged cells,
    # Markdown metacharacters, or row/column inference from prose.
    if (any(len(row)!=len(rows[0]) for row in rows)
            or any(not re.fullmatch(r"[^\W_]+(?:[.−+-][^\W_]+)*", cell) for row in rows for cell in row)
            or any(not cell.isalpha() for cell in rows[0])
            or any(not any(re.fullmatch(r"[+−-]?\d+(?:\.\d+)?", c) for c in row)
                   for row in rows[1:])):
        return None
    rendered = ["| " + " | ".join(row) + " |" for row in rows]
    rendered.insert(1, "| " + " | ".join(["---"]*len(rows[0])) + " |")
    markup = "\n".join(rendered)
    if table_rows(markup) != rows:
        return None
    return tuple(" ".join(row) for row in rows), markup


def verify_plain(native, parsed):
    """Find unique whole lines in plain prose blocks, then restore page-local IDs."""
    regions = defaultdict(list)
    for n in native:
        region = native_rendering(n)
        if region:
            signature, markup = region
            regions[(n["kind"], signature)].append((n["refs"], markup))
    if not regions or len(parsed) > 100:
        return parsed
    groups = [b["text"].splitlines() if b["kind"]=="text" else [] for b in parsed]
    if sum(map(len, groups)) > 1000:
        return parsed
    positions = defaultdict(list)
    for idx, lines in enumerate(groups):
        words = [" ".join(line.split()) for line in lines]
        for start, line in enumerate(words):
            if "=" in line:
                positions[("math", math_plain(line))].append((idx,start))
            positions[("table", line)].append((idx,start))
    proposals, coverage = {}, Counter()
    for (kind, expected), entries in regions.items():
        if len(entries) != 1:
            continue
        matches = [(idx, start) for idx, start in positions.get((kind,expected[0]), [])
                   if kind=="math" or tuple(" ".join(t.split())
                        for t in groups[idx][start:start+len(expected)]) == expected]
        if len(matches) != 1:
            continue
        idx,start = matches[0]
        end = start + len(expected)
        if kind=="table":
            width = len(expected[0].split())
            adjacent = [groups[idx][i].split() for i in (start-1,end)
                        if 0 <= i < len(groups[idx])]
            if any(len(row)==width and any(re.fullmatch(r"[+−-]?\d+(?:\.\d+)?",cell) for cell in row)
                   for row in adjacent):
                continue
        coverage.update((idx,i) for i in range(start,end))
        proposals[(idx,start)] = (end, kind, *entries[0])
    result = []
    for idx, block in enumerate(parsed):
        lines = groups[idx]
        if not lines:
            result.append(block)
            continue
        first = block["lines"][0]
        def emit(lo, hi, kind="text", **extra):
            if hi > lo:
                result.append(dict(kind=kind, valid=True, lines=[first+lo, first+hi-1],
                                   text="\n".join(lines[lo:hi]), **extra))
        cursor = 0
        for start in range(len(lines)):
            proposal = proposals.get((idx,start))
            if not proposal:
                continue
            end, kind, refs, markup = proposal
            if any(coverage[idx,i]!=1 for i in range(start,end)):
                continue
            emit(cursor,start)
            emit(start,end,kind,verified_for=refs,rendering=markup)
            cursor = end
        emit(cursor,len(lines))
    return [dict(row,id=f"o{i}") for i,row in enumerate(result)]
