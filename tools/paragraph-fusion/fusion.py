"""Pure paragraph fusion. No PDF dependency, engine selection, or external I/O."""
import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache
from html.parser import HTMLParser
from itertools import groupby

from math_validation import math_plain, printed_scripts, verified_math

TOKEN = re.compile(r"[\u3400-\u9fff\u3040-\u30ff]|[^\W_\u3400-\u9fff\u3040-\u30ff]+|[^\s]")
INLINE = re.compile(r"(?<!\\)\$([^$\n]+)\$|\\\((.+?)\\\)")
LIMIT = 3
MIN_SCORE = .76

def key(s):
    return unicodedata.normalize("NFKC",s).casefold()

def tokens(s):
    return TOKEN.findall(s)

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

class Table(HTMLParser):
    """A deliberately small inert table dialect. Reject broken tags and attributes."""
    def __init__(self):
        super().__init__()
        self.stack=[]
        self.rows=[]
        self.ok=True
    def handle_starttag(self,tag,attrs):
        parents={"table":[None],"thead":["table"],"tbody":["table"],"tfoot":["table"],
                 "tr":["table","thead","tbody","tfoot"],"td":["tr"],"th":["tr"]}
        if (self.stack[-1] if self.stack else None) not in parents.get(tag,[]) or attrs:
            self.ok=False
            return
        self.stack.append(tag)
        if tag=="tr":
            self.rows.append([])
        if tag in ("td","th"):
            self.rows[-1].append("")
    def handle_startendtag(self, tag, attrs):
        # HTML cells require explicit closing tags in the supported dialect.
        self.ok = False
    def handle_endtag(self,tag):
        if not self.stack or self.stack.pop()!=tag:
            self.ok=False
    def handle_data(self,data):
        if self.stack and self.stack[-1] in ("td","th"):
            self.rows[-1][-1]+=data
        elif data.strip():
            self.ok=False
    def handle_comment(self,data):
        self.ok=False

def markdown_cells(line):
    # Strip at most one unescaped border per side. Keep adjacent empty
    # cells and interpret a single escaped pipe as cell content.
    body = line.strip().removeprefix("|")
    if body.endswith("|") and not body.endswith(r"\|"):
        body = body[:-1]
    return [cell.strip().replace(r"\|", "|") for cell in re.split(r"(?<!\\)\|", body)]


def divider(cells):
    return all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells)


def table_start(lines, i):
    header = lines[i].strip()
    return ("|" in header and
            (header.startswith("|") or
             (i + 1 < len(lines) and "|" in lines[i+1] and
              divider(markdown_cells(lines[i+1])))))


def table_rows(s):
    if s.lower().startswith("<table"):
        if "<!" in s or "<?" in s:
            return []
        parser=Table()
        parser.feed(s)
        parser.close()
        rows=parser.rows if parser.ok and not parser.stack and s.lower().count("<table")==1 else []
    else:
        if r"\\|" in s:  # Ambiguous multi-backslash escapes are unsupported.
            return []
        rows=[markdown_cells(line) for line in s.splitlines()]
        if len(rows)<3 or len(rows[1])!=len(rows[0]) or not divider(rows[1]):
            return []
        del rows[1]
    if len(rows)<2 or len(rows[0])<2 or any(len(row)!=len(rows[0]) for row in rows):
        return []
    return rows

