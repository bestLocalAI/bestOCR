"""PDF adapter. Coordinates in points, top-left origin. No OCR or network."""
from bisect import bisect_right
from collections import defaultdict
import re

HEADING_PT = 17
MATH_SIGN = re.compile(r"[=∑∫≤≥≈]")

def remove_numbers(lines, width):
    """Only isolated small margin digits immediately beside a text line, in runs."""
    groups = defaultdict(list)
    for a in lines:
        x,y,r,b = a["box"]
        if (a["kind"]=="text" and re.fullmatch(r"[0-9]{1,4}",a["text"])
                and (x < .12*width or .44*width < x < .54*width)):
            if any(t["kind"]=="text" and 4 < t["box"][0]-r < 32
                   and abs(t["box"][3]-b)<4 and t["size"] > a["size"]
                   and re.search(r"[^\W\d_]",t["text"]) for t in lines):
                groups[round(x/4)].append(a)
    removed = []
    for group in groups.values():
        run = []
        for a in sorted(group,key=lambda t:t["box"][1])+[None]:
            if run and (not a or int(a["text"]) != int(run[-1]["text"])+1
                        or not 4 < a["box"][1]-run[-1]["box"][1] < 42):
                if len(run)>=3:
                    removed.extend(run)
                run=[]
            run.append(a)
    return [a for a in lines if a not in removed],removed

def _gutter(lines, width):
    """Find repeated, independent row pairs separated by a common blank strip."""
    body = [t for t in lines if t["kind"] == "text" and t["size"] < HEADING_PT]
    if len(body) < 4:
        return None

    def next_row(rows, i):
        # Several PDF text objects may share one baseline (e.g. a running head).
        end = rows[i]["box"][1] + .5 * rows[i]["size"]
        i += 1
        while i < len(rows) and rows[i]["box"][1] < end:
            i += 1
        return i

    def support(cut):
        left = [t for t in body if t["box"][2] < cut - 4]
        right = [t for t in body if t["box"][0] > cut + 4]
        i = j = pairs = 0
        while i < len(left) and j < len(right):
            a, b = left[i], right[j]
            delta = a["box"][1] - b["box"][1]
            # Staggered baselines are common. Each line supports one pair at most.
            if abs(delta) <= max(6, .85 * min(a["size"], b["size"])):
                pairs += 1
                i = next_row(left, i)
                j = next_row(right, j)
            elif delta < 0:
                i += 1
            else:
                j += 1
        # Prefer a strip that also clears unpaired prose. A centred display
        # must not push the gutter aside just because it spans both columns.
        prose = sum(not MATH_SIGN.search(t["text"]) for t in left + right)
        return pairs, prose, -abs(cut - width / 2), cut

    # Bounded search in the central third, favouring the page centre on ties.
    candidates = (width * i / 120 for i in range(40, 81))
    pairs, _, _, cut = max(map(support, candidates))
    return cut if pairs >= 2 else None


def reading_order(lines, width):
    """Split at spanning objects. Keep column-local structures in reading order."""
    ordered = sorted(lines, key=lambda t: (t["box"][1], t["box"][0]))
    cut = _gutter(ordered, width)
    if cut is None:
        return ordered, False

    result = []
    columns = False

    def append_band(band):
        nonlocal columns
        left = [t for t in band if t["box"][0] < cut]
        right = [t for t in band if t["box"][0] >= cut]
        if not left or not right:
            result.extend(band)
            return
        top = max(left[0]["box"][1], right[0]["box"][1])
        bottom = min(max(t["box"][3] for t in rows) for rows in (left, right))
        if top >= bottom:
            result.extend(band)
            return
        columns = True
        # Short outer headings may not physically cross the gutter.
        first = max((i+1 for i, t in enumerate(band)
                     if t["size"] >= HEADING_PT and t["box"][3] < top), default=0)
        last = next((i for i, t in enumerate(band)
                     if t["size"] >= HEADING_PT and t["box"][1] > bottom), len(band))
        result.extend(band[:first])
        body = band[first:last]
        for t in body:
            t["column"] = int(t["box"][0] >= cut)
            t["column_bounds"] = (0, cut) if t["column"] == 0 else (cut, width)
        result.extend(sorted(body, key=lambda t: t["column"]))
        result.extend(band[last:])

    start = 0
    for i, line in enumerate(ordered):
        x, _, r, _ = line["box"]
        if x < cut < r:
            append_band(ordered[start:i])
            result.append(line)
            start = i + 1
    append_band(ordered[start:])
    return result, columns


