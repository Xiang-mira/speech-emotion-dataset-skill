import runpy
import unittest

from test_pipeline import SCRIPT


text_findings = runpy.run_path(str(SCRIPT.with_name("text_quality.py")))["text_findings"]
CONFIG = {"labels": ["开心", "悲伤", "愤怒", "害怕", "厌恶", "惊讶", "中性"],
          "label_aliases": ["angry"]}


def row(text, *, cue="说到这里稍微停一下。", sid="A01", pair=""):
    return {"sample_id": sid, "text": text, "cue": cue, "pair_id": pair, "intended_label": "开心"}


class TextQualityTest(unittest.TestCase):
    def test_labels_cannot_hide_in_whitespace_symbols_traditional_or_case(self):
        text = "我很開·心，还有点驚\u200b訝。这次真生 氣，我在生气；ＨＥＬＬＯ，ＡＮＧＲＹ。他看起来很悲\n傷。"
        hit = next(item for item in text_findings([row(text)], CONFIG) if item["code"] == "label_in_text")
        self.assertEqual(hit["severity"], "error")
        evidence = [item["text"] for item in hit["evidence"]]
        self.assertCountEqual(evidence, ["開·心", "驚\u200b訝", "生 氣", "生气", "ＡＮＧＲＹ", "悲\n傷"])
        for span in hit["evidence"]:
            self.assertEqual(text[span["start"]:span["end"]], span["text"])

    def test_incidental_words_and_soft_cues_stay_review_items(self):
        text = "拿支中性笔记下开心果的价格，我刚才还很高兴能赶上。"
        items = {item["code"]: item for item in text_findings([row(text)], CONFIG)}
        self.assertNotIn("label_in_text", items)
        self.assertEqual({entry["text"] for entry in items["label_boundary_review"]["evidence"]}, {"中性", "开心"})
        self.assertEqual(items["emotion_word_review"]["severity"], "warning")

    def test_punctuation_and_ascii_word_boundaries_are_not_erased_by_matching(self):
        text = "我很开心，果然拿到了。衣领有点松开，心里总担心掉了。这个字是ＭＡＮＧＲＹ。"
        items = {item["code"]: item for item in text_findings([row(text)], CONFIG)}
        self.assertEqual([span["text"] for span in items["label_in_text"]["evidence"]], ["开心"])
        self.assertEqual([span["text"] for span in items["label_boundary_review"]["evidence"]], ["开，心"])

    def test_stage_copy_and_style_have_distinct_evidence(self):
        text = "（低声停顿）根据您的需求，首先确认开关，其次核对计时。说这句时把尾音拉长一点。"
        items = {item["code"]: item for item in text_findings(
            [row(text, cue="说这句时把尾音拉长一点。"), row("台词：请把灯关上。", sid="B02")], CONFIG)}
        self.assertEqual(items["script_markup"]["severity"], "error")
        self.assertTrue({"stage_instruction_in_text", "written_register", "cue_inside_text"} <= items.keys())
        self.assertTrue(all(items[key]["severity"] == "warning"
                            for key in ("stage_instruction_in_text", "written_register", "cue_inside_text")))

    def test_identical_pair_cue_has_both_linkable_members(self):
        items = text_findings([row("总算到这里了。", pair="P01", sid=sid) for sid in ("A01", "A02")], CONFIG)
        pair = next(item for item in items if item["code"] == "pair_same_cue")
        self.assertEqual(pair["sample_ids"], ["A01", "A02"])
        self.assertEqual(pair["evidence"][0]["field"], "cue")


if __name__ == "__main__":
    unittest.main()
