"""Pure paragraph fusion. No PDF dependency, engine selection, or external I/O."""
import re
from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import groupby

from math_validation import math_plain, printed_scripts, verified_math
from plain_ocr import verify_plain
from structures import compatible, parse, table_rows, valid_inline, table_key
from token_map import TOKEN, key, tokens, spacing_map, compact_map, gap_diagnostic

INLINE = re.compile(r"(?<!\\)\$([^$\n]+)\$|\\\((.+?)\\\)")
LIMIT = 3
LINE_LIMIT = 12
MIN_SCORE = .76

def cleanup(text, witness=""):
    """Never infer a compound from a line break alone."""
    changes=[]
    def join(m):
        a,b=m.groups()
        word=a+b
        if re.search(r"(?<!\w)"+re.escape(word)+r"(?!\w)",witness,re.I):
            changes.append([m.group(),word])
            return word
        return a+"-"+b
    text=re.sub(r"\b([^\W\d_]{2,})-\s*\n\s*([a-z][a-z]+)",join,text)
    text=re.sub(r"(?<=[\u3400-\u9fff])\s*\n\s*(?=[\u3400-\u9fff])","",text)
    return re.sub(r"[ \t]*\n[ \t]*"," ",text).strip(),changes

def inline_text(match, native):
    # Match a compact form such as x_i only if it occurs in the text layer.
    # This is a candidate for alignment. Projection checks the exact span again.
    body = match[1] or match[2]
    if native and body not in native:
        compact = math_plain(body)
        if compact:
            if compact in native:
                return compact
            printed = printed_scripts(compact)
            if printed in native:
                return printed
    return body

def unmark(s, native=""):
    return INLINE.sub(lambda m: inline_text(m, native), s)


def signature(t):
    """Content key shared by repetition checks and column anchors."""
    ocr = "valid" in t
    if ocr and not t["valid"]:
        return "invalid", t["id"]
    if t["kind"] == "math":
        body = t.get("rendering", t["text"]).strip()[2:-2] if ocr else t.get("fingerprint", t["text"])
        return "math", math_plain(body) or ("unsupported", ocr, body)
    if t["kind"] == "table":
        return "table", table_key(t) or ("unsupported", ocr, t["text"])
    return "text", key(" ".join((unmark(t["text"]) if ocr else t["text"]).split()))


def exact_anchor(native, ocr):
    """A normalized signature proposes a match. Moving it requires stronger evidence."""
    if native.get("unverifiable"):
        return False
    if native["kind"] != "text":
        if "verified_for" in ocr:
            return native["refs"] == ocr["verified_for"]
        return compatible(native, ocr)
    if len(tokens(native["text"])) > 400:
        return False
    result = project([native], [ocr])
    return result is not None and not result[1]  # No word conflicts, even after case folding.


def column_order(a, b, counts):
    """Reorder only a complete, uniquely witnessed two-column band.

    OCR may read the right column first or interleave the two. Require each
    column's internal order to be intact and no intervening foreign blocks.
    The audit array and the physical line numbers always stay in OCR order.
    """
    ordered = b.copy()
    positions = {signature(t): j for j, t in enumerate(b)}
    for in_columns, group in groupby(a, lambda t: "column" in t):
        if not in_columns:
            continue
        band = list(group)
        sides = [t["column"] for t in band]
        if set(sides) != {0, 1} or sides != sorted(sides):
            continue
        keys = [signature(t) for t in band]
        if any(counts[0][k] != 1 or counts[1][k] != 1 for k in keys):
            continue
        indices = [positions[k] for k in keys]
        first, last = min(indices), max(indices)
        split = sides.index(1)
        if (last - first + 1 != len(band) or indices == sorted(indices)
                or indices[:split] != sorted(indices[:split])
                or indices[split:] != sorted(indices[split:])):
            continue
        if not all(exact_anchor(t, b[j]) for t, j in zip(band, indices)):
            continue
        ordered[first:last+1] = [dict(b[j], order_repaired=True) for j in indices]
    return ordered