def group(lines):
    blocks=[]
    for t in lines:
        if blocks:
            last=blocks[-1][-1]
            if (last["kind"]==t["kind"]=="text" and last.get("column")==t.get("column")
                and (t["size"] >= HEADING_PT) == (last["size"] >= HEADING_PT)
                and abs(t["size"]-last["size"])<1.5
                and 0.45*t["size"] < t["box"][1]-last["box"][1] < 1.8*t["size"]
                and abs(t["box"][0]-last["box"][0])<36):
                blocks[-1].append(t)
                continue
        blocks.append([t])
    result = []
    for g in blocks:
        item = dict(kind=g[0]["kind"], text="\n".join(t["text"] for t in g),
                    refs=[t["id"] for t in g])
        if item["kind"] == "table":
            for key in ("cells", "table_issue"):
                if key in g[0]:
                    item[key] = g[0][key]
        if "column" in g[0]:
            item["column"] = g[0]["column"]
        if item["kind"] == "text" and g[0]["size"] >= HEADING_PT:
            item["heading"] = True
        if any("fingerprint" in t for t in g):
            item["fingerprint"] = "\n".join(t.get("fingerprint", t["text"]) for t in g)
        result.append(item)
    return result

def fractions(lines,drawings):
    """Single fraction rule with one numerator, denominator and left-hand side."""
    objects=[]
    for drawing in drawings:
        if len(drawing["items"])!=1 or drawing["items"][0][0]!="l":
            continue
        _,p,q=drawing["items"][0]
        x,r=sorted((p.x,q.x))
        y=p.y
        if abs(q.y-y)>0.5 or not 16<r-x<180:
            continue
        cells=[t for t in lines if x-2<=t["box"][0] and t["box"][2]<=r+2
               and abs((t["box"][1]+t["box"][3])/2-y)<25]
        lhs=[t for t in lines if 0<=x-t["box"][2]<24 and t["text"].endswith("=")
             and t["box"][1]<y<t["box"][3]]
        if len(cells)!=2 or len(lhs)!=1:
            continue
        a,b=sorted(cells,key=lambda t:t["box"][1])
        if not (a["box"][3]<=y+1 and b["box"][1]>=y-1):
            continue
        parts=lhs+[a,b]
        if any(re.search(r"[{}\\]",t["text"]) for t in parts):
            continue
        lines=[t for t in lines if t not in parts]
        objects.append(dict(id=f"f{len(objects)}",kind="math",size=0,
                            box=[lhs[0]["box"][0],a["box"][1],r,b["box"][3]],
                            text="\n".join(t["text"] for t in parts),
                            fingerprint=lhs[0].get("fingerprint",lhs[0]["text"])+r"\frac{"
                                        +a.get("fingerprint",a["text"])+"}{"
                                        +b.get("fingerprint",b["text"])+"}",
                            members=[t["id"] for t in parts]))
    return lines,objects

def image_coverage(page):
    """Estimate union area on a fixed grid. Count overlapping image tiles once."""
    import pymupdf as fitz
    bounds = page.rect * page.derotation_matrix
    if bounds.is_empty:
        return 0
    steps = 256
    masks = [0] * steps
    for image in page.get_image_info():
        rect = fitz.Rect(image["bbox"]) & bounds
        if rect.is_empty:
            continue
        x0, x1 = (round((v - bounds.x0) * steps / bounds.width) for v in (rect.x0, rect.x1))
        y0, y1 = (round((v - bounds.y0) * steps / bounds.height) for v in (rect.y0, rect.y1))
        mask = ((1 << (x1 - x0)) - 1) << x0
        for y in range(y0, y1):
            masks[y] |= mask
    return sum(mask.bit_count() for mask in masks) / (steps * steps)


