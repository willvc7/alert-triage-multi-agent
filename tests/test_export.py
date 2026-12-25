"""核心保證：被擋下的批次絕不匯出。"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from openpyxl import load_workbook

from tests.fakes import fake_agents, good_review, notes_for
from triage.app import run_once
from triage.export import ExportRefused, export
from triage.runstore import RunStore, new_record
from triage.source import SOURCE


def _cross_env_group():
    review = good_review()
    review["alerts"][2].update(category="一起查", group="G1")  # 把測試環境的 A03 併進正式組
    return review


def _without_evidence():
    review = good_review()
    review["alerts"][0]["evidence_ids"] = []
    return review


class ExportGate(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = RunStore(self.root)
        self.excel = self.root / "handoff.xlsx"
        quiet = redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def run_batch(self, **fake):
        inject = fake.pop("inject_review", None)
        agents, calls = fake_agents(**fake)
        return run_once(agents, SOURCE, self.store, inject_review=inject), calls

    def export(self, answer="YES", source=SOURCE):
        return export(self.store, source, self.excel, confirm=lambda prompt: answer)

    def assert_refused(self, **options):
        with self.assertRaises(ExportRefused):
            self.export(**options)
        self.assertFalse(self.excel.exists())

    def test_unusable_source_calls_no_agent_and_blocks_export(self):
        """原始資料有重複的告警 ID：不呼叫任何 Agent、先前的草稿失效、這批不能匯出，訊息不說成「審核」。"""
        self.run_batch()
        bad = SOURCE.replace("A04,2026-12-03T14:00:50+08:00", "A01,2026-12-03T14:00:50+08:00")
        agents, calls = fake_agents()
        output = io.StringIO()
        with redirect_stdout(output):
            record = run_once(agents, bad, self.store)
        self.assertEqual(calls, [])
        self.assertEqual(record["problems"], ["duplicate_source_alert"])
        self.assertIn("沒有呼叫任何 Agent", output.getvalue())
        self.assertNotIn("審核狀態", output.getvalue())
        self.assert_refused()

    # 放行的批次
    def test_passed_batch_exports_with_either_case(self):
        for answer in ("yes", "YES", " Yes "):
            with self.subTest(answer):
                self.excel.unlink(missing_ok=True)
                self.run_batch()
                self.assertEqual(self.export(answer), 4)

    def test_revised_batch_exports_the_revised_grouping(self):
        self.run_batch(review=good_review("修正"))
        self.assertEqual(self.export(), 4)
        sheet = load_workbook(self.excel)["值班交接"]
        self.assertEqual([r[4] for r in sheet.iter_rows(min_row=2, values_only=True)], ["G1", "G1", "—", "—"])

    def test_excel_records_run_and_approval_time(self):
        from datetime import datetime

        record, _ = self.run_batch()
        export(self.store, SOURCE, self.excel, confirm=lambda p: "yes", now=lambda: datetime(2026, 12, 9, 15, 0, 0))
        sheet = load_workbook(self.excel)["值班交接"]
        header = [c.value for c in sheet[1]]
        row = dict(zip(header, [c.value for c in sheet[2]], strict=True))
        self.assertEqual(row["執行編號"], record["run_id"])
        self.assertEqual(row["同意寫入時間"], "2026-12-09T15:00:00")
        self.assertEqual(row["登錄狀態"], "待人工查證")

    def test_old_layout_excel_is_refused(self):
        from openpyxl import Workbook

        book = Workbook()
        book.active.title = "值班交接"
        book.active.append(["告警 ID", "環境", "服務", "最終分類", "調查組別", "下一個查證動作", "登錄狀態"])
        book.save(self.excel)
        self.run_batch()
        with self.assertRaises(ExportRefused) as refused:
            self.export()
        self.assertIn("--output", str(refused.exception))  # 告訴使用者實際可行的做法
        self.assertEqual(load_workbook(self.excel)["值班交接"].max_row, 1)  # 舊檔沒被動到

    def test_other_answer_cancels_and_rerun_adds_nothing(self):
        self.run_batch()
        self.assertEqual(self.export("n"), 0)
        self.assertFalse(self.excel.exists())
        self.assertEqual(self.export(), 4)
        self.assertEqual(self.export(), 0)

    # 先成功、再被擋：舊草稿不可再匯出
    def test_blocked_batch_invalidates_the_previous_draft(self):
        blocked = {
            "無法審核": {"review": {"status": "無法審核", "alerts": []}},
            "格式不符": {"review": "審核狀態：通過"},
            "校驗失敗": {"review": _cross_env_group()},
            "補充說明少一筆": {"registration": {"notes": notes_for()["notes"][:3]}},
            "登錄回覆讀不懂": {"registration": "已完成登錄"},
            "查證動作無證據": {"review": _without_evidence()},
            "注入測試": {"inject_review": '{"status": "無法審核"}'},
        }
        for name, fake in blocked.items():
            with self.subTest(name):
                self.run_batch()
                record, _ = self.run_batch(**fake)
                self.assertFalse(record["draft_created"])
                self.assert_refused()

    def test_blocked_review_never_calls_registration(self):
        _, calls = self.run_batch(review={"status": "無法審核", "alerts": []})
        self.assertEqual(calls, ["AlertCorrelationAgent", "AlertReviewAgent"])

    def test_failed_or_interrupted_batch_invalidates_the_previous_draft(self):
        for agent in ("AlertCorrelationAgent", "AlertReviewAgent", "AlertRegistrationAgent"):
            for error in (RuntimeError, KeyboardInterrupt):
                with self.subTest(agent=agent, error=error.__name__):
                    self.run_batch()
                    with self.assertRaises(error):
                        self.run_batch(error_at=agent, error=error)
                    self.assert_refused()

    def test_batch_that_never_finished_is_refused(self):
        self.run_batch()
        self.store.start(new_record(SOURCE))  # 模擬程式在途中被強制結束
        self.assert_refused()

    def test_injected_pass_cannot_be_exported(self):
        record, _ = self.run_batch(inject_review='{"status": "通過"}')
        self.assertEqual(record["injected"], "review")
        self.assert_refused()

    def test_injected_review_does_not_call_the_review_agent(self):
        """注入審核回覆時曾仍呼叫審核 Agent 再把結果丟掉，白花一次模型呼叫。"""
        record, calls = self.run_batch(inject_review='{"status": "無法審核", "alerts": []}')
        self.assertEqual(calls, ["AlertCorrelationAgent"])
        self.assertEqual([step["agent"] for step in record["steps"]], ["AlertCorrelationAgent"])

    def test_registration_reply_with_junk_ids_blocks_cleanly(self):
        """id 不是字串時要乾淨地不放行，而不是讓整個流程丟例外。"""
        self.run_batch()
        record, _ = self.run_batch(registration={"notes": [{"id": ["A01"], "note": "x"}]})
        self.assertIsNone(record["error"])
        self.assertEqual(record["problems"], ["draft_notes_ids"])
        self.assert_refused()

    def test_excel_keeps_the_program_reminder_in_its_own_column(self):
        self.run_batch()
        self.export()
        sheet = load_workbook(self.excel)["值班交接"]
        header = [c.value for c in sheet[1]]
        rows = [dict(zip(header, r, strict=True)) for r in sheet.iter_rows(min_row=2, values_only=True)]
        self.assertEqual([r["程式提醒"] != "—" for r in rows], [False, False, False, True])  # 只有 A04

    # 產物與紀錄的歸屬
    def test_edited_draft_is_refused(self):
        record, _ = self.run_batch()
        draft = self.store.path(record["run_id"], "draft.md")
        draft.write_bytes(draft.read_bytes().replace("先確認 orders-db".encode(), "不用查".encode()))
        self.assert_refused()

    def test_draft_edited_together_with_its_recorded_hash_is_still_refused(self):
        """連紀錄裡的雜湊都一起改掉，仍要靠審核結果檔核對出草稿被動過。"""
        from triage.runstore import digest

        record, _ = self.run_batch()
        draft = self.store.path(record["run_id"], "draft.md")
        data = draft.read_bytes().replace("先確認 orders-db".encode(), "不用查".encode())
        draft.write_bytes(data)
        saved = json.loads(self.store.path(record["run_id"], "record.json").read_text(encoding="utf-8"))
        saved["draft_hash"] = digest(data)
        self.store.path(record["run_id"], "record.json").write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
        self.assert_refused()

    def test_missing_review_file_is_refused(self):
        record, _ = self.run_batch()
        self.store.path(record["run_id"], "review.json").unlink()
        self.assert_refused()

    def test_damaged_review_file_is_refused_cleanly(self):
        record, _ = self.run_batch()
        path = self.store.path(record["run_id"], "review.json")
        damaged = ["{}", "[]", "不是 JSON", '{"status": "通過", "alerts": "x"}',
                   '{"status": "通過", "alerts": [{"id": "A01"}]}']
        for text in damaged:
            with self.subTest(text):
                path.write_text(text, encoding="utf-8")
                self.assert_refused()

    def test_draft_from_another_run_is_refused(self):
        first, _ = self.run_batch()
        second, _ = self.run_batch(review=good_review("修正"))
        old = self.store.path(first["run_id"], "draft.md").read_bytes()
        self.store.path(second["run_id"], "draft.md").write_bytes(old.replace(b"G1", b"G2"))
        self.assert_refused()

    def test_changed_source_is_refused(self):
        self.run_batch()
        self.assert_refused(source=SOURCE.replace("14:00:50", "14:00:51"))

    def test_record_that_is_not_an_object_is_refused_cleanly(self):
        """record.json 是合法 JSON 但不是物件時，曾丟 AttributeError 而不是拒絕匯出。"""
        record, _ = self.run_batch()
        path = self.store.path(record["run_id"], "record.json")
        for text in ("[]", '"finished"', "123", "null"):
            with self.subTest(text):
                path.write_text(text, encoding="utf-8")
                self.assert_refused()

    def test_damaged_alert_ids_in_the_record_are_refused_cleanly(self):
        """record.json 的 alert_ids 型別不對時，曾丟 TypeError 而不是拒絕匯出。"""
        record, _ = self.run_batch()
        path = self.store.path(record["run_id"], "record.json")
        saved = json.loads(path.read_text(encoding="utf-8"))
        for value in (None, 5, "A01", ["A01", 1], ["A01"]):
            with self.subTest(value):
                path.write_text(json.dumps({**saved, "alert_ids": value}, ensure_ascii=False), encoding="utf-8")
                self.assert_refused()

    def test_output_folder_that_does_not_exist_is_refused_before_asking(self):
        """目的資料夾不存在時，曾在輸入 YES 之後才丟 FileNotFoundError。"""
        self.run_batch()
        asked = []
        missing = self.root / "沒有這個資料夾" / "handoff.xlsx"
        with self.assertRaises(ExportRefused):
            export(self.store, SOURCE, missing, confirm=lambda prompt: asked.append(prompt) or "YES")
        self.assertEqual(asked, [])
        self.assertFalse(missing.parent.exists())  # 不會自動建立資料夾：路徑打錯時不該默默多出資料夾

    def test_damaged_excel_is_refused_and_left_untouched(self):
        self.run_batch()
        self.excel.write_bytes(b"not a workbook")
        with self.assertRaises(ExportRefused):
            self.export()
        self.assertEqual(self.excel.read_bytes(), b"not a workbook")

    def test_single_agent_batch_cannot_export_a_revised_status(self):
        """單一 Agent 只允許「通過／無法審核」；匯出時的重新校驗要用同一組狀態，不能只看三個 Agent 的規則。"""
        record, _ = self.run_batch(review=good_review("修正"))
        path = self.store.path(record["run_id"], "record.json")
        saved = json.loads(path.read_text(encoding="utf-8"))
        saved["mode"] = "single"
        path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
        self.assert_refused()

    def test_latest_record_is_always_an_object_or_none(self):
        """latest_record 標註回傳 dict | None，record.json 是 [] 時卻回傳 list。"""
        record, _ = self.run_batch()
        path = self.store.path(record["run_id"], "record.json")
        for text in ("[]", '"x"', "1"):
            with self.subTest(text):
                path.write_text(text, encoding="utf-8")
                self.assertIsNone(self.store.latest_record())

    def test_formula_like_note_is_written_as_plain_text(self):
        """README：Excel 一律以文字寫入，不執行公式。AI 補充說明以 = 開頭也只能是文字。"""
        notes = notes_for()
        notes["notes"][0]["note"] = '=HYPERLINK("http://example.invalid","點我")'
        self.run_batch(registration=notes)
        self.export()
        cell = load_workbook(self.excel)["值班交接"]["J2"]
        self.assertEqual((cell.value, cell.data_type), ('=HYPERLINK("http://example.invalid","點我")', "s"))

    def test_interrupted_confirmation_cancels_without_writing(self):
        """詢問 YES 時輸入被關閉（EOF）或按 Ctrl+C，曾直接丟 traceback；應視為取消。"""
        self.run_batch()
        for error in (EOFError, KeyboardInterrupt):
            with self.subTest(error.__name__):
                def confirm(prompt, error=error):
                    raise error

                self.assertEqual(export(self.store, SOURCE, self.excel, confirm=confirm), 0)
                self.assertFalse(self.excel.exists())

    def test_failed_save_leaves_the_existing_excel_untouched(self):
        """直接覆寫既有 Excel，存檔中途失敗會弄壞含歷史紀錄的檔案；改為先寫暫存檔再替換。"""
        from unittest import mock

        from openpyxl.workbook.workbook import Workbook

        self.run_batch()
        self.export()
        before = self.excel.read_bytes()
        # 第二批換一個新的告警 ID，才會真的寫入（同樣的 ID 會被去重略過）
        source = SOURCE.replace("A04,", "A05,")
        review = good_review()
        review["alerts"][3]["id"] = "A05"
        review["alerts"][3]["evidence_ids"] = ["A05", "D3"]
        agents, _ = fake_agents(review=review, registration=notes_for(source))
        run_once(agents, source, self.store)

        def broken_save(book, filename):
            Path(filename).write_bytes(b"half written")
            raise OSError("disk full")

        with mock.patch.object(Workbook, "save", broken_save), self.assertRaises(ExportRefused):
            export(self.store, source, self.excel, confirm=lambda prompt: "YES")
        self.assertEqual(self.excel.read_bytes(), before)
        self.assertEqual([p.name for p in self.root.iterdir() if p.is_file() and "handoff" in p.name], [self.excel.name])

    def test_nothing_run_yet(self):
        self.assert_refused()

    def test_new_run_while_waiting_for_confirmation(self):
        self.run_batch()

        def confirm(prompt):
            self.run_batch(review={"status": "無法審核", "alerts": []})
            return "YES"

        with self.assertRaises(ExportRefused):
            export(self.store, SOURCE, self.excel, confirm=confirm)
        self.assertFalse(self.excel.exists())

    def test_log_holds_no_model_text(self):
        self.run_batch()
        log = self.store.log_file.read_text(encoding="utf-8")
        for text in ("先確認 orders-db", "候選分組", "共用基礎設施", "接手時留意"):
            self.assertNotIn(text, log)


if __name__ == "__main__":
    unittest.main()