def span_score(x, y, left, right, blocks):
    """Check each component, so a long match cannot subsidize a short mismatch."""
    if not x or not y or max(len(x), len(y)) > 400:
        return 0
    # Reconcile reversible spacing first, including opposite splits that cancel
    # in total length. Score each physical block in aligned units. A boundary
    # inside a word is never eligible for transfer in either direction.
    if x != y:
        mapping = spacing_map(x, y)
        if mapping:
            lmap = {end:k for k, (_,end,_,_) in enumerate(mapping,1)}
            rmap = {stop:k for k, (_,_,_,stop) in enumerate(mapping,1)}
            if not all(k in lmap for k in left) or not all(k in rmap for k in right):
                return 0
            left = [lmap[k] for k in left]
            right = [rmap[k] for k in right]
            x = tuple(x[i:end] for i,end,_,_ in mapping)
            y = tuple(y[j:stop] for _,_,j,stop in mapping)
        elif len(x) != len(y):
            return 0
    # A common boundary is two independent matches. Let the path split here
    # so a bad projection on one side cannot invalidate its neighbour.
    if set(left[:-1]).intersection(right[:-1]):
        return 0
    for k, cut in enumerate(left[:-1]):
        before, after = blocks[k:k+2]
        if before.get("heading") or after.get("heading"):
            return 0
        if before.get("column") == after.get("column"):
            continue
        # A sentence may continue across a gutter, never across a spanning block.
        if (before.get("column") != 0 or after.get("column") != 1
                or re.search(r"""[.!?。！？:：][”’"」』]?$""", before["text"])
                or not re.match(r"[a-z\u3400-\u9fff\u3040-\u30ff]", after["text"])
                or x[cut-1:cut+1] != y[cut-1:cut+1]):
            return 0
    if x == y:
        return 1.0
    matches = [l == r for l, r in zip(x, y)]
    for ends in (left, right):
        start = 0
        for end in ends:
            if sum(matches[start:end]) < MIN_SCORE * (end - start):
                return 0
            start = end
    return sum(matches) / len(matches)


