"""Exercise two PDF suites and provenance. All inputs are synthetic."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pymupdf as fitz

from evaluate import ordered_exact, score
from fusion import fuse, tokens
from make_challenge import build
from run import run
from test_fusion import blocks

ROOT = Path(__file__).resolve().parent
FIX = ROOT / "fixtures" / "challenge"


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


class Challenge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load(FIX / "input.json")
        cls.rows = run(FIX/"paper.pdf", cls.data)["pages"]
        cls.gold = load(FIX/"gold.json")
        cls.receipts = load(ROOT/"results/challenge/tesseract.json")
        cls.real = run(FIX/"paper.pdf", dict(cls.data, ocr=cls.receipts))["pages"]

    def test_manual_gold_and_known_partial_failure(self):
        for i in (0, 1, 3, 4):
            self.assertEqual(self.rows[i]["text"], "\n\n".join(self.gold[i]))
        self.assertNotEqual(self.rows[2]["text"], "\n\n".join(self.gold[2]))
        self.assertEqual([p["page"] for p in self.rows if p["review"]], [1,2,3])

    def test_pdf_rebuild_and_traditional_chinese(self):
        with TemporaryDirectory() as tmp:
            build(Path(tmp))
            with fitz.open(Path(tmp)/"paper.pdf") as doc:
                self.assertEqual(len(doc),5)
                self.assertIn("作答紀錄", doc[4].get_text())
            self.assertEqual(load(Path(tmp)/"gold.json"), self.gold)
            self.assertEqual(run(Path(tmp)/"paper.pdf",self.data)["pages"], self.rows)
        self.assertEqual(self.rows[4]["route"], "text_direct")
        self.assertIsNone(self.rows[4]["condition"])

    def test_gold_is_not_an_input_to_worker(self):
        with patch("pathlib.Path.read_text", side_effect=AssertionError("opened a sidecar")):
            self.assertEqual(run(FIX/"paper.pdf",self.data)["pages"], self.rows)

    def test_forty_eight_lines_to_eight_paragraphs(self):
        p = self.rows[3]
        self.assertEqual(len(p["removed"]),48)
        self.assertEqual(len(p["items"]),1)
        item = p["items"][0]
        self.assertEqual((len(item["refs"]),len(item["ocr"]),len(item["cuts"])), (48,8,7))
        self.assertFalse(p["excluded"])
        self.assertEqual(p["text"].split("\n\n"), self.gold[3])
        for i in range(1,49):
            self.assertEqual(p["text"].count(f"Item {i:02d} was scored."),1)
        # Plain OCR has no evidence for the eight breaks. Do not invent them.
        self.assertEqual(self.real[3]["text"].count("was scored."),48)
        self.assertNotEqual(self.real[3]["text"],p["text"])

    def test_negative_control_keeps_negation_sign_cell_and_no_invention(self):
        p = self.rows[2]
        self.assertIn("did not detect",p["text"])
        self.assertIn("q = 12 - 3",p["text"])
        self.assertIn("Repeat | 32",p["text"])
        self.assertNotIn("third trial",p["text"])
        self.assertEqual(p["excluded"][0]["diagnostic_edits"][0]["native_tokens"],["not"])
        self.assertEqual(sum(t.get("reason")=="structure_unverified" for t in p["items"]),2)

    def test_source_conservation_for_both_engines(self):
        for p in self.rows+self.real:
            used = [r for t in p["items"] for r in t["refs"]]
            used += p["removed"] + [r for b in p["raw"] for r in b.get("members",[])]
            self.assertCountEqual(used,[t["id"] for t in p["raw"]])
            ids = [i for t in p["items"] for i in t["ocr"]]
            ids += [e["id"] for e in p["excluded"]]
            self.assertCountEqual(ids,[t["id"] for t in p["ocr_blocks"]])
            for t in p["items"]:
                self.assertEqual(t["text"],p["text"][slice(*t["output_range"])])
                if "token_alignment" not in t:
                    continue
                left = right = 0
                for op in t["token_alignment"]:
                    self.assertEqual((left,right),(op["native"][0],op["ocr"][0]))
                    left,right=op["native"][1],op["ocr"][1]
                self.assertEqual(left,len(tokens(t["text"].replace("$",""))))
                self.assertEqual(right,sum(len(tokens(o["text"].replace("$","")))
                                           for o in p["ocr_blocks"] if o["id"] in t["ocr"]))

    def test_real_plain_text_receipts(self):
        p = self.real[2]
        verified = [i for i in p["items"] if i["source"]=="native_verified_structure"]
        self.assertEqual([t["kind"] for t in verified],["math","table"])
        self.assertTrue(p["review"])
        self.assertIn("inline_unverified",[x.get("reason") for x in self.real[1]["items"]])
        for item in verified:
            original = next(b for b in p["ocr_blocks"] if b["id"]==item["ocr"][0])
            self.assertIn(original["text"],self.receipts["3"]["text"])
            self.assertNotEqual(original["text"],item["text"])
        self.assertFalse(any(t["source"]=="native_verified_structure" for t in self.real[0]["items"]))

    def test_metrics_keep_content_separate_from_markup(self):
        for rows, receipts in [(self.rows,self.data["ocr"]),(self.real,self.receipts)]:
            stats = score(self.gold, rows, receipts)
            self.assertEqual(stats["confirmed_content"], 2)
            self.assertEqual(stats["accepted_wrong_content"],0)
            self.assertEqual(stats["total_protected"],4)
        self.assertEqual(ordered_exact(["left","right"],["right","left"]),1)
        self.assertEqual(ordered_exact(["A","A"],["A"]),1)
        with self.assertRaises(ValueError):
            score(self.gold, self.real[::-1], self.receipts)

    def test_noncontiguous_request_does_not_expand(self):
        data = dict(version=1, per_page_routes={"5":"ocr_full","2":"render_suspect_pages"},
                    ocr={"2":self.data["ocr"]["2"]})
        rows = run(FIX/"paper.pdf",data)["pages"]
        self.assertEqual(rows,[self.rows[1],self.rows[4]])


class TokenProjection(unittest.TestCase):
    def test_recovers_unequal_token_counts_with_cut(self):
        a = "All subjects completed the assessment before the test."
        b = "The sample size was recorded."
        for rendered,op in [(a.replace("assessment","assess ment")+"\n\n"+b,"ocr_split"),
                            (a+"\n\n"+b.replace("sample size","samplesize"),"ocr_merge")]:
            item=fuse(blocks(a+" "+b),rendered)[0][0]
            self.assertEqual(item["text"],a+"\n\n"+b)
            self.assertEqual([r["op"] for r in item["token_alignment"]],["equal",op,"equal"])
            edit = item["conflicts"][0]
            self.assertEqual((a+" "+b)[slice(*edit["offset"])], edit["native"])

    def test_equal_total_with_two_spacing_errors(self):
        a = "We measured persistence and the sample size in separate trials."
        o = "We measured persist ence and the samplesize in separate trials."
        item=fuse(blocks(a),o)[0][0]
        self.assertEqual(item["text"],a)
        self.assertEqual([t["op"] for t in item["token_alignment"] if t["op"]!="equal"],
                         ["ocr_split","ocr_merge"])

    def test_insertion_and_omission_are_only_diagnostics(self):
        native="All groups did not meet the prespecified cutoff."
        for raw,op in [(native.replace("did not","did"),"delete"),
                       (native.replace("groups","groups here"),"insert")]:
            items, _, excluded=fuse(blocks(native),raw)
            self.assertEqual(items[0]["source"],"native_fallback")
            self.assertFalse(items[0]["ocr"])
            self.assertEqual(excluded[0]["diagnostic_edits"][0]["op"],op)
            self.assertEqual(excluded[0]["candidate_refs"],["n0"])

    def test_numeric_merge_and_unanchored_split_rejected(self):
        for native, raw in [("The group had 1234 subjects.","The group had 12 34 subjects."),
                            ("Assessment was held at baseline.","Assess ment was held at baseline."),
                            ("We changed the assessment before testing.",
                             "We changed the assess\n\nment before testing.")]:
            self.assertEqual(fuse(blocks(native),raw)[0][0]["source"],"native_fallback")

    def test_tied_assignment_falls_back_on_both_sides(self):
        native=blocks("We included 18 observations.", "We included 19 observations.")
        items,_,excluded=fuse(native, "We included 17 observations.")
        self.assertEqual([i["reason"] for i in items], ["ambiguous_alignment"]*2)
        self.assertEqual(excluded,[{"id":"o0","reason":"ambiguous_alignment"}])

    def test_exact_six_to_one_with_no_duplicate(self):
        native=[f"Observation {i} was reported." for i in range(6)]
        items,_,excluded=fuse(blocks(*native)," ".join(native))
        self.assertFalse(excluded)
        self.assertEqual(len(items),1)
        self.assertEqual(len(items[0]["refs"]),6)

    def test_many_ocr_blocks_use_bounded_fallback(self):
        items, raw, excluded = fuse(blocks("Only one native paragraph."),"\n\n".join(["extra"]*101))
        self.assertEqual(items[0]["reason"],"alignment_budget")
        self.assertEqual((len(raw),len(excluded)),(1,1))


class PlainRecognition(unittest.TestCase):
    def test_plain_text_is_explicit_and_conservative(self):
        native = [dict(kind="table",text="Arm | N\nPre | 42",refs=["n1"],
                       cells=[["Arm","N"],["Pre","42"]])]
        for raw in ["Arm N\nPre 24", "Arm N\nPre 42\n\nArm N\nPre 42", "Arm N\nPre 42 extra"]:
            self.assertEqual(fuse(native,raw,plain_tesseract=True)[0][0]["source"],"native_fallback")
        self.assertEqual(fuse(native,"Arm N\nPre 42")[0][0]["source"],"native_fallback")
        self.assertEqual(fuse(native,"Arm N\nPre 42",plain_tesseract=True)[0][0]["source"],
                         "native_verified_structure")

    def test_math_sign_case_and_number_must_match(self):
        native = [dict(kind="math",text="q = 10 - 3",refs=["n1"])]
        for raw in ["q=10+3", "Q=10-3", "q=1 0-3","q=10-3 and more"]:
            self.assertEqual(fuse(native,raw,plain_tesseract=True)[0][0]["source"],"native_fallback")

    def test_ambiguous_or_malformed_table_cannot_be_reinterpreted(self):
        native = [dict(kind="table",text="Arm | N\nPre | 42",refs=[ref],
                       cells=[["Arm","N"],["Pre","42"]]) for ref in ("a","b")]
        for subset,raw in [(native,"Arm N\nPre 42"), (native[:1],"<table>\nArm N\nPre 42")]:
            items,_,_=fuse(subset,raw,plain_tesseract=True)
            self.assertTrue(all(t["source"]=="native_fallback" for t in items))


if __name__ == "__main__":
    unittest.main()
