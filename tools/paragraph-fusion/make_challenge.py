"""Second synthetic corpus. No downloaded fonts, documents or OCR backend."""
from pathlib import Path
import json
from reportlab.pdfgen.canvas import Canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont, CIDFont

ROOT = Path(__file__).resolve().parent / "fixtures" / "challenge"
SUSPECT = "render_suspect_pages"


def build(root=ROOT):
    root.mkdir(parents=True, exist_ok=True)
    # ReportLab 4.4.10 associates the Taiwan font with the mainland CMap.
    # Bind the Adobe-CNS1 map explicitly without changing global defaults.
    tc = UnicodeCIDFont("MSung-Light")
    CIDFont.__init__(tc, "MSung-Light", "UniCNS-UCS2-H")
    tc.fontName = tc.name = "MSung-Light"
    pdfmetrics.registerFont(tc)
    c = Canvas(str(root/"paper.pdf"), pagesize=(612,792), invariant=1, pageCompression=1)
    c.setTitle("Synthetic transcription | Protocol checks")
    c.setAuthor("bestOCR #83 synthetic fixture")
    gold = []
    bundle = dict(version=1, per_page_routes={}, ocr={})

    def line(x,y,text,size=12,font="Times-Roman"):
        c.setFont(font,size)
        c.drawString(x,792-y,text)

    def title(text):
        line(54,70,text,20,"Times-Bold")

    def grid(x, y, rows):
        for i in range(len(rows)+1):
            c.line(x,792-y-i*22,x+202,792-y-i*22)
        for dx in [0,115,202]:
            c.line(x+dx,792-y,x+dx,792-y-len(rows)*22)
        for i,(name,count) in enumerate(rows):
            line(x+12,y+15+i*22,name)
            line(x+127,y+15+i*22,count)

    def finish(paragraphs, transcript, route=SUSPECT):
        gold.append(paragraphs)
        page = str(len(gold))
        bundle["per_page_routes"][page] = route
        if transcript is not None:
            bundle["ocr"][page] = dict(engine="fixture.synthetic", platform="synthetic",
                model="scripted", runtime="fixture-2", quant="none", dpi=200,
                degenerate=False, text=transcript)
        c.showPage()

    # Right-first content stream. Uneven baselines, an in-column grid, a local
    # equation, and a spanning sentence between separate two-column bands.
    title("Contrasts across two independent cohorts")
    for x,y,s in [
        (324,119,"The second cohort used parallel items."),
        (54,111,"The first cohort selected a response."),
        (324,135,"The model included a constant."),
        (54,127,"Counts are shown below."),
        (324,236,"We held the other terms fixed."),
        (54,244,"The total was checked twice."),
        (54,296,"Both cohorts used the same instructions and completed the study in the same week."),
        (324,351,"The validation sample was independent."),
        (54,343,"A second coder reviewed the records."),
        (324,367,"No cutoff was changed."),
        (54,359,"The labels were retained.")]:
        line(x,y,s)
    grid(54,150,[("Option","Count"),("Early","21"),("Late","18")])
    line(380,186,"z = 3x + 2",15,"Times-Italic")
    first = ["Contrasts across two independent cohorts",
             "The first cohort selected a response. Counts are shown below.",
             "| Option | Count |\n| --- | --- |\n| Early | 21 |\n| Late | 18 |",
             "The total was checked twice.",
             "The second cohort used parallel items. The model included a constant.",
             "$$z = 3x + 2$$", "We held the other terms fixed.",
             "Both cohorts used the same instructions and completed the study in the same week.",
             "A second coder reviewed the records. The labels were retained.",
             "The validation sample was independent. No cutoff was changed."]
    finish(first, "\n\n".join(first).replace("cohort selected","cohort se1ected"),"text_direct")

    title("Protocol deviations")
    line(54,115,"The assessment was completed on the same day.")
    line(54,131,"The sample size was fixed before data collection.")
    line(54,168,"We use x_i for a score after the assessment ended.")
    finish(["Protocol deviations",
            "The assessment was completed on the same day.",
            "The sample size was fixed before data collection.",
            "We use $x_i$ for a score after the assessment ended."],
           "Protocol deviations\n\nThe assess ment was completed on the same day.\n\n"
           "The samplesize was fixed before data collection.\n\n"
           "We use $x_i$ for a score after the assess ment ended.")

    # The gold is the intended transcription even where the safe fallback
    # cannot reproduce the markup. Never score a conservative rejection as a match.
    title("Sensitivity to missing observations")
    line(54,116,"The replication did not detect a change in the primary outcome.")
    line(54,150,"The adjusted contrast is given below.")
    line(268,195,"q = 12 - 3",15,"Times-Italic")
    grid(203,232,[("Stage","Count"),("Initial","36"),("Repeat","32")])
    line(54,342,"The same scale was used for every participant.")
    finish(["Sensitivity to missing observations",
            "The replication did not detect a change in the primary outcome.",
            "The adjusted contrast is given below.", "$$q = 12 - 3$$",
            "| Stage | Count |\n| --- | --- |\n| Initial | 36 |\n| Repeat | 32 |",
            "The same scale was used for every participant."],
           "Sensitivity to missing observations\n\n"
           "The replication did detect a change in the primary outcome.\n\n"
           "The adjusted contrast is given below.\n\n$$q = 12 + 3$$\n\n"
           "| Stage | Count |\n| --- | --- |\n| Initial | 36 |\n| Repeat | 23 |\n\n"
           "The same scale was used for every participant.\n\nA third trial was conducted.")

    # 48 real PDF lines in one flow. The OCR transcript contains eight paragraphs.
    lines = [f"Item {i:02d} was scored." for i in range(1,49)]
    for i,s in enumerate(lines):
        line(60,59+14*i,s,11)
        line(36,59+14*i,str(i+1),8)
    target = [" ".join(lines[i:i+6]) for i in range(0,48,6)]
    finish(target, "\n\n".join(target))

    # A sparse Chinese page with no OCR receipt. An English OCR backend
    # must never be invoked for this page under the fixture routes.
    line(54,70,"作答紀錄",18,"MSung-Light")
    line(54,120,"受試者先完成練習，接著",12,"MSung-Light")
    line(54,136,"回答兩個問題。",12,"MSung-Light")
    finish(["作答紀錄","受試者先完成練習，接著回答兩個問題。"],None,"ocr_full")
    c.save()
    for name, data in [("gold",gold), ("input",bundle)]:
        (root/(name+".json")).write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",
                                         encoding="utf-8")


if __name__ == "__main__":
    build()
