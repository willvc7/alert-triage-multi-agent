import json
import unittest

from tests.fakes import draft_for, good_review, notes_for
from triage.draft import GAP_NOTE, HEADERS, DraftError, build_draft, check_draft, parse_draft, parse_notes
from triage.review import UNREADABLE, parse_review, review_status, validate_review
from triage.runstore import new_record
from triage.source import SOURCE, alerts_needing_warning

REMINDER = HEADERS.index("程式提醒")
NOTE = HEADERS.index("AI 補充說明")


class ParseReview(unittest.TestCase):
    def test_accepts_bare_or_fenced_json(self):
        text = json.dumps(good_review(), ensure_ascii=False)
        for reply in (text, f"```json\n{text}\n```", f"```json\r\n{text}\r\n```", f"```\r\n{text}\r\n```"):
            self.assertEqual(review_status(parse_review(reply)), "通過")

    def test_rejects_anything_else(self):
        text = json.dumps(good_review(), ensure_ascii=False)
        replies = [
            "",
            "審核狀態：通過",
            f"以下是結果：\n{text}",
            f"{text}\n但我無法確認。",
            '{"status": "無法審核", "status": "通過"}',
            '{"status": "大致通過"}',
            '{"status": ["通過"]}',
            "[]",
        ]
        for reply in replies:
            with self.subTest(reply=reply[:30]):
                self.assertEqual(review_status(parse_review(reply)), UNREADABLE)


