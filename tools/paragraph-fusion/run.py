"""Command-line adapter. Use --plan before asking a local OCR engine for pages."""
import argparse
import json
import re
from pathlib import Path
from contextlib import redirect_stdout
import sys
from document import make_document, encode, markdown, inline_ranges
from wire import load
from layout import extract, plan
from fusion import cleanup, fuse

FIELDS={"text","degenerate","engine","platform","model","runtime","quant","dpi"}

def validate(ocr):
    if not isinstance(ocr,dict) or set(ocr)!=FIELDS:
        raise ValueError("invalid OCR fields")
    if (not isinstance(ocr["text"],str) or type(ocr["degenerate"]) is not bool
        or type(ocr["dpi"]) is not int or ocr["dpi"]<1
        or not all(isinstance(ocr[k],str) and ocr[k].strip()
                   and "://" not in ocr[k] and not re.search(r"[\x00-\x1f]|(?i:bearer\s)", ocr[k])
                   for k in FIELDS-{"text","degenerate","dpi"})):
        raise ValueError("invalid OCR values")
    if ocr["platform"] not in {"synthetic","omlx","tesseract","marker"}:
        raise ValueError("unsupported platform")
    engine = ocr["engine"].strip().casefold()
    if engine.startswith("cloud.") or (engine.startswith("vlm.") and ocr["platform"]!="omlx"):
        raise ValueError("incompatible engine")

def native_items(page,reason=None):
    items=[]
    for block in page["native"]:
        text=cleanup(block["text"])[0] if block["kind"]=="text" else block["text"]
        item=dict(block,text=text,source="native_fallback" if reason else "native",ocr=[])
        if reason:
            item["reason"]=reason
        items.append(item)
    return items

def process(page,route,receipt=None,degraded=False,planning=False,text_chars_min=200):
    chosen,why=plan(page,route,degraded,text_chars_min)
    result=dict(page=page["page"],upstream=route,route=chosen,why=why,
                signals=page["signals"],image_fraction=page["image_fraction"],
                removed=page["removed"],needs_ocr=chosen!="text_direct")
    if planning:
        return result
    result.update(raw=page["raw"],ocr_blocks=[],excluded=[],issues=[],condition=None)
    if page.get("overprints"):
        result["overprints"] = page["overprints"]
        result["issues"].append("overprint_collapsed")
    if page.get("overlap_conflict"):
        result["issues"].append("overlap_conflict")
    if degraded:
        result["issues"].append("triage_degraded")
    if chosen=="text_direct":
        items=native_items(page)
    else:
        if receipt is not None:
            validate(receipt)
            result["condition"]={k:receipt[k] for k in sorted(FIELDS-{"text","degenerate"})}
        failure=("missing_ocr" if receipt is None or not receipt["text"].strip() else
                 "degenerate_ocr" if receipt["degenerate"] else None)
        if "orientation_review" in page["signals"] and chosen!="ocr_full":
            failure="orientation_review"
        if failure:
            # A footer, an unusable layer or a fragment cannot stand in for a scan.
            # Keep the raw spans in the audit record even if delivery must fail.
            incomplete = not page["usable"] or (chosen == "ocr_full" and
                          (why in {"image_dominant", "partial_layer"} or
                           (degraded and page["image_fraction"] > .10)))
            items = [] if incomplete else native_items(page, failure)
            result["issues"].append(failure)
            if not items:
                result["issues"].append("no_transcript")
        elif chosen=="ocr_full":
            items=[dict(kind="page",text=receipt["text"],source="ocr_page",refs=[],ocr=["o0"])]
            result["ocr_blocks"]=[dict(id="o0",kind="page",text=receipt["text"])]
        else:
            items,result["ocr_blocks"],result["excluded"]=fuse(
                page["native"],receipt["text"],
                plain_tesseract=receipt["platform"] == receipt["engine"] == "tesseract")
    # Offsets locate the exact rendered item within page.text, independently
    # of whitespace cleanup, merged blocks and inserted OCR math delimiters.
    start = 0
    headings = {ref for t in page["native"] if t.get("heading") for ref in t["refs"]}
    for item in items:
        if item["kind"] == "text" and item["refs"] and headings.issuperset(item["refs"]):
            item["heading"] = True
        if item.get("inline"):
            item["inline_output"] = inline_ranges(item)
        item["output_range"] = [start, start + len(item["text"])]
        start = item["output_range"][1] + 2
        if item["source"] == "native_words_ocr_layout" and "inline" in page["signals"]:
            unverified = re.sub(r"\$[^$\n]+\$|\\\(.+?\\\)", "", item["text"])
            if re.search(r"\b[a-zA-Z]_[a-zA-Z0-9]\b", unverified):
                item["reason"] = "inline_unverified"
    result["items"]=items
    result["review"]=bool(result["issues"] or result["excluded"] or
                          any(x.get("reason") or x.get("conflicts") or x.get("order_repaired")
                              for x in items))
    result["text"]="\n\n".join(t["text"] for t in items)
    return result

def run(pdf,data,planning=False):
    import pymupdf as fitz
    if (not isinstance(data,dict) or type(data.get("version")) is not int or data["version"]!=1
        or set(data)-{"version","per_page_routes","ocr","degraded","text_chars_min"}
        or type(data.get("degraded",False)) is not bool):
        raise ValueError("unsupported envelope")
    text_min=data.get("text_chars_min",200)
    if type(text_min) is not int or text_min<=0:
        raise ValueError("invalid threshold")
    receipts=data.get("ocr",{})
    with fitz.open(pdf) as doc:
        count = len(doc)
        ids={str(i+1) for i in range(count)}
        routes=data.get("per_page_routes")
        if (not ids or not isinstance(routes,dict) or not isinstance(receipts,dict)
            or not routes or not set(routes)<=ids or not set(receipts)<=set(routes)):
            raise ValueError("invalid or empty page selection")
        for value in receipts.values():
            validate(value)
        pages=[process(extract(doc[i-1]),routes[str(i)],receipts.get(str(i)),
                       data.get("degraded",False),planning,text_min) for i in sorted(map(int,routes))]
    result = {"version": 1, "pages": pages}
    if not planning:
        result["pdf_page_count"] = count
    return result

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("pdf",type=Path)
    parser.add_argument("request",type=Path)
    parser.add_argument("--plan",action="store_true")
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    with redirect_stdout(sys.stderr):
        result=run(args.pdf,load(args.request),args.plan)
    incomplete = not args.plan and any("no_transcript" in p["issues"] for p in result["pages"])
    raw=json.dumps(result,ensure_ascii=False,indent=2)+"\n"
    if not args.out:
        sys.stdout.write(raw)
    else:
        args.out.mkdir(mode=0o700,parents=True,exist_ok=False)
        (args.out/("plan.json" if args.plan else "fusion.json")).write_text(raw)
        if not args.plan and not incomplete:
            document = make_document(result)
            (args.out/"document.json").write_bytes(encode(document).encode("utf-8"))
            (args.out/"transcript.md").write_bytes(markdown(document).encode("utf-8"))
    if incomplete:
        return 2
    return 0

if __name__=="__main__":
    raise SystemExit(main())
