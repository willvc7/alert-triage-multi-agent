"""輸出編碼：主控台以外（導向檔案、管線）時，Windows 預設用系統字碼頁（繁中是 cp950）。"""

import io
import re
import sys
import unittest
from pathlib import Path

from triage.config import ROOT, utf8_console

ENTRY_SCRIPTS = ["run_alert_triage.py", "run_alert_triage_test.py", "export_handoff_excel.py", "call_correlation.py",
                 "setup_agents.py", "eval_cases.py", "eval_compare.py", "eval_injection.py"]


class Utf8Console(unittest.TestCase):
    def test_text_outside_big5_can_be_printed_after_setup(self):
        """12/13 檢查：模型回覆含簡體字或 emoji、輸出又被導向時，曾丟 UnicodeEncodeError，
        把已產生草稿的批次標成出錯而不能匯出。"""
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="cp950")
        original, original_err = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = stream, io.TextIOWrapper(io.BytesIO(), encoding="cp950")
        try:
            with self.assertRaises(UnicodeEncodeError):
                print("这 ✅", flush=True)
            utf8_console()
            print("这 ✅", flush=True)
        finally:
            sys.stdout, sys.stderr = original, original_err
        self.assertIn("这 ✅".encode("utf-8"), raw.getvalue())

    def test_every_entry_script_sets_up_the_console_first(self):
        for name in ENTRY_SCRIPTS:
            with self.subTest(name):
                text = (Path(ROOT) / name).read_text(encoding="utf-8-sig")
                main = text[text.index('if __name__ == "__main__":'):]
                self.assertRegex(main, re.compile(r'if __name__ == "__main__":\s*\n\s+utf8_console\(\)'))


if __name__ == "__main__":
    unittest.main()