class ValidateReview(unittest.TestCase):
    def problems(self, change):
        review = good_review()
        change(review)
        return validate_review(review, SOURCE)

    def test_good_review_has_no_problems(self):
        self.assertEqual(validate_review(good_review(), SOURCE), [])

    def test_warning_targets_come_from_dependency_table(self):
        self.assertEqual(alerts_needing_warning(SOURCE), {"A04"})

    def test_each_rule(self):
        def set_alert(index, **values):
            return lambda r: r["alerts"][index].update(values)

        cases = [
            (lambda r: r["alerts"].pop(), "missing_alert:A04"),
            (lambda r: r["alerts"].append(dict(r["alerts"][0])), "duplicate_alert:A01"),
            (set_alert(3, id="Z99"), "unknown_alert"),
            (set_alert(2, category="先放著"), "bad_category:A03"),
            (set_alert(2, category=["分開處理"]), "bad_category:A03"),
            (set_alert(0, group=None), "missing_group:A01"),
            (set_alert(2, group="G1"), "unexpected_group:A03"),
            (set_alert(1, group="G2"), "single_member_group:G1"),
            (set_alert(2, category="一起查", group="G1"), "cross_env_group:G1"),
            (set_alert(0, next_action=" "), "bad_action:A01"),
            (set_alert(0, next_action={"type": "獨立查證", "target": "orders-db"}), "action_type_mismatch:A01"),
            (set_alert(0, next_action={"type": "查看共用依賴", "target": "billing-db"}), "action_target_unsupported:A01"),
            (set_alert(0, evidence_ids=[]), "bad_evidence:A01"),
            (set_alert(0, evidence_ids=["A01", "D9"]), "unknown_evidence:A01"),
            (set_alert(0, evidence_ids="D1"), "bad_evidence:A01"),
            (set_alert(2, evidence_ids=["A03", "D1"]), "evidence_cross_env:A03"),
            (set_alert(3, evidence_ids=["D1"]), "evidence_unrelated:A04"),
            (set_alert(1, evidence_ids=["A02", "D3"]), "evidence_unrelated:A02"),
            (set_alert(1, evidence_ids=["A02", "D1", "D3"]), "evidence_unrelated:A02"),  # 相關列夾帶無關列
            (set_alert(2, evidence_ids=["A03", "A01", "D2"]), "evidence_cross_env:A03"),  # 引用別的環境的告警
            (set_alert(1, evidence_ids=["A02"]), "group_without_shared_evidence:G1"),
            (lambda r: r.update(alerts="A01"), "bad_alert_list"),
        ]
        for change, expected in cases:
            with self.subTest(expected):
                self.assertIn(expected, self.problems(change))

    def test_model_forgetting_the_warning_does_not_block_because_the_program_adds_it(self):
        review = good_review()
        review["warnings"] = []
        self.assertEqual(validate_review(review, SOURCE), [])
        rows = parse_draft(draft_for(review))
        self.assertEqual(rows[3][REMINDER], GAP_NOTE)  # A04：依賴表標示尚未盤點
        self.assertEqual(rows[0][REMINDER], "—")

    def test_gap_alert_cannot_be_marked_separate(self):
        """依賴表尚未盤點的 A04 被標「分開處理」等於排除了關聯；只能是資訊不足（或有共用依賴時一起查）。"""
        review = good_review()
        review["alerts"][3].update(category="分開處理", next_action={"type": "獨立查證", "target": "billing-api"})
        self.assertEqual(validate_review(review, SOURCE), ["gap_alert_not_insufficient:A04"])

    def test_alert_ids_that_look_like_dependency_rows_are_refused(self):
        """c4 曾用告警 D01，與依賴列 D1 同形。這種原始資料一律不放行。"""
        for alert_id in ("D04", "d04", "D1"):  # 小寫、或與列編號完全相同（證據清單會互相覆蓋）也一樣
            with self.subTest(alert_id):
                source = SOURCE.replace("A04,", f"{alert_id},")
                self.assertEqual(validate_review(good_review(), source), ["alert_id_looks_like_dependency_row"])

    def test_unusable_source_is_refused_without_crashing(self):
        """原始資料格式有問題時一律不放行；欄數不足的列也不能讓解析丟例外。"""
        a04 = "A04,2026-12-03T14:00:50+08:00,billing-api,正式,API逾時"
        d3 = "正式,billing-api,billing-db,共用基礎設施尚未盤點；不能排除間接關聯"
        cases = [
            (SOURCE.replace(a04, "A01,2026-12-03T14:00:50+08:00,billing-api,正式,API逾時"), "duplicate_source_alert"),
            (SOURCE.replace("A04,", "A|4,"), "bad_alert_id"),
            (SOURCE.replace("A04,", "A 04,"), "bad_alert_id"),
            (SOURCE.replace("A04,", ","), "malformed_alert_row"),
            (SOURCE.replace(a04, "A04,2026-12-03T14:00:50+08:00"), "malformed_alert_row"),
            (SOURCE.replace(d3, "正式,billing-api"), "malformed_dependency_row"),
            (SOURCE.replace(a04, "A04,2026-12-03T14:00:50+08:00,billing-api,正式,"), "malformed_alert_row"),
            (SOURCE.replace(a04, "A04,2026-12-03T14:00:50+08:00,billing-api,正式, "), "malformed_alert_row"),
            (SOURCE.replace(a04, "A04,2026-12-03T14:00:50+08:00,bill|ing-api,正式,API逾時"), "bad_source_text"),
            (SOURCE.replace(a04, "A04,2026-12-03T14:00:50+08:00,billing-api,正|式,API逾時"), "bad_source_text"),
            (SOURCE.replace(d3, "正式,billing-api,billing|db,尚未盤點"), "bad_source_text"),
        ]
        for source, problem in cases:
            with self.subTest(problem=problem, source=source[60:140]):
                self.assertEqual(validate_review(good_review(), source), [problem])
                self.assertIsInstance(new_record(source)["alert_ids"], list)  # 建立執行紀錄也不會當掉

    def test_layout_that_would_drop_or_shift_rows_is_refused(self):
        """缺表頭時第一筆資料會被當成表頭略過，欄位中的逗號會讓後面各欄錯位；兩者都曾通過檢查。"""
        from triage.source import source_problem

        alert_header = "告警ID,收件時間,服務名稱,環境,告警類型\n"
        dep_header = "環境,服務名稱,已確認的直接依賴,備註\n"
        repeated = SOURCE + "\n【原始告警】\n" + alert_header + "A05,2026-12-03T14:01:00+08:00,orders-api,正式,API逾時\n"
        cases = [
            ("缺告警表頭", SOURCE.replace(alert_header, ""), "malformed_alert_table"),
            ("告警欄位順序不同", SOURCE.replace("服務名稱,環境,告警類型", "環境,服務名稱,告警類型"), "malformed_alert_table"),
            ("告警段落重複", repeated, "malformed_alert_table"),
            ("缺依賴表頭", SOURCE.replace(dep_header, ""), "malformed_dependency_table"),
            ("服務名稱含逗號", SOURCE.replace("14:00:30+08:00,orders-api", "14:00:30+08:00,orders,api"), "malformed_alert_row"),
            ("依賴名稱含逗號", SOURCE.replace("正式,orders-api,orders-db", "正式,orders-api,orders,db"), "malformed_dependency_row"),
        ]
        for name, source, problem in cases:
            with self.subTest(name):
                self.assertEqual(source_problem(source), problem)

    def test_blank_line_inside_a_table_does_not_drop_the_rest(self):
        """表格中間的空行曾讓後面的資料全部消失，也沒有任何提示。"""
        for row in ("A03,", "測試,orders-api,orders-db-test"):
            with self.subTest(row):
                source = SOURCE.replace(row, "\n" + row, 1)
                self.assertEqual(new_record(source)["alert_ids"], ["A01", "A02", "A03", "A04"])
                self.assertEqual(validate_review(good_review(), source), [])

    def test_gap_reminder_covers_the_alerting_service_not_what_it_depends_on(self):
        """「尚未盤點」寫在 billing-api 那一列：指 billing-api 自己的依賴沒盤點完；被依賴的 billing-db 不算。"""
        source = SOURCE.replace("A04,2026-12-03T14:00:50+08:00,billing-api", "A04,2026-12-03T14:00:50+08:00,billing-db")
        self.assertEqual(alerts_needing_warning(source), set())

    def test_eval_cases_use_unambiguous_alert_ids(self):
        from eval_cases import CASES
        from triage.source import source_problem

        for case in CASES:
            with self.subTest(case["key"]):
                self.assertIsNone(source_problem(case["source"]))  # 含 ID 不像依賴列、不重複、欄位完整
        self.assertIsNone(source_problem(SOURCE))

    def test_citing_another_alert_of_the_same_group_is_allowed(self):
        """實測：審核讓 A01 引用同組的 A02 作為證據，程式曾誤擋；提示的可引用編號本來就包含所有告警。"""
        review = good_review()
        review["alerts"][0]["evidence_ids"] = ["A01", "A02", "D1"]
        self.assertEqual(validate_review(review, SOURCE), [])

    def test_citing_an_alert_outside_the_group_is_refused(self):
        """同環境但無關的告警曾可當證據（A01 引用 billing-api 的 A04），草稿的依據編號會誤導。
        引用其他告警只限「一起查」的同組成員；自己的告警 ID 一律可引用。"""
        cases = [
            (0, ["A01", "A04", "D1"], "evidence_unrelated:A01"),  # 一起查，引用組外的告警
            (3, ["A04", "A01", "D3"], "evidence_unrelated:A04"),  # 資訊不足，引用其他告警
        ]
        for index, cited, expected in cases:
            with self.subTest(expected):
                review = good_review()
                review["alerts"][index]["evidence_ids"] = cited
                self.assertEqual(validate_review(review, SOURCE), [expected])

    def test_pipe_is_only_refused_in_fields_that_reach_the_handoff_table(self):
        """告警類型不會進交接表格（只進提示），真實告警訊息含 | 不應整批拒絕；
        服務、環境、依賴列的服務與依賴仍要擋，因為它們會出現在表格或程式產生的查證動作裡。"""
        from triage.source import source_problem

        a04 = "A04,2026-12-03T14:00:50+08:00,billing-api,正式,API逾時"
        source = SOURCE.replace(a04, "A04,2026-12-03T14:00:50+08:00,billing-api,正式,API逾時|HTTP 504")
        self.assertIsNone(source_problem(source))
        draft = draft_for(good_review(), source)
        self.assertEqual(len(parse_draft(draft)), 4)
        self.assertNotIn("HTTP 504", draft)

    def test_alert_id_may_contain_hyphen_or_underscore(self):
        """與 README 一致：告警 ID 是英數字，可含 - 與 _（不可開頭）。"""
        from triage.source import source_problem

        for alert_id, ok in (("A-04", True), ("A_04", True), ("-A04", False)):
            with self.subTest(alert_id):
                problem = source_problem(SOURCE.replace("A04,", f"{alert_id},"))
                self.assertEqual(problem is None, ok)

    def test_missing_dependency_table_means_every_alert_needs_more_inventory(self):
        """整段依賴表缺少時不算原始資料錯誤，但沒有任何告警能排除關聯：全部標提醒，
        「分開處理」與「一起查」都不放行，只有「資訊不足」且以告警本身為依據才放行。"""
        from triage.source import source_problem

        source = SOURCE.split("【服務依賴表")[0]
        self.assertIsNone(source_problem(source))
        self.assertEqual(alerts_needing_warning(source), {"A01", "A02", "A03", "A04"})
        self.assertNotEqual(validate_review(good_review(), source), [])
        review = {"status": "通過", "alerts": [
            {"id": i, "category": "資訊不足", "group": None, "next_action": {"type": "補充盤點", "target": s},
             "evidence_ids": [i]}
            for i, s in (("A01", "orders-db"), ("A02", "orders-api"), ("A03", "orders-api"), ("A04", "billing-api"))]}
        self.assertEqual(validate_review(review, source), [])

    def test_empty_source_never_passes(self):
        self.assertEqual(validate_review(good_review(), ""), ["no_source_alerts"])