def script_fingerprint(spans):
    """Use glyph positions only as evidence. Keep the PDF string for fallback."""
    largest = max(spans, key=lambda s: s["size"])
    size, baseline = largest["size"], largest["origin"][1]
    parts = []
    for i, span in enumerate(spans):
        text = span["text"]
        rise = baseline - span["origin"][1]
        if not text.strip() or not size or abs(rise) < .15 * size:
            parts.append(text)
            continue
        # A displaced run without a clear base is not evidence for a flat
        # expression either. An empty key deliberately fails verification.
        prev = spans[i-1] if i else None
        if (not prev or not re.search(r"[\w)\]]$", prev["text"])
                or abs(prev["origin"][1] - baseline) >= .15 * size
                or abs(span["origin"][0] - prev["bbox"][2]) > .25 * size
                or not .45 * size <= span["size"] <= .85 * size
                or abs(rise) > .65 * size or not text.isalnum()):
            return ""
        parts.append(("^" if rise > 0 else "_") + (text if len(text) == 1 else "{"+text+"}"))
    return "".join(parts).strip()


def table_evidence(table, lines):
    """Map each source line to one ruled cell before comparing OCR markup.

    PyMuPDF uses None for a merged position and an empty string for an
    ordinary blank. The flattened fallback string cannot distinguish these.
    """
    rows = table.extract()
    evidence = {"cells": rows}
    boxes = [row.cells for row in table.rows]
    if any(box is None for row in boxes for box in row):
        return dict(evidence, table_issue="merged_cell")
    xs = [box[0] for box in boxes[0]]
    ys = [row[0][1] for row in boxes]
    if xs != sorted(xs) or ys != sorted(ys) or any(
            len(row) != len(xs) or any(abs(box[0]-xs[j]) > 1 or abs(box[1]-ys[i]) > 1
                                       for j, box in enumerate(row))
            for i, row in enumerate(boxes)):
        return dict(evidence, table_issue="irregular_grid")

    assigned = [[[] for _ in row] for row in boxes]
    for line in sorted(lines, key=lambda t: (t["box"][1], t["box"][0])):
        x, y, r, b = line["box"]
        i = bisect_right(ys, (y+b)/2) - 1
        j = bisect_right(xs, (x+r)/2) - 1
        if i < 0 or j < 0:
            return dict(evidence, table_issue="outside_cell")
        left, top, right, bottom = boxes[i][j]
        if x < left-2 or y < top-2 or r > right+2 or b > bottom+2:
            return dict(evidence, table_issue="cross_cell_line")
        assigned[i][j].append(line)

    evidence["cell_refs"] = [[[t["id"] for t in cell] for cell in row] for row in assigned]
    source = [["\n".join(t["text"] for t in cell) for cell in row] for row in assigned]
    if any(source[i][j].split() != (value or "").split()
           for i, row in enumerate(rows) for j, value in enumerate(row)):
        # A disagreement cannot be resolved using the OCR candidate itself.
        # Keep every original line, including digits lost by the table reader.
        evidence.update(cells=source, extracted_cells=rows, table_issue="cell_text_mismatch")
    elif any("fingerprint" in t for t in lines):
        evidence["table_issue"] = "typeset_cell"
    return evidence