def parse(text):
    """Segment Markdown with display/table precedence. IDs index this page only."""
    lines=text.splitlines()
    blocks=[]
    def emit(kind,start,end,valid=True):
        blocks.append(dict(id=f"o{len(blocks)}",kind=kind,lines=[start+1,end],
                           text="\n".join(lines[start:end]),valid=valid))
    def emit_table(start, end):
        rows = table_rows("\n".join(lines[start:end]).strip())
        emit("table", start, end, bool(rows))
        if rows:
            blocks[-1]["cells"] = rows
    i=0
    while i<len(lines):
        s=lines[i].strip()
        if not s:
            i+=1
            continue
        start=i
        i+=1
        if s.startswith(("$$",r"\[")) or s.lower().startswith("<table"):
            html=s.lower().startswith("<table")
            end="</table>" if html else ("$$" if s.startswith("$$") else r"\]")
            # A damaged opener is local to its block. Never consume the next
            # paragraph, another display opener or an adjacent verified table.
            while i < len(lines):
                previous = lines[i-1].strip().lower()
                if previous.endswith(end) and (i > start + 1 or len(s) > len(end)):
                    break
                following = lines[i].strip().lower()
                if not following or (following != end and
                        (following.startswith(("$$", r"\[", "<table")) or table_start(lines, i))):
                    break
                i += 1
            if html:
                emit_table(start, i)
                continue
            raw="\n".join(lines[start:i]).strip()
            ok=raw.lower().endswith(end) and len(raw)>2*len(end)
            if end=="$$":
                ok=ok and raw.count("$$")==2
            else:
                ok=ok and raw.count(r"\[")==raw.count(r"\]")==1
            emit("math",start,i,ok)
        elif table_start(lines, i-1):
            while i<len(lines) and "|" in lines[i] and not lines[i].strip().lower().startswith(("$$",r"\[","<table")):
                i+=1
            emit_table(start, i)
        else:
            while (i<len(lines) and lines[i].strip() and not table_start(lines,i)
                   and not lines[i].strip().lower().startswith(("$$",r"\[","<table"))):
                i+=1
            emit("text",start,i)
    return blocks

def table_key(t):
    """One shape-aware comparison for matches, repeats and column anchors."""
    if t.get("table_issue"):
        return None
    if "cells" in t:
        rows = t["cells"]
    elif "valid" in t:
        rows = table_rows(t["text"].strip())
    else:
        # Compatibility for hand-authored text-only blocks from the first trial.
        rows = [line.split("|") for line in t["text"].splitlines()]
    return tuple(tuple(" ".join(cell.split()) for cell in row) for row in rows)


def compatible(n,o):
    if not o["valid"] or n["kind"]!=o["kind"]:
        return False
    raw=o["text"].strip()
    if n["kind"]=="math":
        return verified_math(n.get("fingerprint",n["text"]),raw[2:-2])
    grid = table_key(n)
    return bool(grid) and grid == table_key(o)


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
        body = t["text"].strip()[2:-2] if ocr else t.get("fingerprint", t["text"])
        return "math", math_plain(body) or ("unsupported", ocr, body)
    if t["kind"] == "table":
        return "table", table_key(t) or ("unsupported", ocr, t["text"])
    return "text", key(" ".join((unmark(t["text"]) if ocr else t["text"]).split()))


def exact_anchor(native, ocr):
    """A normalized signature proposes a match. Moving it requires stronger evidence."""
    if native["kind"] != "text":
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
    if not x or len(x) != len(y) or len(x) > 400:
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


def align(a,b):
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
                if total<costs.get(dst,float("inf")):
                    costs[dst]=total
                    back[dst]=(i,j,u,v,score)
            if i<m:
                edge(1,0,.62)
            if j<n:
                edge(0,1,.62)
            if i==m or j==n or a[i]["kind"]!=b[j]["kind"]:
                continue
            if a[i]["kind"]!="text":
                # Reuse the grid keys for every candidate. Invalid and unsupported
                # tables have distinct signatures on the two sides.
                if a[i]["kind"] == "table":
                    matched = native_keys[i] == ocr_keys[j]
                else:
                    matched = compatible(a[i], b[j])
                if matched:
                    edge(1,1,0,1)
                continue
            for u in range(1,min(LIMIT,m-i)+1):
                if a[i+u-1]["kind"]!="text":
                    break
                x,left=span(0,i,u)
                for v in range(1,min(LIMIT,n-j)+1):
                    if b[j+v-1]["kind"]!="text":
                        break
                    y,right=span(1,j,v)
                    if len(x) != len(y):
                        continue
                    if (any(k in anchors and not j <= anchors[k] < j+v for k in range(i,i+u))
                            or any(k in reverse and not i <= reverse[k] < i+u for k in range(j,j+v))):
                        continue
                    sim = span_score(x, y, left, right, a[i:i+u])
                    if sim>=MIN_SCORE:
                        edge(u,v,(1-sim)*(u+v)+.09*(u+v-2),sim)
    path=[]
    while m or n:
        step=back[m,n]
        path.append(step)
        m,n=step[:2]
    return path[::-1]