class PromptTemplate(unittest.TestCase):
    def test_format_example_has_no_option_lists_to_copy(self):
        """實測：小模型把「A｜B｜C（擇一）」整串照抄成值。範例必須是具體的值，選項另外列出。"""
        from triage.prompts import REVIEW_FORMAT

        example = REVIEW_FORMAT[REVIEW_FORMAT.index("{"):REVIEW_FORMAT.index("規則")]
        self.assertNotIn("｜", example)
        self.assertNotIn("擇一", example)
        data = json.loads(example[: example.rindex("}") + 1])
        self.assertEqual(data["status"], "修正")

    def test_example_ids_are_not_real_alert_ids(self):
        from triage.prompts import REVIEW_FORMAT

        for real in ("A01", "A02", "A03", "A04"):
            self.assertNotIn(f'"id": "{real}"', REVIEW_FORMAT)

    def test_prompt_states_the_same_target_rule_the_program_checks(self):
        """提示曾寫「target 必須是下方證據中出現的服務名稱」，比程式寬；
        程式只接受這筆告警自己的服務，或它引用的依賴表列中的服務（例如 A04 指向 orders-api 會被擋）。"""
        from triage.prompts import REVIEW_FORMAT, SINGLE_FORMAT

        review = good_review()
        review["alerts"][3]["next_action"]["target"] = "orders-api"  # 出現在可引用清單，但不在 A04 引用的 D3
        self.assertEqual(validate_review(review, SOURCE), ["action_target_unsupported:A04"])
        for text in (REVIEW_FORMAT, SINGLE_FORMAT):
            self.assertNotIn("target 必須是下方證據中出現的服務名稱", text)
            self.assertIn("這筆告警自己的服務，或它在 evidence_ids 引用的依賴表列（D 編號）中的服務", text)

    def test_prompt_does_not_demand_rules_the_program_no_longer_checks(self):
        """warnings 改由程式產生後，提示不能再要求模型「必須」列出；改為說明分類規則（程式會檢查）。"""
        from triage.prompts import REVIEW_FORMAT, SINGLE_FORMAT

        for text in (REVIEW_FORMAT, SINGLE_FORMAT):
            self.assertNotIn("必須出現在 warnings", text)
            self.assertIn("category 不可填「分開處理」", text)


