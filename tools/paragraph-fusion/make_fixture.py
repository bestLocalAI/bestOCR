"""Deterministic synthetic paper. Its gold is authored separately from extraction."""
from pathlib import Path
import json
import pymupdf as fitz
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.utils import ImageReader
from io import BytesIO

ROOT = Path(__file__).resolve().parent / "fixtures"
ROOT.mkdir(exist_ok=True)
gold = [
    ["Persistence after feedback", "An experimental study of effort beliefs.",
     "Early success can change how students interpret later feedback.",
     "The estimated slope was positive in both groups.",
     "A follow-up analysis used 120 observations.",
     "$$\ny = 2x + 1\n$$",
     "| Group | N |\n| --- | --- |\n| A | 70 |\n| B | 50 |",
     "The two groups completed the same task."],
    ["Appendix", "All measures were repeated."],
    ["Scanned appendix", "The original scan contains no text layer."],
    ["Results", "The mean score rose from 12 to 15 after practice.",
     "<table>\n<tr><th>Time</th><th>Mean</th></tr>\n<tr><td>Pre</td><td>12</td></tr>\n<tr><td>Post</td><td>15</td></tr>\n</table>",
     "No participant withdrew before the last session."],
    ["Repeated measures", "The same prompt was shown twice.", "The same prompt was shown twice.",
     "A separate sample completed the task."],
    ["Measurement notes", "We retain the original response categories and report the observed counts.",
     "All groups completed the same questionnaire before feedback.",
     "The scoring protocol was fixed in advance and used throughout the entire project.",
     "Each participant had a separate study code."],
    ["Estimation", "We use $x_i$ for the observed score.",
     "\\[\nz = x + 3\n\\]", "The sensitivity analysis retained the original labels."],
    ["A ratio of totals", "We divided the two quantities.",
     "$$\nR = \\frac{a + b}{c + d}\n$$", "Both terms were measured at baseline."],
]
ocr = {
    8: "A ratio of totals\n\nWe divided the two quantities.\n\n$$\nR = \\frac{a + b}{c + d}\n$$\n\nBoth terms were measured at baseline.",
    1: """An experimental study of effort bel1efs.

Early success can change how students interpret later feedback.

The estirnated slope was positive

in both groups.

A follow-up analysis used 12O observations.

$$
y = 2x + 1
$$

| Group | N |
| --- | --- |
| A | 70 |
| B | 50 |

The two groups completed the same task.""",
    3: "Scanned appendix\n\nThe original scan contains no text layer.",
    4: """Results

The mean score rose from 12 to 15 after practice.

<table>
<tr><th>Time</th><th>Mean</th></tr>
<tr><td>Pre</td><td>12</td></tr>
<tr><td>Post</td><td>15</td></tr>
</table>

A new cohort of patients entered a different trial.""",
    5: "Repeated measures\n\nThe same prompt was shown twice.\n\nA separate sample completed the task.",
    7: "Estimation\n\nWe use $x_i$ for the observed sc0re.\n\n\\[\nz = x + 3\n\\]\n\nThe sensitivity analysis retained the original labels."
}
# Deliberately stale #80 routes for pages 1/2. #5 models an upstream suspect.
routes = ["text_direct", "ocr_full", "ocr_full", "render_suspect_pages",
          "render_suspect_pages", "text_direct", "render_suspect_pages", "text_direct"]
bundle = {"version": 1, "per_page_routes": {str(i+1): r for i,r in enumerate(routes)},
          "ocr": {str(n): {"text": t, "degenerate": False, "engine": "fixture.synthetic",
                            "platform":"synthetic", "model":"scripted", "runtime":"fixture-1",
                            "quant":"none", "dpi":150} for n,t in ocr.items()}}
for file, payload in [("gold", gold), ("input", bundle)]:
    (ROOT / (file+".json")).write_text(json.dumps(payload, indent=2, ensure_ascii=False)+"\n")

c = Canvas(str(ROOT/"paper.pdf"), pagesize=(612,792), invariant=1, pageCompression=1)
c.setTitle("Synthetic academic transcription cases")
c.setAuthor("Synthetic fixture 83")
def put(x,y,s,sz=11,face="Times-Roman"):
    c.setFont(face, sz)
    c.drawString(x,792-y,s)
def title(s):
    put(54,65,s,20,"Times-Bold")
def grid(y,rows):
    for i in range(len(rows)+1):
        c.line(180,792-y-i*24,432,792-y-i*24)
    for x in [180,320,432]:
        c.line(x,792-y,x,792-y-len(rows)*24)
    for i,row in enumerate(rows):
        for x,s in zip([196,338],row):
            put(x,y+16+i*24,s,12,"Times-Bold" if i==0 else "Times-Roman")
title(gold[0][0])
# Content-stream order is intentionally row-major and right-first.
for x,y,n,s in [(324,112,5,"later feedback."),(54,112,1,"An experi-"),
                (324,127,6,"The estimated slope was positive"),
                (54,127,2,"mental study of effort beliefs."),
                (324,142,7,"in both groups."),
                (54,157,3,"Early success can change how"),
                (324,172,8,"A follow-up analysis used 120 observations."),
                (54,172,4,"students interpret")]:
    put(x-20,y,str(n),9)
    put(x,y,s)
put(268,225,"y = 2x + 1",15,"Times-Italic")
grid(250,[("Group","N"),("A","70"),("B","50")])
put(54,365,gold[0][-1])
c.showPage()
title(gold[1][0])
put(54,106,gold[1][1])
c.showPage()
scan = fitz.open()
p = scan.new_page(width=612,height=792)
for y,sz,t in zip([65,106],[19,13],gold[2]):
    p.insert_text((54,y),t,fontsize=sz)
png = p.get_pixmap(matrix=fitz.Matrix(2,2)).tobytes()
c.drawImage(ImageReader(BytesIO(png)),0,0,612,792)
c.showPage()
title(gold[3][0])
put(54,110,gold[3][1])
grid(145,[("Time","Mean"),("Pre","12"),("Post","15")])
put(54,255,gold[3][-1])
c.showPage()
for idx in [4,5]:
    title(gold[idx][0])
    for i,s in enumerate(gold[idx][1:]):
        put(54,110+35*i,s)
    c.showPage()
title("Estimation")
put(54,110,"We use x_i for the observed score.")
put(265,165,"z = x + 3",16,"Times-Italic")
put(54,218,gold[6][-1])
c.showPage()
title(gold[7][0])
put(54,110,gold[7][1])
put(247,170,"R =",15,"Times-Italic")
put(290,158,"a + b",14,"Times-Italic")
put(290,185,"c + d",14,"Times-Italic")
c.line(281,792-166,330,792-166)
put(54,234,gold[7][-1])
c.showPage()
c.save()