def align(a,b,ambiguous_indices=None):
    """Global monotone shortest path. Skip edges cover omissions on either side."""
    m,n=len(a),len(b)
    if max(m,n)>100 or sum(len(x["text"]) for x in a+b)>50000:
        return [(i,0,1,0,0) for i in range(m)]+[(m,j,0,1,0) for j in range(n)]
    native_text = "\n".join(t["text"] for t in a)
    @lru_cache(None)
    def words(side,i):
        text = unmark(b[i]["text"], native_text) if side else a[i]["text"]
        return tuple(key(t) for t in tokens(text))

    # When a block has a unique exact counterpart, do not let a near-duplicate
    # claim it as a substitution merely because OCR read the columns backwards.
    def unique(keys):
        counts = Counter(keys)
        return {k: i for i, k in enumerate(keys) if counts[k] == 1}
    native_keys, ocr_keys = list(map(signature, a)), list(map(signature, b))
    native, ocr = unique(native_keys), unique(ocr_keys)
    anchors = {i: ocr[k] for k, i in native.items() if k in ocr}
    reverse = {j: i for i, j in anchors.items()}

    @lru_cache(None)
    def span(side, start, size):
        values, ends = [], []
        for index in range(start, start + size):
            values.extend(words(side, index))
            ends.append(len(values))
        return tuple(values), ends

    costs={(0,0):0}
    back={}
    for i in range(m+1):
        for j in range(n+1):
            def edge(u,v,cost,score=0):
                dst=(i+u,j+v)
                total=costs[i,j]+cost
                best = costs.get(dst,float("inf"))
                if total < best - 1e-9:
                    costs[dst] = total
                    back[dst] = [(i,j,u,v,score)]
                elif abs(total-best) <= 1e-9:
                    back[dst].append((i,j,u,v,score))
            if i<m:
                edge(1,0,.62)
            if j<n:
                edge(0,1,.62)
            if i==m or j==n or a[i]["kind"]!=b[j]["kind"]:
                continue
            if a[i]["kind"]!="text":
                if a[i].get("unverifiable") or a[i].get("table_issue"):
                    continue
                if "verified_for" in b[j]:
                    matched = a[i]["refs"] == b[j]["verified_for"]
                elif a[i]["kind"] == "table":
                    matched = native_keys[i] == ocr_keys[j]
                else:
                    matched = compatible(a[i], b[j])
                if matched:
                    edge(1,1,0,1)
                continue
            for u in range(1,min(LINE_LIMIT,m-i)+1):
                if a[i+u-1]["kind"]!="text":
                    break
                x,left=span(0,i,u)
                max_v = LINE_LIMIT if u == 1 else (1 if u > LIMIT else LIMIT)
                for v in range(1,min(max_v,n-j)+1):
                    if b[j+v-1]["kind"]!="text":
                        break
                    y,right=span(1,j,v)
                    if (max(u,v)>LIMIT and x!=y) or abs(len(x)-len(y))>2:
                        continue
                    if (any(k in anchors and not j <= anchors[k] < j+v for k in range(i,i+u))
                            or any(k in reverse and not i <= reverse[k] < i+u for k in range(j,j+v))):
                        continue
                    sim = span_score(x, y, left, right, a[i:i+u])
                    if sim>=MIN_SCORE:
                        edge(u,v,(1-sim)*(u+v)+.09*(u+v-2),sim)
    if ambiguous_indices is not None:
        # Walk the optimal predecessor DAG once. Different orders of identical
        # skip operations are equivalent. Different assignments are not.
        stack, visited, assigned = [(m,n)], set(), {}
        while stack:
            node = stack.pop()
            if node in visited:
                continue
            visited.add(node)
            for i,j,u,v,_ in back.get(node,()):
                stack.append((i,j))
                for side, start, size, other in ((0,i,u,(j,v) if v else None),
                                                  (1,j,v,(i,u) if u else None)):
                    for k in range(start, start+size):
                        slot = (side,k)
                        if assigned.setdefault(slot,other) != other:
                            ambiguous_indices.add(slot)
    path=[]
    while m or n:
        step=back[m,n][0]
        path.append(step)
        m,n=step[:2]
    return path[::-1]

def isolated_gaps(path, a, b):
    """Diagnose omissions without assigning an OCR ID twice or changing the text."""
    annotations = {}
    gap = []
    for i, j, u, v, _ in [*path, (0, 0, 1, 1, 0)]:
        if not u or not v:
            gap.append((i, j, u, v))
            continue
        if len(gap) == 2 and gap[0][2] != gap[1][2]:
            left = next(x for x, _, l, _ in gap if l)
            right = next(y for _, y, _, r in gap if r)
            n, o = a[left], b[right]
            if n["kind"] == o["kind"] == "text" and not n["joins"]:
                edits = gap_diagnostic(n["text"], unmark(o["text"]))
                if edits:
                    annotations[right] = dict(candidate_refs=n["refs"], diagnostic_edits=edits)
        gap = []
    return annotations