def extract(page):
    import pymupdf as fitz
    width = page.cropbox.width
    lines=[]
    # Text is retained at line level even when consolidated into a protected region.
    for b in page.get_text("dict",flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)["blocks"]:
        for l in b.get("lines",[]):
            s="".join(span["text"] for span in l["spans"]).strip()
            if s:
                lines.append(dict(id=f"n{len(lines)}",text=s,kind="text",
                                  box=[round(v,2) for v in l["bbox"]],
                                  size=round(max(span["size"] for span in l["spans"]),2)))
                if len(l["spans"]) > 1 and l["dir"][0] > .99:
                    fingerprint = script_fingerprint(l["spans"])
                    if fingerprint != s:
                        lines[-1]["fingerprint"] = fingerprint
    original = [dict(t) for t in lines]
    # A PDF can paint a searchable layer twice at exactly the same location.
    # Never deduplicate by string alone. Keep all source lines in the sidecar.
    seen = {}
    overprints = {}
    conflict = False
    unique = []
    for line in lines:
        location = (tuple(line["box"]), line["size"])
        at_location = seen.setdefault(location, {})
        if line["text"] in at_location:
            overprints[line["id"]] = at_location[line["text"]]
            continue
        if at_location:
            conflict = True
        at_location[line["text"]] = line["id"]
        unique.append(line)
    lines = unique
    tables=[]
    drawings=page.get_drawings()
    if drawings:
        for table in page.find_tables(strategy="lines_strict").tables:
            if table.row_count<2 or table.col_count<2:
                continue
            rect=fitz.Rect(table.bbox)
            cells=[l for l in lines if fitz.Rect(l["box"]) in rect+(-2,-2,2,2)]
            if not cells:
                continue
            lines=[l for l in lines if l not in cells]
            evidence = table_evidence(table, cells)
            rows = evidence["cells"]
            tables.append(dict(id=f"t{len(tables)}",kind="table",box=list(rect),size=0,
                               text="\n".join(" | ".join(v or "" for v in row) for row in rows),
                               members=[c["id"] for c in cells], **evidence))
    lines,ratios=fractions(lines,drawings)
    lines,removed=remove_numbers(lines,width)
    ordered,cols=reading_order(lines+tables+ratios,width)
    if cols:
        # Propagate the inferred side through composite refs, without replacing
        # the original text or kind of any of the underlying PDF lines.
        sides = {ref: t["column"] for t in ordered if "column" in t
                 for ref in t.get("members", [t["id"]])}
        for t in original:
            source = overprints.get(t["id"], t["id"])
            if source in sides:
                t["column"] = sides[source]
    for t in lines:
        # Measure display alignment against the local column, not the page.
        # An ordinary sentence with a p-value should remain eligible for word alignment.
        text = t["text"]
        if len(text) >= 100 or not MATH_SIGN.search(text):
            continue
        x, _, r, _ = t["box"]
        left, right = t.get("column_bounds", (0, width))
        centered = abs((x+r)/2 - (left+right)/2) < .17 * (right-left)
        prose = re.search(r"[^\W\d_]{3,}\s+[^\W\d_]{3,}", text)
        if not prose and (centered or re.search(r"[∑∫]", text)):
            t["kind"] = "math"
    for t in lines:
        # A raised footnote attached to a word is insufficient evidence of math.
        if t["kind"] == "text" and not re.search(r"(?<!\w)[a-zA-Zα-ωΑ-Ω][_^]", t.get("fingerprint","")):
            t.pop("fingerprint", None)
    signals=sorted({t["kind"] for t in ordered if t["kind"]!="text"})
    if cols:
        signals.append("columns")
    if any("fingerprint" in t or re.search(r"\b[a-zA-Z][_^][a-zA-Z0-9]\b|[a-zA-Zα-ω][₀-₉ᵢⱼ²³¹⁰⁴-⁹]",t["text"])
           for t in lines if t["kind"] == "text"):
        signals.append("inline")
    if page.rotation or any(abs(l["dir"][1])>.01 for b in page.get_text("dict",flags=0)["blocks"]
                            for l in b.get("lines",[])):
        signals.append("orientation_review")
    text="".join(t["text"] for t in lines+tables+ratios)
    coverage=image_coverage(page)
    usable = bool(text.strip()) and "\ufffd" not in text and any(c.isalnum() for c in text)
    return dict(page=page.number+1,native=group(ordered),signals=signals,usable=usable,
                image_fraction=round(coverage,3),raw=original+tables+ratios,
                removed=[t["id"] for t in removed],overprints=overprints,overlap_conflict=conflict)

def plan(p,route,degraded=False,text_chars_min=200):
    """Resolve the legacy route before requesting a transcript."""
    if route not in ("text_direct","render_suspect_pages","ocr_full"):
        raise ValueError("missing or invalid per-page route")
    if degraded:
        return "ocr_full","triage_degraded"
    if not p["usable"]:
        return "ocr_full","no_usable_layer"
    if p["image_fraction"]>.55 and (route=="ocr_full" or len("".join(t["text"] for t in p["native"]))<80):
        return "ocr_full","image_dominant"
    # A layout signal only describes the text layer. The remainder of a
    # partial scan still requires the full-page OCR requested upstream.
    if route == "ocr_full" and p["image_fraction"] > .10:
        return "ocr_full", "partial_layer"
    if p["signals"] or route=="render_suspect_pages":
        return "render_suspect_pages","layout_signal" if p["signals"] else "triage_suspect"
    if route=="ocr_full":
        if sum(not ch.isspace() for t in p["native"] for ch in t["text"])>=text_chars_min:
            return "ocr_full","respect_full_route"
        return "text_direct","usable_short_layer"
    return "text_direct","triage_direct"
