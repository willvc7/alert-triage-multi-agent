"""把最新一次、且完整放行的交接草稿匯出到 Excel。任何一項核對不符就不寫入。"""

import json
import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from zipfile import BadZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from .draft import HEADERS, PENDING, DraftError, check_draft, parse_draft
from .review import PASSING, SINGLE_STATUSES, STATUSES, review_status, validate_review
from .runstore import RunStore, digest

SHEET = "值班交接"
# 草稿欄位之外，匯出時再加兩欄：哪一次執行、工程師何時輸入 YES 同意寫入。
# 「待人工確認」＝尚未有人逐筆確認內容；YES 只代表同意把草稿寫進 Excel。
EXCEL_HEADERS = [*HEADERS, "執行編號", "同意寫入時間"]


class ExportRefused(Exception):
    pass


def check_exportable(store: RunStore, source: str) -> tuple[dict, list[list[str]]]:
    record = store.latest_record()
    if record is None:
        raise ExportRefused("找不到最新一次的執行紀錄。")
    if not isinstance(record.get("run_id"), str):
        raise ExportRefused("執行紀錄格式不正確。")
    # 單一 Agent 只允許「通過／無法審核」：放行與重新校驗都要用這一組狀態
    allowed = SINGLE_STATUSES if record.get("mode") == "single" else STATUSES
    passing = tuple(s for s in PASSING if s in allowed)
    if record.get("state") != "finished" or record.get("error"):
        raise ExportRefused("最新一次執行沒有正常完成。")
    if record.get("verdict") not in passing:
        raise ExportRefused(f"最新一次審核未放行（{record.get('verdict')}）。")
    if record.get("injected"):
        raise ExportRefused("最新一次是注入測試，不能匯出。")
    if record.get("problems") or not record.get("draft_created"):
        raise ExportRefused("最新一次沒有通過檢查的交接草稿。")
    if record.get("source_hash") != digest(source.encode("utf-8")):
        raise ExportRefused("原始資料在草稿產生之後改過。")
    try:
        data = store.path(record["run_id"], "draft.md").read_bytes()
    except OSError:
        raise ExportRefused("找不到這次執行的草稿檔。") from None
    if digest(data) != record.get("draft_hash"):
        raise ExportRefused("草稿檔和這次執行產生的內容不一致。")
    try:
        rows = parse_draft(data.decode("utf-8"))
    except DraftError as error:
        raise ExportRefused(str(error)) from None
    try:
        review = json.loads(store.path(record["run_id"], "review.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ExportRefused("找不到這次執行的審核結果檔。") from None
    # 審核結果檔要重新通過校驗才拿來比對草稿；損壞時在這裡拒絕，不會讓後面的比對當掉
    if not isinstance(review, dict) or review_status(review, allowed) not in passing or validate_review(review, source):
        raise ExportRefused("審核結果檔損壞或不符規定。")
    if check_draft(rows, review, source):
        raise ExportRefused("草稿與審核結果不一致。")
    if sorted(row[0] for row in rows) != sorted(record.get("alert_ids", [])):
        raise ExportRefused("草稿的告警 ID 與這次的原始資料不符。")
    if any(row[-1] != PENDING for row in rows):
        raise ExportRefused("草稿的登錄狀態不是「待人工確認」。")
    return record, rows


def _open_sheet(output: Path):
    """在詢問 YES 之前就確認目的地可用；不自動建立資料夾，路徑打錯時不會默默多出資料夾。"""
    if not output.parent.is_dir():
        raise ExportRefused(f"找不到要寫入的資料夾：{output.parent}。請確認路徑，或用 --output 指定既有資料夾內的檔名。")
    if not output.exists():
        book = Workbook()
        sheet = book.active
        sheet.title = SHEET
        sheet.append(EXCEL_HEADERS)
        sheet.freeze_panes = "A2"
        return book, sheet
    try:
        book = load_workbook(output)
    except (OSError, BadZipFile, InvalidFileException, KeyError, ValueError) as error:  # 檔案損壞或不是 xlsx
        raise ExportRefused(f"既有的 {output.name} 無法讀取（{type(error).__name__}），請改名或移走，或用 --output 指定新的檔名。") from None
    if SHEET not in book.sheetnames or [c.value for c in book[SHEET][1]] != EXCEL_HEADERS:
        raise ExportRefused(
            f"既有的 {output.name} 缺少值班交接工作表，或欄位與現行版本不同（可能是舊版產生的檔案）。"
            "請把該檔改名或移走，或用 --output 指定新的檔名。"
        )
    return book, book[SHEET]


def export(
    store: RunStore, source: str, output: Path, confirm: Callable[[str], str] = input,
    now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
) -> int:
    """回傳新增筆數。依告警 ID 去重；人工確認不分大小寫。"""
    record, rows = check_exportable(store, source)
    book, sheet = _open_sheet(output)
    existing = {row[0] for row in sheet.iter_rows(min_row=2, values_only=True)}
    pending = [row for row in rows if row[0] not in existing]
    if not pending:
        print("沒有新告警：這批的告警 ID 都已在 Excel 中，未寫入。")
        return 0

    print(f"執行編號：{record['run_id']}（審核：{record['verdict']}）")
    print(f"目的：{output.name}")
    for row in pending:
        print(" | ".join(row))
    try:
        answer = confirm("核對以上資料後，輸入 YES 代表同意寫入 Excel（不代表已逐筆確認內容）：")
    except (EOFError, KeyboardInterrupt):  # 輸入被關閉或按 Ctrl+C：視為取消
        answer = ""
        print()
    if answer.strip().upper() != "YES":
        print("已取消，未寫入。")
        return 0

    # 等待確認期間可能又跑了一批，寫入前再核對一次
    current, _ = check_exportable(store, source)
    if current["run_id"] != record["run_id"]:
        raise ExportRefused("確認期間有新的執行，請重新核對。")

    approved_at = now().isoformat(timespec="seconds")
    for row in pending:
        n = sheet.max_row + 1
        for column, value in enumerate([*row, record["run_id"], approved_at], start=1):
            sheet.cell(row=n, column=column, value=value).data_type = "s"
    # 先寫暫存檔再替換：存檔中途失敗時，含歷史紀錄的既有 Excel 不會被寫壞
    temp = output.with_name(output.name + ".tmp")
    try:
        book.save(temp)
        os.replace(temp, output)
    except PermissionError:
        raise ExportRefused("Excel 檔正被開啟，請關閉後重試。") from None
    except OSError as error:
        raise ExportRefused(f"無法寫入 {output}（{type(error).__name__}）。") from None
    finally:
        temp.unlink(missing_ok=True)
    print(f"已新增 {len(pending)} 筆，略過 {len(rows) - len(pending)} 筆既有告警。")
    return len(pending)