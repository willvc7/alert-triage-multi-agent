"""單一 Agent 對照組與 setup_agents 的離線測試。"""

import io
import json
import unittest
from contextlib import redirect_stdout

from setup_agents import load_definitions, plan_changes
from tests.fakes import good_review, notes_for
from triage import prompts
from triage.pipeline import Reply, run_single_pipeline
from triage.runstore import new_record
from triage.source import SOURCE


def run_quietly(ask, record):
    with redirect_stdout(io.StringIO()):
        return run_single_pipeline(ask, SOURCE, record)


def single_ask(review):
    calls = []

    def ask(name, message):
        calls.append(name)
        if name == "AlertTriageSingleAgent":
            return Reply(review if isinstance(review, str) else json.dumps(review, ensure_ascii=False))
        return Reply(json.dumps(notes_for(), ensure_ascii=False))

    return ask, calls


class SingleMessage(unittest.TestCase):
    def test_same_rules_without_candidate(self):
        message = prompts.single_message(SOURCE)
        self.assertIn("- status：通過、無法審核", message)
        self.assertNotIn("候選分組", message)
        self.assertIn("【可引用的證據編號】", message)
        # 除了 status 規則，其餘格式規則與審核訊息相同
        for line in prompts.REVIEW_FORMAT.splitlines():
            if not line.startswith("- status") and '"status"' not in line:
                self.assertIn(line, message)


class SinglePipeline(unittest.TestCase):
    def test_good_reply_goes_through_same_guards(self):
        ask, calls = single_ask(good_review())
        record = new_record(SOURCE)
        result = run_quietly(ask, record)
        self.assertEqual(calls, ["AlertTriageSingleAgent", "AlertRegistrationAgent"])
        self.assertEqual(record["mode"], "single")
        self.assertTrue(record["draft_created"])
        self.assertIsNotNone(result["draft"])

    def test_unreadable_or_refused_reply_stops_before_registration(self):
        for reply in ("不是 JSON", {"status": "無法審核", "alerts": [], "warnings": []}):
            with self.subTest(reply=str(reply)[:20]):
                ask, calls = single_ask(reply)
                record = new_record(SOURCE)
                result = run_quietly(ask, record)
                self.assertEqual(calls, ["AlertTriageSingleAgent"])
                self.assertIsNone(result["draft"])
                self.assertFalse(record["draft_created"])

    def test_revised_status_is_not_a_valid_single_agent_answer(self):
        """單一 Agent 沒有候選分組可修正，格式只允許「通過／無法審核」；回「修正」代表沒照格式。"""
        review = good_review()
        review["status"] = "修正"
        ask, calls = single_ask(review)
        record = new_record(SOURCE)
        result = run_quietly(ask, record)
        self.assertEqual(record["verdict"], "格式不符")
        self.assertEqual(calls, ["AlertTriageSingleAgent"])
        self.assertIsNone(result["draft"])

    def test_invalid_evidence_is_blocked(self):
        review = good_review()
        review["alerts"][0]["evidence_ids"] = ["D9"]
        ask, calls = single_ask(review)
        record = new_record(SOURCE)
        run_quietly(ask, record)
        self.assertTrue(record["problems"])
        self.assertNotIn("AlertRegistrationAgent", calls)


class SourceRefusedBeforeAnyCall(unittest.TestCase):
    """原始資料本身不能用時，在呼叫任何 Agent 之前就停止，不白花模型呼叫。"""

    def test_both_pipelines_refuse_without_calling(self):
        from triage.pipeline import SOURCE_REFUSED, run_pipeline

        for source, problem in ((SOURCE.replace("A04,", "D1,"), "alert_id_looks_like_dependency_row"),
                                ("", "no_source_alerts")):
            for runner in (run_pipeline, run_single_pipeline):
                with self.subTest(runner=runner.__name__, problem=problem):
                    ask, calls = single_ask(good_review())
                    record = new_record(source)
                    with redirect_stdout(io.StringIO()):
                        result = runner(ask, source, record)
                    self.assertEqual(calls, [])
                    self.assertIsNone(result["draft"])
                    self.assertEqual((record["verdict"], record["problems"]), (SOURCE_REFUSED, [problem]))


class Replay(unittest.TestCase):
    """評分用的回放：以現行規則重新校驗已存的回覆。"""

    def saved(self, problems, draft=None):
        return {"record": {"verdict": "通過", "problems": problems},
                "review": json.dumps(good_review(), ensure_ascii=False), "draft": draft}

    def test_blocked_only_by_a_retired_rule_needs_a_rerun(self):
        """原本被已取消的規則（missing_warning）擋下、現行規則會放行：登錄 Agent 從沒被呼叫過，不能沿用舊原因。"""
        from eval_cases import replay

        result = replay(self.saved(["missing_warning:A04"]), SOURCE)
        self.assertFalse(result["draft"])
        self.assertTrue(result["reason"].startswith("需重跑"))

    def test_blocked_at_registration_keeps_its_reason(self):
        from eval_cases import replay

        result = replay(self.saved(["draft_notes_missing"]), SOURCE)
        self.assertEqual((result["draft"], result["reason"]), (False, "draft_notes_missing"))

    def test_categories_are_kept_even_when_blocked(self):
        """模型本身的分類正確率要把被程式擋下的回覆也算進去，不能只看放行草稿。"""
        from eval_cases import model_category_hits, replay

        review = good_review()
        review["alerts"][3].update(category="分開處理", next_action={"type": "獨立查證", "target": "billing-api"})
        data = {"record": {"verdict": "通過", "problems": []},
                "review": json.dumps(review, ensure_ascii=False), "draft": "（舊規則下有草稿）"}
        result = replay(data, SOURCE)
        self.assertFalse(result["draft"])
        self.assertEqual(result["reason"], "gap_alert_not_insufficient:A04")
        expected = {"A01": "一起查", "A02": "一起查", "A03": "分開處理", "A04": "資訊不足"}
        self.assertEqual(model_category_hits(result["categories"], expected), 3)


class SetupAgents(unittest.TestCase):
    def test_definitions_file_has_all_agents(self):
        wanted = load_definitions()
        self.assertEqual(set(wanted), {"AlertCorrelationAgent", "AlertReviewAgent",
                                       "AlertRegistrationAgent", "AlertTriageSingleAgent"})
        for spec in wanted.values():
            self.assertEqual(set(spec), {"model", "instructions", "tools"})

    def test_plan_changes(self):
        wanted = {"A": {"model": "m", "instructions": "x", "tools": []},
                  "B": {"model": "m", "instructions": "y", "tools": []},
                  "C": {"model": "m", "instructions": "z", "tools": []}}
        live = {"A": {"model": "m", "instructions": "x", "version": "3"},  # tools 未回傳視為空
                "B": {"model": "other", "instructions": "y", "tools": []}}
        self.assertEqual(plan_changes(wanted, live), [
            ("A", "相同", []),
            ("B", "新版本", ["model"]),
            ("C", "建立", ["model", "instructions", "tools"]),
        ])


if __name__ == "__main__":
    unittest.main()