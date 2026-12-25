"""評測腳本的離線測試：公開數字怎麼算出來、已存回覆能不能沿用。全部使用假回覆，不呼叫模型。"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import eval_cases
import eval_compare
from tests.fakes import good_review
from triage.pipeline import Reply
from triage.source import SOURCE

IDS = ["A01", "A02", "A03", "A04"]


def _case(key, together, expected):
    return {"key": key, "title": key, "source": SOURCE, "ids": IDS, "together": together,
            "expected": dict(zip(IDS, expected, strict=True))}


# 同一份原始資料、兩種標準答案：t2 認為 A01、A02 不該併組，同一份回覆在 t2 就是併錯
CASES = [
    _case("t1", [["A01", "A02"]], ["一起查", "一起查", "分開處理", "資訊不足"]),
    _case("t2", [], ["分開處理", "分開處理", "分開處理", "資訊不足"]),
]


def _split_review():
    """把該一起查的 A01、A02 拆開；符合程式規則，會放行，但算漏併。"""
    review = good_review()
    for entry, service in zip(review["alerts"][:2], ("orders-db", "orders-api"), strict=True):
        entry.update(category="分開處理", group=None, next_action={"type": "獨立查證", "target": service})
    return review


def _gap_review():
    """依賴尚未盤點的 A04 標成分開處理：程式會擋下，其餘三筆分類正確。"""
    review = good_review()
    review["alerts"][3].update(category="分開處理", next_action={"type": "獨立查證", "target": "billing-api"})
    return review


class ScoreArm(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        for name, value in (("OUT", self.out), ("CALLS", self.out / "calls"), ("CASES", CASES)):
            patcher = mock.patch.object(eval_compare, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        (self.out / "multi").mkdir()
        (self.out / "calls").mkdir()

    def save(self, name, review, draft=True, seconds=1.0, tokens=100):
        steps = [{"agent": "AlertReviewAgent", "model": "m", "seconds": seconds,
                  "input_tokens": tokens, "output_tokens": 0}]
        eval_cases.write_json(self.out / "multi" / f"{name}.json", {
            "record": {"verdict": review["status"], "problems": [], "steps": steps},
            "review": json.dumps(review, ensure_ascii=False), "draft": "草稿" if draft else None})

    def test_counts_come_from_the_right_replies(self):
        self.save("t1_1", good_review())  # 全對
        self.save("t1_2", _split_review())  # 漏併 1、分類對 2 筆
        self.save("t1_3", _gap_review(), draft=False)  # 被擋下：只計入「含被擋下」的分類，對 3 筆
        self.save("t1_4", good_review())  # 全對；讓對錯次數不同，算反了才看得出來
        self.save("t2_1", good_review())  # 併錯 1、分類對 2 筆
        self.save("t2_2", {"status": "無法審核", "alerts": []}, draft=False)  # 沒有分類可算
        result = eval_compare.score_arm("multi")
        expected = {"runs": 6, "drafts": 4, "listed": 16, "expected": 16, "wrong": 1, "missed": 1,
                    "category_hits": 12, "model_category_hits": 15, "model_expected": 20}
        self.assertEqual({k: result[k] for k in expected}, expected)
        self.assertEqual(result["blocked"], ["t1_3（gap_alert_not_insufficient:A04）", "t2_2（無法審核）"])
        self.assertEqual((result["per_case"]["t1"]["missed"], result["per_case"]["t2"]["wrong"]), (1, 1))

    def test_draft_released_under_old_rules_is_blocked_by_current_rules(self):
        self.save("t1_1", _gap_review())
        result = eval_compare.score_arm("multi")
        self.assertEqual((result["original_drafts"], result["drafts"]), (1, 0))
        self.assertEqual(result["blocked_by_new_rules"], ["t1_1（gap_alert_not_insufficient:A04）"])

    def test_consistency_needs_two_drafts_with_the_same_result(self):
        self.save("t1_1", good_review())
        self.save("t1_2", good_review("修正"))  # 狀態不同、分流相同：算一致
        self.save("t2_1", good_review())
        self.save("t2_2", _split_review())
        result = eval_compare.score_arm("multi")
        self.assertEqual((result["consistent_cases"], result["cases_with_2plus_drafts"]), (1, 2))

    def test_medians_use_the_real_call_time_not_the_cached_one(self):
        """中斷後重跑沿用快取時，紀錄裡的秒數接近 0；有 calls/ 就以它為準。"""
        self.save("t1_1", good_review(), seconds=0.0, tokens=100)
        self.save("t1_2", good_review(), seconds=4.0, tokens=300)
        for agent, seconds in (("AlertCorrelationAgent", 6.0), ("AlertReviewAgent", 4.0)):
            eval_cases.write_json(self.out / "calls" / f"multi_t1_1__{agent}__x.json", {"seconds": seconds})
        result = eval_compare.score_arm("multi")
        self.assertEqual((result["median_seconds"], result["median_tokens"]), (7.0, 200))
        self.assertEqual(result["models"], {"m": 2})


class SavedReplies(unittest.TestCase):
    AGENT = "AlertReviewAgent"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.calls = Path(temp.name) / "calls"
        self.asked = []

    def ask(self, agent, message):
        self.asked.append(agent)
        return Reply("回覆")

    def check(self):
        output = io.StringIO()
        with redirect_stdout(output):
            eval_cases.check_definitions(self.calls)
        return output.getvalue()

    def test_changed_agent_definition_stops_before_reusing_replies(self):
        """只改系統指示、訊息沒變時，快取檔名不變，曾會默默沿用舊指示產生的回覆。"""
        ask = eval_cases.cached(self.ask, "c1_1", self.calls)
        ask(self.AGENT, "訊息")
        ask(self.AGENT, "訊息")
        self.assertEqual(self.asked, [self.AGENT])  # 定義沒變：沿用，不重複呼叫
        self.assertEqual(self.check(), "")

        changed = eval_cases.load_definitions()
        changed[self.AGENT]["instructions"] += "新規則"
        with mock.patch.object(eval_cases, "load_definitions", return_value=changed):
            with self.assertRaisesRegex(SystemExit, self.AGENT):
                self.check()

    def test_replies_saved_before_the_check_existed_are_kept_with_a_reminder(self):
        self.calls.mkdir()
        eval_cases.write_json(self.calls / "c1_1__x.json", {"agent": self.AGENT, "reply": {"text": "舊回覆"}})
        self.assertIn("1 份已存回覆沒有 Agent 定義的紀錄", self.check())

    def test_every_collecting_script_checks_first(self):
        import eval_injection

        for module in (eval_cases, eval_compare, eval_injection):
            with self.subTest(module.__name__):
                with (mock.patch.object(module, "check_definitions", side_effect=SystemExit("停止")),
                      mock.patch("triage.foundry.foundry_agents") as agents):
                    with self.assertRaises(SystemExit):
                        module.collect()
                    agents.assert_not_called()


if __name__ == "__main__":
    unittest.main()