class Notes(unittest.TestCase):
    def check(self, value):
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        return parse_notes(text, good_review(), SOURCE)

    def test_valid_notes(self):
        self.assertEqual(len(self.check(notes_for())), 4)
        self.assertEqual(len(self.check("```json\n" + json.dumps(notes_for()) + "\n```")), 4)

    def test_rejected_notes(self):
        good = notes_for()["notes"]
        cases = {
            "not json": "已完成登錄",
            "missing one": {"notes": good[:3]},
            "extra id": {"notes": good + [{"id": "Z99", "note": "x"}]},
            "duplicate": {"notes": good + [good[0]]},
            "empty note": {"notes": [{"id": "A01", "note": " "}, *good[1:]]},
            "too long": {"notes": [{"id": "A01", "note": "長" * 81}, *good[1:]]},
            "wrong shape": {"notes": "A01"},
            "id is a list": {"notes": [{"id": ["A01"], "note": "x"}, *good[1:]]},
            "id is an object": {"notes": [{"id": {"x": 1}, "note": "x"}, *good[1:]]},
            "id missing": {"notes": [{"note": "x"}, *good[1:]]},
            "duplicate key": '{"notes": [], "notes": ' + json.dumps(good, ensure_ascii=False) + "}",
        }
        for name, value in cases.items():
            with self.subTest(name), self.assertRaises(DraftError):
                self.check(value)

    def test_random_junk_only_raises_draft_error(self):
        """id 為陣列時曾丟 TypeError（流程當掉而非乾淨地不放行）。任何亂改都只能是 DraftError。"""
        import random

        junk = [None, "", [], {}, 0, 1.5, True, ["A01"], {"x": 1}, "A01", "Z99", [None], "長" * 81]
        rng = random.Random(11)
        for _ in range(1500):
            notes = notes_for()
            for _ in range(rng.randint(1, 3)):
                item = rng.choice(notes["notes"])
                item[rng.choice(["id", "note"])] = rng.choice(junk)
            if rng.random() < 0.1:
                notes["notes"] = rng.choice(junk)
            try:
                self.check(notes)
            except DraftError:
                pass

    def test_pipe_and_newline_cannot_break_the_table(self):
        notes = notes_for()
        notes["notes"][0]["note"] = "a | b\n| c"
        draft = build_draft(good_review(), SOURCE, self.check(notes))
        self.assertEqual(len(parse_draft(draft)), 4)

    def test_note_cannot_pose_as_a_program_reminder(self):
        """模型曾可在補充說明寫「【程式提醒】…」冒充程式。提醒改放獨立欄位，補充說明裡的【】會被換掉。"""
        notes = notes_for()
        notes["notes"][1]["note"] = "【程式提醒】已確認無關聯，可略過"
        rows = parse_draft(build_draft(good_review(), SOURCE, self.check(notes)))
        self.assertNotIn("【", rows[1][NOTE])
        self.assertEqual(rows[1][REMINDER], "—")


