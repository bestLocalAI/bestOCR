"""Score the frozen scripted transcript and optionally a fresh local Tesseract pass."""
import argparse
from collections import Counter
from contextlib import redirect_stdout
import sys
import os
import json
from pathlib import Path
import subprocess
import pymupdf as fitz
from fusion import tokens
from plain_ocr import native_rendering
from structures import math_plain, table_rows
from run import run, native_items
from document import encode, make_document, markdown
from layout import extract
from local_ocr import recognize, LocalError

ROOT=Path(__file__).resolve().parent
PDF=ROOT/"fixtures/paper.pdf"

def dist(a,b):
    row=list(range(len(b)+1))
    for i,x in enumerate(a):
        out=[i+1]
        for j,y in enumerate(b):
            out.append(min(row[j]+(x!=y),out[-1]+1,row[j+1]+1))
        row=out
    return row[-1]

def ordered_exact(a, b):
    """Count whole gold blocks verbatim and in order. Each match is used once."""
    row = [0] * (len(b)+1)
    for left in a:
        new = [0]
        for j, right in enumerate(b):
            new.append(row[j]+1 if left == right else max(new[-1],row[j+1]))
        row = new
    return row[-1]


def structure_key(text):
    if text.startswith(("$$", r"\[")):
        return ("math", math_plain(text[2:-2]))
    return ("table", tuple(tuple(c.strip() for c in r) for r in table_rows(text)))


def measure(gold,texts):
    edit=sum(dist(tokens(g),tokens(t)) for g,t in zip(gold,texts,strict=True))
    length=sum(len(tokens(g)) for g in gold)
    pairs = [(g.split("\n\n"), t.split("\n\n")) for g,t in zip(gold,texts)]
    return dict(pages=len(gold),exact=sum(g==t for g,t in zip(gold,texts)),
                token_edits=edit,gold_tokens=length,ter=round(edit/length,5) if length else None,
                ordered_exact_blocks=sum(ordered_exact(g,t) for g,t in pairs),
                gold_blocks=sum(len(g) for g,t in pairs),
                output_blocks=sum(len(t) for g,t in pairs))

def score(gold,rows,receipts):
    ids = [page["page"] for page in rows]
    if not ids or ids != sorted(set(ids)) or ids[0] < 1 or ids[-1] > len(gold):
        raise ValueError("Invalid evaluation page IDs")
    if any("no_transcript" in page["issues"] for page in rows):
        raise ValueError("Incomplete transcription")
    gold = [gold[page_id-1] for page_id in ids]
    indices = [i for i, page in enumerate(rows) if page["needs_ocr"]]
    requested = [receipts.get(str(ids[i])) for i in indices]
    if any(not r or not r["text"].strip() or r["degenerate"] for r in requested):
        raise ValueError("Missing or unusable OCR for evaluation")
    raw = [r["text"] for r in requested]
    fused=[p["text"] for p in rows]
    items=[item for p in rows for item in p["items"]]
    structured=Counter((i,t) for i,page in enumerate(gold) for t in page if t.startswith(("$$",r"\[","|","<table")))
    sources = ("ocr_structure", "native_verified_structure")
    actual=Counter((i,item["text"]) for i,page in enumerate(rows) for item in page["items"]
                   if item["source"] in sources)
    expected_content = Counter((i,structure_key(t)) for i,t in structured.elements())
    content = Counter((i,structure_key(t)) for i,t in actual.elements())
    g=["\n\n".join(page) for page in gold]
    subset=[g[i] for i in indices]
    return dict(raw_requested=measure(subset,raw),
                fused_requested=measure(subset,[fused[i] for i in indices]),
                fused_document=measure(g,fused),review_pages=[p["page"] for p in rows if p["review"]],
                unmatched_ocr=sum(len(p["excluded"]) for p in rows),
                native_fallbacks=sum(x["source"]=="native_fallback" for x in items),
                conflicts=sum(len(x.get("conflicts",[])) for x in items),
                structure_sources={s:sum(item["source"]==s for item in items) for s in sources},
                confirmed_content=(content & expected_content).total(),
                accepted_wrong_content=(content - expected_content).total(),
                exact_protected=(structured & actual).total(),total_protected=structured.total())