def project(a,b):
    """Project only uniquely anchored cuts. OCR never supplies ordinary words."""
    native = a[0]["text"]
    for block in a[1:]:
        following = block["text"]
        separator = "" if re.match(r"[\u3400-\u9fff]{2}",native[-1:]+following[:1]) else " "
        native += separator + following
    nt = list(TOKEN.finditer(native))
    ot = []
    bounds = []
    for block in b:
        start = len(ot)
        ot.extend(tokens(unmark(block["text"],native)))
        if len(ot) == start:
            return None
        bounds.append((start, len(ot)))
    if not nt:
        return None
    original = [t.group() for t in nt]
    x, y = [key(t) for t in original], [key(t) for t in ot]
    spans = None if x == y else spacing_map(x, y)
    if spans is None:
        if len(x) != len(y):
            return None
        # Equal length can still hide a shift, a dropped number or a moved phrase.
        if x != y and any(op in ("insert","delete") or
                (op=="replace" and (i2-i!=j2-j or i2-i>2))
                for op,i,i2,j,j2 in SequenceMatcher(None,x,y,autojunk=False).get_opcodes()):
            return None
        spans = [(i,i+1,i,i+1) for i in range(len(x))]
    edits = []
    # Map OCR boundaries to native coordinates. No cut inside a split word.
    boundary = {0:0}
    anchored = set()
    for i, end, j, stop in spans:
        boundary[stop] = end
        if end-i == stop-j == 1 and x[i] == y[j]:
            anchored.add(j)
        if original[i:end] != ot[j:stop]:
            lo, hi = nt[i].start(), nt[end-1].end()
            edits.append(dict(token=i, native=native[lo:hi], ocr=" ".join(ot[j:stop]),
                              offset=[lo,hi], native_tokens=[i,end], ocr_tokens=[j,stop]))
    # A second occurrence of a compound elsewhere in the matched group is
    # not evidence for the repaired position. Require a one-to-one witness.
    repaired = {key(word) for block in a for _,word in block.get("joins",[])}
    if repaired and any(x[i] in repaired and (j not in anchored or end-i != 1 or stop-j != 1)
                        for i,end,j,stop in spans):
        return None
    if len(edits) > max(1, len(spans)//4):
        return None
    # A correct long paragraph cannot vouch for a completely unrelated short
    # heading in the same many-to-many candidate. Check support on both sides.
    native_cursor = 0
    for block in a:
        stop = native_cursor + len(tokens(block["text"]))
        if not any(i >= native_cursor and end <= stop and j in anchored
                   for i,end,j,_ in spans):
            return None
        native_cursor = stop
    cuts, replacements = [], []
    for k, (block, (cursor, limit)) in enumerate(zip(b, bounds)):
        s = block["text"]
        if (cursor not in boundary or limit not in boundary
                or not any(k in anchored for k in range(cursor,limit))):
            return None
        if k and re.search(r"[.!?。！？][”’\"]?$", b[k-1]["text"]):
            if not {cursor-1, cursor} <= anchored:
                return None
            pos = boundary[cursor]
            cuts.append((nt[pos-1].end(), nt[pos].start(), "\n\n"))
        rest = INLINE.sub("", s)
        if re.search(r"</?table\b", rest, re.I) or any(marker in rest for marker in ("$",r"\(",r"\)",r"\[",r"\]")):
            return None
        # Use the same script aliases for comparison and offset tracking.
        # Prefix token counts are unsafe for a$1$ 1, which unmarks to a1 1.
        plain_tokens = list(TOKEN.finditer(unmark(s,native)))
        starts = {t.start(): cursor+k for k,t in enumerate(plain_tokens)}
        ends = {t.end(): cursor+k+1 for k,t in enumerate(plain_tokens)}
        removed = 0
        for match in INLINE.finditer(s):
            body = match[1] or match[2]
            if not valid_inline(body):
                return None
            p = match.start()-removed
            alias = inline_text(match, native)
            removed += len(match.group())-len(alias)
            start = starts.get(p + len(alias)-len(alias.lstrip()))
            end = ends.get(p + len(alias.rstrip()))
            if start is None or end is None:
                return None
            if (start>=end or end>limit or not set(range(start-1,end+1)) <= anchored
                    or start not in boundary or end not in boundary):
                return None
            lo, hi = nt[boundary[start]].start(), nt[boundary[end]-1].end()
            if not verified_math(native[lo:hi],body):
                return None
            replacements.append((lo, hi, match.group()))
    projection = None
    if any("fingerprint" in t for t in a):
        # Never emit inferred script markers as ordinary prose. Every marker
        # must lie inside a verified OCR formula, otherwise use the original PDF.
        if any(not any(lo <= marker.start() < hi for lo, hi, _ in replacements)
               for marker in re.finditer(r"[_^]", native)):
            return None
        projection = native
    for lo,hi,val in sorted(cuts+replacements,reverse=True):
        native=native[:lo]+val+native[hi:]
    return native,edits,replacements,cuts,projection,compact_map(spans, original, ot)


def fuse(blocks,ocr,*,plain_tesseract=False):
    # Bound expensive parsing and witness searches before processing huge pages.
    over_budget = len(blocks) > 100 or len(ocr) + sum(len(t["text"]) for t in blocks) > 50000
    b = [] if over_budget else parse(ocr, read_table=table_rows)
    if plain_tesseract and not over_budget:
        b = verify_plain(blocks,b)
    if over_budget or len(b)>100:
        items = [dict(kind=t["kind"], text=t["text"], source="native_fallback",
                      refs=t["refs"], ocr=[], reason="alignment_budget", score=0, joins=[])
                 for t in blocks]
        rejected = [dict(id="o0", kind="page", text=ocr, valid=False,
                         lines=[1, len(ocr.splitlines())])] if ocr else []
        return items, rejected, [dict(id=t["id"], reason="alignment_budget") for t in rejected]
    raw = b
    a=[]
    for t in blocks:
        text,joins=cleanup(t.get("fingerprint",t["text"]),ocr) if t["kind"]=="text" else (t["text"],[])
        a.append(dict(t,text=text,joins=joins))
    counts=[Counter(map(signature,seq)) for seq in (a,raw)]
    b = column_order(a, raw, counts)
    def ambiguous(t):
        sig=signature(t)
        return max(c[sig] for c in counts)>1 and counts[0][sig]!=counts[1][sig]
    out=[]
    excluded=[]
    ties=set()
    path=align(a,b,ties)
    diagnostics=isolated_gaps(path,a,b)
    for i,j,u,v,score in path:
        left,right=a[i:i+u],b[j:j+v]
        if not u:
            reason = "ambiguous_alignment" if (1,j) in ties else "unmatched_ocr"
            excluded.append(dict(id=b[j]["id"],reason=reason,**diagnostics.get(j,{})))
            continue
        reason=None
        if a[i].get("table_issue"):
            reason = a[i]["table_issue"]
        elif any(ambiguous(t) for t in left+right):
            reason="ambiguous_repeat"
        elif (any((0,k) in ties for k in range(i,i+u))
              or any((1,k) in ties for k in range(j,j+v))):
            reason="ambiguous_alignment"
        elif not v:
            reason = ("overlap_conflict" if a[i].get("unverifiable") else
                      "unmatched_native" if a[i]["kind"]=="text" else "structure_unverified")
        elif a[i]["kind"]=="text":
            # A repair is permitted only with evidence inside this aligned span.
            local=" ".join(t["text"] for t in right)
            if any(not re.search(r"(?<!\w)"+re.escape(joined)+r"(?!\w)",local,re.I)
                   for t in left for _,joined in t["joins"]):
                reason="unverified_join"
            else:
                result=project(left,right)
                if not result:
                    reason="unsafe_projection"
        if reason:
            for t in blocks[i:i+u]:
                original=cleanup(t["text"])[0] if t["kind"]=="text" else t["text"]
                out.append(dict(text=original,kind=t["kind"],source="native_fallback",
                                refs=t["refs"],ocr=[],reason=reason,score=round(score,4),joins=[]))
            excluded.extend(dict(id=t["id"],reason=reason) for t in right)
            continue
        item=dict(kind=a[i]["kind"],refs=[r for t in left for r in t["refs"]],
                  ocr=[t["id"] for t in right],score=round(score,4),
                  joins=[change for t in left for change in t["joins"]])
        if any(t.get("order_repaired") for t in right):
            item["order_repaired"] = True
        if a[i]["kind"]=="text":
            text,edits,inline,cuts,projection,mapping=result
            item.update(text=text,source="native_words_ocr_layout",conflicts=edits,inline=inline,cuts=cuts,
                        token_alignment=mapping)
            if projection is not None:
                item["projection"] = projection
        elif "verified_for" in b[j]:
            item.update(text=b[j]["rendering"], source="native_verified_structure",
                        reason="plain_ocr_verified")
        else:
            item.update(text=b[j]["text"],source="ocr_structure")
        out.append(item)
    return out,raw,excluded
