"""把最新一次放行的交接草稿匯出到 Excel，需要人工輸入 YES（不分大小寫）。

    uv run python export_handoff_excel.py                       寫入 alert_handoff_test.xlsx
    uv run python export_handoff_excel.py --output 其他檔名.xlsx  寫入指定的檔案
"""

import argparse
from pathlib import Path

from triage.config import ROOT, utf8_console
from triage.export import ExportRefused, export
from triage.runstore import RunStore
from triage.source import SOURCE

OUTPUT = ROOT / "alert_handoff_test.xlsx"

if __name__ == "__main__":
    utf8_console()
    parser = argparse.ArgumentParser(description="匯出最新一次放行的交接草稿")
    parser.add_argument("--output", type=Path, default=OUTPUT, help="Excel 檔路徑（預設 alert_handoff_test.xlsx）")
    args = parser.parse_args()
    try:
        export(RunStore(ROOT), SOURCE, args.output)
    except ExportRefused as reason:
        raise SystemExit(f"拒絕匯出：{reason}") from None