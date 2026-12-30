import json
import unittest
from pathlib import Path
import pymupdf as fitz
import layout
from fusion import fuse,cleanup,parse
from run import run,process,validate
from evaluate import score

ROOT=Path(__file__).resolve().parent
PDF=ROOT/"fixtures/paper.pdf"
DATA=json.loads((ROOT/"fixtures/input.json").read_text())
GOLD=json.loads((ROOT/"fixtures/gold.json").read_text())

def blocks(*args):
    return [dict(kind="text",text=t,refs=[f"n{i}"]) for i,t in enumerate(args)]

class Paper(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pages=run(PDF,DATA)["pages"]
        with fitz.open(PDF) as doc:
            cls.native=[layout.extract(p) for p in doc]

    def test_golden_and_determinism(self):
        self.assertEqual(self.pages,run(PDF,DATA)["pages"])
        self.assertEqual([p["text"] for p in self.pages],["\n\n".join(row) for row in GOLD])

    def test_real_pdf_and_scan(self):
        with fitz.open(PDF) as doc:
            self.assertEqual(len(doc),8)
            self.assertEqual(doc[2].get_text(),"")
            self.assertTrue(doc[2].get_images())
            self.assertLess(doc[0].get_text().index("later feedback"),doc[0].get_text().index("An experi"))
        self.assertEqual(self.pages[2]["items"][0]["source"],"ocr_page")

    def test_routes_and_plan(self):
        plan=run(PDF,dict(DATA,ocr={}),True)["pages"]
        self.assertEqual([p["page"] for p in plan if p["needs_ocr"]],[1,3,4,5,7,8])
        self.assertEqual([p["route"] for p in plan],[p["route"] for p in self.pages])
        self.assertEqual(plan[1]["why"],"usable_short_layer")
        self.assertEqual(set(plan[0]["signals"]),{"columns","math","table"})
        self.assertEqual(plan[7]["signals"],["math"])
        self.assertIsNone(process(self.native[1],"text_direct",DATA["ocr"]["1"])["condition"])

    def test_degraded_and_partial_layer(self):
        self.assertEqual(layout.plan(self.native[1],"text_direct",True)[0],"ocr_full")
        self.assertEqual(layout.plan(dict(self.native[1],image_fraction=.9),"ocr_full")[0],"ocr_full")
        self.assertEqual(layout.plan(self.native[2],"text_direct")[0],"ocr_full")
        self.assertEqual(layout.plan(self.native[5],"render_suspect_pages")[0],"render_suspect_pages")

    def test_coverage_no_duplicate_consumption(self):
        for p,native in zip(self.pages,self.native):
            refs=[r for x in p["items"] for r in x["refs"]]
            self.assertEqual(refs,[r for x in native["native"] for r in x["refs"]])
            raw={x["id"]:x for x in p["raw"]}
            expanded=[v for r in refs for v in raw[r].get("members",[r])]
            self.assertCountEqual(expanded+p["removed"],[r for r in raw if r.startswith("n")])
            self.assertCountEqual([r for x in p["items"] for r in x["ocr"]]+
                                  [x["id"] for x in p["excluded"]],[x["id"] for x in p["ocr_blocks"]])

    def test_cross_column_many_to_many(self):
        p=self.pages[0]
        self.assertEqual(len(p["removed"]),8)
        self.assertEqual(p["items"][0]["source"],"native_fallback")
        self.assertEqual(len(p["items"][2]["ocr"]),3)
        self.assertEqual(len(p["items"][2]["cuts"]),1)
        self.assertEqual(p["items"][1]["joins"],[["experi-\nmental","experimental"]])
        self.assertIn("follow-up",p["text"])

    def test_protected_and_conflicts(self):
        metrics=score(GOLD,self.pages,DATA["ocr"])
        self.assertEqual(metrics["exact_protected"],5)
        self.assertEqual(metrics["native_fallbacks"],4)
        self.assertEqual(metrics["review_pages"],[1,4,5,7])
        pairs=[(x["native"],x["ocr"]) for p in self.pages for t in p["items"] for x in t.get("conflicts",[])]
        self.assertEqual(pairs,[("beliefs","bel1efs"),("estimated","estirnated"),("120","12O"),("score","sc0re")])
        self.assertEqual(self.pages[6]["items"][1]["inline"][0][-1],"$x_i$")

    def test_repeated_paragraph_not_deduplicated(self):
        self.assertEqual(self.pages[4]["text"].count("same prompt"),2)
        self.assertEqual([i.get("reason") for i in self.pages[4]["items"]].count("ambiguous_repeat"),2)
        self.assertNotIn("patients",self.pages[3]["text"])

    def test_no_ocr_and_fuse_trip(self):
        failure=process(self.native[2],"ocr_full")
        self.assertIn("no_transcript",failure["issues"])
        for receipt in [None,dict(DATA["ocr"]["1"],degenerate=True),dict(DATA["ocr"]["1"],text="")]:
            p=process(self.native[0],"render_suspect_pages",receipt)
            self.assertTrue(p["review"])
            self.assertTrue(all(t["source"]=="native_fallback" for t in p["items"]))
            self.assertNotIn("estirnated",p["text"])

    def test_corrupt_structure_no_substitution(self):
        for idx,bad in [(1,"| Group | N |\n| --- | --- |\n| A | 7 |\n| B | 50 |"),
                        (4,"<table><tr><td>bad</td></tr>"),(8,"$$R = \\frac{c + d}{a + b}$$"),
                        (7,"\\[z = x - 3\\]")]:
            receipt=dict(DATA["ocr"][str(idx)],text=bad)
            p=process(self.native[idx-1],"render_suspect_pages",receipt)
            self.assertTrue(p["review"])
            self.assertTrue(p["excluded"])
            self.assertNotIn(bad,p["text"])
            self.assertNotIn("ocr_structure",[t["source"] for t in p["items"]])

    def test_omlx_contract(self):
        receipt=dict(DATA["ocr"]["1"],engine="vlm.fake",model="test-only",
                     runtime="test-runtime",platform="omlx")
        p=process(self.native[0],"text_direct",receipt)
        self.assertEqual(p["condition"]["platform"],"omlx")
        self.assertEqual(p["condition"]["runtime"],"test-runtime")
        for extra in [dict(api_key="fixture"),dict(platform="ollama"),dict(engine="cloud.fake"),
                      dict(runtime=""),dict(dpi=-1),dict(degenerate=0)]:
            with self.assertRaises(ValueError):
                validate(dict(receipt,**extra))

    def test_original_pdf_page_numbers(self):
        request=dict(DATA,per_page_routes={"7":"render_suspect_pages","2":"text_direct"},
                     ocr={"7":DATA["ocr"]["7"]})
        pages=run(PDF,request)["pages"]
        self.assertEqual([p["page"] for p in pages],[2,7])
        self.assertEqual(pages[1]["text"],"\n\n".join(GOLD[6]))
        with self.assertRaises(ValueError):
            run(PDF,dict(request,ocr=DATA["ocr"]))

    def test_respect_explicit_full_on_dense_page(self):
        self.assertEqual(layout.plan(self.native[5],"ocr_full")[0],"ocr_full")
        self.assertEqual(layout.plan(dict(self.native[1],image_fraction=.9),"text_direct")[0],"ocr_full")

    def test_triage_custom_threshold(self):
        pages=run(PDF,dict(DATA,text_chars_min=20),True)["pages"]
        self.assertEqual(pages[1]["route"],"ocr_full")
        with self.assertRaises(ValueError):
            run(PDF,dict(DATA,text_chars_min=0),True)

    def test_bad_page_map(self):
        for k,v in [("per_page_routes",{}),("ocr",{"9":DATA["ocr"]["1"]}),("version",2)]:
            with self.assertRaises(ValueError):
                run(PDF,dict(DATA,**{k:v}))
        with self.assertRaises(ValueError):
            layout.plan(self.native[1],"mixed")

class Alignment(unittest.TestCase):
    def test_no_phantom_words_or_shift(self):
        native="The chosen group has four samples in this test."
        for wrong in ["The group has four samples in this test.",
                      "The wrong chosen group has four samples in this test.",
                      "The group has four samples in this new test."]:
            out,_,excluded=fuse(blocks(native),wrong)
            self.assertEqual(out[0]["text"],native)
            self.assertTrue(excluded)
            self.assertEqual(out[0]["source"],"native_fallback")

    def test_48_physical_lines_to_eight_paragraphs(self):
        # New synthetic stress case, independent of the historic consensus run.
        lines=[f"Observation {i} was recorded correctly." for i in range(48)]
        paragraphs=["\n".join(lines[i:i+6]) for i in range(0,48,6)]
        ocr="\n\n".join(s.replace("\n"," ") for s in paragraphs)
        out,_,excluded=fuse(blocks(*paragraphs),ocr)
        self.assertFalse(excluded)
        self.assertEqual(len(out),8)
        self.assertEqual("\n\n".join(t["text"] for t in out),ocr)

    def test_split_merge(self):
        a,b="Participants rated effort.","Scores improved later."
        self.assertEqual(fuse(blocks(a+" "+b),a+"\n\n"+b)[0][0]["text"],a+"\n\n"+b)
        self.assertEqual(fuse(blocks(a,b),a+" "+b)[0][0]["text"],a+" "+b)

    def test_cjk_native_retained(self):
        a="學生進行練習後\n再作答。"
        out,_,_=fuse(blocks(a),"學生進行練習後再做答。")
        self.assertEqual(out[0]["text"],a.replace("\n",""))
        self.assertEqual(out[0]["conflicts"][0]["native"],"作")

    def test_hyphen_requires_local_support(self):
        self.assertEqual(cleanup("follow-\nup study","follow-up study")[0],"follow-up study")
        out,_,_=fuse(blocks("re-\ncreation was slow."),"The recreation centre is closing.")
        self.assertEqual(out[0]["text"],"re-creation was slow.")

    def test_numbered_list_is_not_margin(self):
        lines=[dict(id=str(k),text=str(k),box=[30,k*15,35,k*15+12],size=11,kind="text")
               for k in (1,2,3,5)]
        lines.extend([dict(text="List",box=[50,k*15,90,k*15+12],size=11,kind="text") for k in (1,2,3)])
        self.assertEqual(layout.remove_numbers(lines,612)[1],[])

    def test_unsafe_inline(self):
        for raw in ("We use $x_j$ to estimate the true value.","We use $x_i to estimate the true value."):
            out,_,_=fuse(blocks("We use x_i to estimate the true value."),raw)
            self.assertEqual(out[0]["source"],"native_fallback")

    def test_structure_parser(self):
        for text in ["$$","$$\nx + 2","\\[\nx+3","| A | B |\n| 1 | 2 |",
                     "<table><tr><td>A</tr></table>", "<table onclick='bad'><tr></tr></table>"]:
            self.assertFalse(parse(text)[0]["valid"])
        self.assertEqual([x["kind"] for x in parse("Before\n$$\nx=2\n$$\nAfter")],["text","math","text"])

    def test_budget_fallback(self):
        native=blocks(*(f"block {i}" for i in range(101)))
        out,_,_=fuse(native,"block 0")
        self.assertEqual(len(out),101)
        self.assertTrue(all(t["source"]=="native_fallback" for t in out))

if __name__=="__main__":
    unittest.main()
