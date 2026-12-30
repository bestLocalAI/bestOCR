"""Score the frozen scripted transcript and optionally a fresh local Tesseract pass."""
import argparse
from collections import Counter
from contextlib import redirect_stdout
import sys
import json
from pathlib import Path
import subprocess
import pymupdf as fitz
from fusion import tokens
from run import run, native_items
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

def measure(gold,texts):
    edit=sum(dist(tokens(g),tokens(t)) for g,t in zip(gold,texts,strict=True))
    length=sum(len(tokens(g)) for g in gold)
    return dict(pages=len(gold),exact=sum(g==t for g,t in zip(gold,texts)),
                token_edits=edit,gold_tokens=length,ter=round(edit/length,5))

def score(gold,rows,receipts):
    indices=[i for i,p in enumerate(rows) if p["needs_ocr"]]
    raw=[receipts[str(i+1)]["text"] for i in indices]
    fused=[p["text"] for p in rows]
    items=[item for p in rows for item in p["items"]]
    structured=Counter((i,t) for i,page in enumerate(gold) for t in page if t.startswith(("$$",r"\[","|","<table")))
    actual=Counter((i,item["text"]) for i,page in enumerate(rows) for item in page["items"] if item["source"]=="ocr_structure")
    g=["\n\n".join(page) for page in gold]
    subset=[g[i] for i in indices]
    return dict(raw_requested=measure(subset,raw),
                fused_requested=measure(subset,[fused[i] for i in indices]),
                fused_document=measure(g,fused),review_pages=[p["page"] for p in rows if p["review"]],
                unmatched_ocr=sum(len(p["excluded"]) for p in rows),
                native_fallbacks=sum(x["source"]=="native_fallback" for x in items),
                conflicts=sum(len(x.get("conflicts",[])) for x in items),
                exact_protected=(structured & actual).total(),total_protected=structured.total())

def collect(pages, backend, dpi, port, model=None):
    receipts = {}
    with fitz.open(PDF) as doc:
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
    args=parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=False)
    def save(name,obj):
        (args.out/name).write_text(json.dumps(obj,indent=2,ensure_ascii=False)+"\n")
    data=json.loads((ROOT/"fixtures/input.json").read_text())
    plan=run(PDF,data,True)
    save("plan.json",plan)
    cases={"scripted":data["ocr"]}
    if args.tesseract:
        cases["tesseract"]=collect(plan["pages"], "tesseract", args.dpi, args.port)
        save("tesseract.json",cases["tesseract"])
    errors={}
    for name in dict.fromkeys(args.omlx):
        try:
            receipts=collect(plan["pages"], name, args.dpi, args.port,
                             getattr(args, name+"_model"))
            save(name+".json",receipts)
            if any(r["degenerate"] for r in receipts.values()):
                raise LocalError("Truncated or repetitive output, excluded from scoring")
            if len({(r["model"],r["runtime"],r["quant"]) for r in receipts.values()})!=1:
                raise LocalError("Model or runtime changed within one run")
            cases[name]=receipts
        except LocalError as error:
            errors[name]=str(error)
    if errors:
        save("unavailable.json",errors)
    # Gold never enters plan, extraction, recognition or fusion.
    results={name:run(PDF,dict(data,ocr=ocr))["pages"] for name,ocr in cases.items()}
    gold=json.loads((ROOT/"fixtures/gold.json").read_text())
    metrics={name:score(gold,rows,cases[name]) for name,rows in results.items()}
    indices=[i for i,p in enumerate(plan["pages"]) if p["route"]=="render_suspect_pages"]
    subset=["\n\n".join(gold[i]) for i in indices]
    with fitz.open(PDF) as doc:
        native=["\n\n".join(t["text"] for t in native_items(extract(doc[i]))) for i in indices]
    compare={"pages":[i+1 for i in indices],"geometry_native":measure(subset,native)}
    if args.poppler:
        raw=[subprocess.check_output(["pdftotext","-layout","-f",str(i+1),"-l",str(i+1),
                                      str(PDF),"-"],text=True).strip() for i in indices]
        compare["pdftotext_layout"]=measure(subset,raw)
    for name,rows in results.items():
        compare[name+"_raw"]=measure(subset,[cases[name][str(i+1)]["text"] for i in indices])
        compare[name+"_fused"]=measure(subset,[rows[i]["text"] for i in indices])
        save(name+"-fusion.json",dict(version=1,pages=rows))
        (args.out/(name+".md")).write_text("\n\n".join(
            f"<!-- page {p['page']} -->\n\n"+p["text"] for p in rows)+"\n")
    metrics["suspect_only"]=compare
    save("metrics.json",metrics)
    print(json.dumps(metrics,indent=2),file=sys.__stdout__)
    if errors:
        raise SystemExit(2)

if __name__=="__main__":
    with redirect_stdout(sys.stderr):
        main()
