"""PDF adapter. Coordinates in points, top-left origin. No OCR or network."""
from collections import defaultdict
import re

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

def reading_order(lines,width):
    """Only page-spanning elements and large headings close a horizontal band."""
    result, band = [], []
    columns = False
    def flush():
        nonlocal columns
        left = [t for t in band if t["box"][0] < width/2]
        right = [t for t in band if t["box"][0] >= width/2]
        pairs = sum(any(abs(a["box"][1]-b["box"][1])<6 for b in right) for a in left)
        if pairs>=2 and min(t["box"][0] for t in right)-max(t["box"][2] for t in left)>8:
            columns = True
            for side,rows in enumerate([left,right]):
                for t in rows:
                    t["column"]=side
                    result.append(t)
        else:
            result.extend(band)
        band.clear()
    for line in sorted(lines,key=lambda t:(t["box"][1],t["box"][0])):
        x,_,r,_ = line["box"]
        if x < width/2 < r or (line["kind"] == "text" and line["size"] >= 17):
            flush()
            result.append(line)
        else:
            band.append(line)
    flush()
    return result,columns

def group(lines):
    blocks=[]
    for t in lines:
        if blocks:
            last=blocks[-1][-1]
            if (last["kind"]==t["kind"]=="text" and last.get("column")==t.get("column")
                and abs(t["size"]-last["size"])<1.5
                and 0.45*t["size"] < t["box"][1]-last["box"][1] < 1.8*t["size"]
                and abs(t["box"][0]-last["box"][0])<36):
                blocks[-1].append(t)
                continue
        blocks.append([t])
    return [{"kind":g[0]["kind"],"text":"\n".join(t["text"] for t in g),
             "refs":[t["id"] for t in g],**({"fingerprint":g[0]["fingerprint"]} if "fingerprint" in g[0] else {})} for g in blocks]

def fractions(lines,drawings,width):
    """Single fraction rule with one numerator, denominator and left-hand side."""
    objects=[]
    for drawing in drawings:
        if len(drawing["items"])!=1 or drawing["items"][0][0]!="l":
            continue
        _,p,q=drawing["items"][0]
        x,r=sorted((p.x,q.x))
        y=p.y
        if abs(q.y-y)>0.5 or not 16<r-x<180 or abs((x+r)/2-width/2)>.18*width:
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
                            fingerprint=lhs[0]["text"]+r"\frac{"+a["text"]+"}{"+b["text"]+"}",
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
            rows=table.extract()
            tables.append(dict(id=f"t{len(tables)}",kind="table",box=list(rect),size=0,
                               text="\n".join(" | ".join(v or "" for v in row) for row in rows),
                               members=[c["id"] for c in cells]))
    lines,ratios=fractions(lines,drawings,width)
    lines,removed=remove_numbers(lines,width)
    ordered,cols=reading_order(lines+tables+ratios,width)
    for t in lines:
        # Measure display alignment against the local column, not the page.
        # An ordinary sentence with a p-value should remain eligible for word alignment.
        text = t["text"]
        if len(text) >= 100 or not re.search(r"[=∑∫≤≥≈]", text):
            continue
        x, _, r, _ = t["box"]
        local_width = width / 2 if "column" in t else width
        center = (t.get("column", 0) + .5) * local_width
        centered = abs((x+r)/2 - center) < .17 * local_width
        prose = re.search(r"[^\W\d_]{3,}\s+[^\W\d_]{3,}", text)
        if not prose and (centered or re.search(r"[∑∫]", text)):
            t["kind"] = "math"
    signals=sorted({t["kind"] for t in ordered if t["kind"]!="text"})
    if cols:
        signals.append("columns")
    if any(re.search(r"\b[a-zA-Z]_[a-zA-Z0-9]\b",t["text"]) for t in lines):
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