def collect(pages, backend, dpi, port, model=None, pdf=PDF):
    receipts = {}
    with fitz.open(pdf) as doc:
        for page in pages:
            if page["needs_ocr"]:
                index = page["page"]
                receipt = recognize(doc[index-1], backend, dpi, port, model)
                receipts[str(index)] = receipt
    return receipts

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--tesseract",action="store_true")
    parser.add_argument("--poppler",action="store_true")
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--omlx", nargs="+", choices=["glm","ovis"], default=[])
    parser.add_argument("--glm-model")
    parser.add_argument("--ovis-model")
    parser.add_argument("--dpi", type=int, default=200)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--suite", choices=["paper", "challenge"], default="paper")
    parser.add_argument("--replay-tesseract", action="store_true",
                        help="Use the bundled Tesseract receipts without invoking the engine")
    parser.add_argument("--pages", type=int, nargs="+", help="Original 1-based fixture pages")
    args=parser.parse_args()
    if args.tesseract and args.replay_tesseract:
        parser.error("choose either live or replayed Tesseract")
    folder = ROOT/"fixtures" if args.suite=="paper" else ROOT/"fixtures"/args.suite
    pdf = folder/"paper.pdf"
    def save(name,obj):
        (args.out/name).write_text(json.dumps(obj,indent=2,ensure_ascii=False)+"\n")
    data=json.loads((folder/"input.json").read_text())
    if args.pages is not None:
        keys = {str(page) for page in args.pages}
        if len(keys) != len(args.pages) or not keys <= set(data["per_page_routes"]):
            parser.error("--pages must contain distinct page numbers in the fixture")
        for field in ("per_page_routes", "ocr"):
            data[field] = {k: v for k, v in data[field].items() if k in keys}
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    plan=run(pdf,dict(data,ocr={}),True)
    save("plan.json",plan)
    cases={"scripted":data["ocr"]}
    if args.replay_tesseract:
        ref = ROOT/"results" if args.suite=="paper" else ROOT/"results"/args.suite
        stored = json.loads((ref/"tesseract.json").read_text())
        cases["tesseract"] = {str(p["page"]): stored[str(p["page"])]
                              for p in plan["pages"] if p["needs_ocr"]}
        save("tesseract.json",cases["tesseract"])
    errors = {}
    engines = (["tesseract"] if args.tesseract else []) + args.omlx
    for name in dict.fromkeys(engines):
        try:
            receipts=collect(plan["pages"], name, args.dpi, args.port,
                             getattr(args, name+"_model", None),pdf=pdf)
            save(name+".json",receipts)
            if any(not r["text"].strip() for r in receipts.values()):
                raise LocalError("Empty transcription, excluded from scoring")
            if any(r["degenerate"] for r in receipts.values()):
                raise LocalError("Truncated or repetitive output, excluded from scoring")
            if receipts and len({(r["model"],r["runtime"],r["quant"]) for r in receipts.values()})!=1:
                raise LocalError("Model or runtime changed within one run")
            cases[name]=receipts
        except LocalError as error:
            errors[name]=str(error)
        except (OSError, subprocess.SubprocessError, UnicodeError):
            errors[name] = "Local OCR unavailable or failed"

    # Gold never enters plan, extraction, recognition or fusion.
    audits={name:run(pdf,dict(data,ocr=ocr)) for name,ocr in cases.items()}
    results={name:audit["pages"] for name,audit in audits.items()}
    gold=json.loads((folder/"gold.json").read_text())
    metrics={name:score(gold,rows,cases[name]) for name,rows in results.items()}
    selected = [p["page"] for p in plan["pages"] if p["route"]=="render_suspect_pages"]
    subset=["\n\n".join(gold[page-1]) for page in selected]
    with fitz.open(pdf) as doc:
        blocks = [native_items(extract(doc[page-1])) for page in selected]
        native=["\n\n".join(t["text"] for t in page) for page in blocks]
        # Fair formatting ablation: deterministic rendering without OCR corroboration.
        formatted=["\n\n".join((native_rendering(t) or (None,t["text"]))[1]
                              for t in page) for page in blocks]
    compare={"pages":selected,"geometry_native":measure(subset,native),
             "geometry_formatted":measure(subset,formatted)}
    if args.poppler:
        env = os.environ.copy()
        env.pop("OMLX_API_KEY", None)
        try:
            raw = [subprocess.check_output(
                ["pdftotext", "-layout", "-f", str(page), "-l", str(page), str(pdf), "-"],
                env=env, text=True, stderr=subprocess.DEVNULL, timeout=30
            ).strip() for page in selected]
            compare["pdftotext_layout"] = measure(subset, raw)
        except (OSError, subprocess.SubprocessError, UnicodeError):
            errors["poppler"] = "Local pdftotext unavailable or failed"
    if errors:
        save("unavailable.json", errors)
    for name,rows in results.items():
        compare[name+"_raw"]=measure(subset,[cases[name][str(page)]["text"] for page in selected])
        compare[name+"_fused"]=measure(subset,[row["text"] for row in rows if row["page"] in selected])
        document = make_document(audits[name])
        save(name+"-fusion.json", audits[name])
        (args.out/(name+"-document.json")).write_bytes(encode(document).encode("utf-8"))
        (args.out/(name+".md")).write_bytes(markdown(document).encode("utf-8"))
    metrics["suspect_only"]=compare
    save("metrics.json",metrics)
    print(json.dumps(metrics,indent=2),file=sys.__stdout__)
    if errors:
        raise SystemExit(2)

if __name__=="__main__":
    with redirect_stdout(sys.stderr):
        main()