def project(a,b):
    """Copy native slices at verified OCR boundaries. Return None on unsafe edits."""
    native = a[0]["text"]
    for block in a[1:]:
        following = block["text"]
        separator = "" if re.match(r"[\u3400-\u9fff]{2}",native[-1:]+following[:1]) else " "
        native += separator + following
    nt=list(TOKEN.finditer(native))
    ot=[t for x in b for t in tokens(unmark(x["text"], native))]
    if len(nt)!=len(ot) or not nt:
        return None
    x=[key(t.group()) for t in nt]
    y=[key(t) for t in ot]
    # An insertion plus deletion can have equal total length. Refuse shifted spans.
    if x != y and any(op in ("insert","delete") or (op=="replace" and (i2-i!=j2-j or i2-i>2))
           for op,i,i2,j,j2 in SequenceMatcher(None,x,y,autojunk=False).get_opcodes()):
        return None
    edits=[{"token":i,"native":t.group(),"ocr":ot[i],"offset":list(t.span())}
           for i,t in enumerate(nt) if t.group()!=ot[i]]
    if len(edits)>max(1,len(nt)//4):
        return None
    cuts=[]
    replacements=[]
    cursor=0
    for k,block in enumerate(b):
        s=block["text"]
        if k and (cursor==0 or cursor>=len(nt)):
            return None
        if k and re.search(r"[.!?。！？][”’\"]?$",b[k-1]["text"]):
            if x[cursor-1]!=y[cursor-1] or x[cursor]!=y[cursor]:
                return None
            cuts.append((nt[cursor-1].end(),nt[cursor].start(),"\n\n"))
        if "$" in INLINE.sub("",s) or r"\(" in INLINE.sub("",s) or r"\)" in INLINE.sub("",s):
            return None
        for match in INLINE.finditer(s):
            start=cursor+len(tokens(unmark(s[:match.start()], native)))
            end=start+len(tokens(inline_text(match, native)))
            if not start or end>=len(nt) or start>=end or x[start-1:end+1]!=y[start-1:end+1]:
                return None
            lo,hi=nt[start].start(),nt[end-1].end()
            if not verified_math(native[lo:hi], match[1] or match[2]):
                return None
            replacements.append((lo,hi,match.group()))
        cursor+=len(tokens(unmark(s, native)))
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
    return native,edits,replacements,cuts,projection

def fuse(blocks,ocr):
    # Bound expensive parsing and witness searches before processing huge pages.
    over_budget = len(blocks) > 100 or len(ocr) + sum(len(t["text"]) for t in blocks) > 50000
    if over_budget:
        items = [dict(kind=t["kind"], text=t["text"], source="native_fallback",
                      refs=t["refs"], ocr=[], reason="alignment_budget", score=0, joins=[])
                 for t in blocks]
        rejected = [dict(id="o0", kind="page", text=ocr, valid=False,
                         lines=[1, len(ocr.splitlines())])] if ocr else []
        return items, rejected, [dict(id=t["id"], reason="alignment_budget") for t in rejected]
    raw=parse(ocr)
    a=[]
    for t in blocks:
        text,joins=cleanup(t.get("fingerprint",t["text"]),ocr) if t["kind"]=="text" else (t["text"],[])
        a.append(dict(t,text=text,joins=joins))
    counts=[Counter(map(signature,seq)) for seq in (a,raw)]
    b = column_order(a, raw, counts) if len(raw) <= 100 else raw
    def ambiguous(t):
        sig=signature(t)
        return max(c[sig] for c in counts)>1 and counts[0][sig]!=counts[1][sig]
    out=[]
    excluded=[]
    for i,j,u,v,score in align(a,b):
        left,right=a[i:i+u],b[j:j+v]
        if not u:
            excluded.append(dict(id=b[j]["id"],reason="unmatched_ocr"))
            continue
        reason=None
        if a[i].get("table_issue"):
            reason = a[i]["table_issue"]
        elif any(ambiguous(t) for t in left+right):
            reason="ambiguous_repeat"
        elif not v:
            reason="unmatched_native" if a[i]["kind"]=="text" else "structure_unverified"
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
            text,edits,inline,cuts,projection=result
            item.update(text=text,source="native_words_ocr_layout",conflicts=edits,inline=inline,cuts=cuts)
            if projection is not None:
                item["projection"] = projection
        else:
            item.update(text=b[j]["text"],source="ocr_structure")
        out.append(item)
    return out,raw,excluded