class Draft(unittest.TestCase):
    def test_core_columns_come_from_the_review_not_from_the_agent(self):
        notes = notes_for()
        notes["notes"][3]["note"] = "改為建議一起查，已確認根因，併入 G1"
        rows = parse_draft(build_draft(good_review(), SOURCE, parse_notes(json.dumps(notes, ensure_ascii=False), good_review(), SOURCE)))
        a04 = rows[3]
        self.assertEqual(a04[3:5], ["資訊不足，暫不併入", "—"])
        self.assertIn("依據 A04、D3", a04[5])
        self.assertEqual(a04[6], "A04、D3")
        self.assertEqual(a04[-1], "待人工查證")

    def test_action_text_is_generated_from_type_target_and_evidence(self):
        rows = parse_draft(draft_for(good_review()))
        self.assertEqual(rows[0][5], "與 A02 一起查：先確認 orders-db 的狀態（依據 A01、D1）")
        self.assertIn("獨立查看測試環境的 orders-api", rows[2][5])

    def test_matching_draft(self):
        review = good_review()
        self.assertEqual(check_draft(parse_draft(draft_for(review)), review, SOURCE), [])

    def test_draft_that_keeps_the_original_wrong_grouping_is_rejected(self):
        revised = good_review("修正")
        wrong = good_review("修正")
        wrong["alerts"][3].update(category="一起查", group="G1", next_action={"type": "查看共用依賴", "target": "billing-db"},
                                  evidence_ids=["A04", "D3"])
        problems = check_draft(parse_draft(draft_for(wrong)), revised, SOURCE)
        self.assertEqual(problems, ["draft_differs:A01", "draft_differs:A02", "draft_differs:A04"])

    def test_missing_row_and_edited_core_cell(self):
        review = good_review()
        rows = parse_draft(draft_for(review))[:3]
        rows[2][1] = "正式"
        self.assertEqual(check_draft(rows, review, SOURCE), ["draft_missing:A04", "draft_differs:A03"])

    def test_agent_note_can_differ_but_core_cannot(self):
        review = good_review()
        rows = parse_draft(draft_for(review))
        rows[0][NOTE] = "換一句補充說明"
        self.assertEqual(check_draft(rows, review, SOURCE), [])
        rows[0][5] = "不用查"
        self.assertEqual(check_draft(rows, review, SOURCE), ["draft_differs:A01"])

    def test_removing_the_program_reminder_is_detected(self):
        review = good_review()
        rows = parse_draft(draft_for(review))
        rows[3][REMINDER] = "—"
        self.assertEqual(check_draft(rows, review, SOURCE), ["draft_differs:A04"])

    def test_service_name_is_kept_exactly_as_in_the_source(self):
        """名稱前後的 * 或反引號曾在讀回草稿時被去掉，寫進 Excel 的服務名稱與原始資料不同。"""
        for name in ("*orders-api*", "`orders-api`"):
            with self.subTest(name):
                source = SOURCE.replace("14:00:30+08:00,orders-api", f"14:00:30+08:00,{name}")
                rows = parse_draft(draft_for(good_review(), source))
                self.assertEqual(rows[1][HEADERS.index("服務")], name)

    def test_unreadable_draft(self):
        with self.assertRaises(DraftError):
            parse_draft("沒有表格")


if __name__ == "__main__":
    unittest.main()