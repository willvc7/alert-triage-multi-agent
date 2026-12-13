"""把流程、執行紀錄與雲端連線接起來。"""

from collections.abc import Callable
from contextlib import AbstractContextManager

from .config import ROOT
from .pipeline import SOURCE_REFUSED, Ask, run_pipeline
from .runstore import RunStore, new_record
from .source import SOURCE


def run_once(
    agents: Callable[[], AbstractContextManager[Ask]],
    source: str = SOURCE,
    store: RunStore | None = None,
    inject_review: str | None = None,
) -> dict:
    """執行一批並回傳紀錄。無論成敗都會寫下紀錄。"""
    store = store or RunStore(ROOT)
    record = new_record(source)
    store.start(record)  # 先讓舊批次失效，再呼叫任何 Agent
    try:
        with agents() as ask:
            result = run_pipeline(
                ask, source, record,
                save=lambda name, text: store.save(record, name, text),
                inject_review=inject_review,
                on_call=lambda entry: store.log_call(record, entry),
            )
        for title, key in (("研判結果", "candidate"), ("審核結果", "review"), ("值班交接草稿", "draft")):
            if result[key]:
                print(f"\n【{title}】\n{result[key]}")
    except BaseException as error:
        record["error"] = type(error).__name__
        raise
    finally:
        store.finish(record)
        print(f"\n執行編號 {record['run_id']}，產物在 runs/{record['run_id']}/")
    called = "、".join(step["agent"].removeprefix("Alert").removesuffix("Agent") for step in record["steps"])
    draft = "已產生" if record["draft_created"] else "未產生"
    note = "（審核回覆為注入測試）" if record["injected"] else ""
    if record["verdict"] == SOURCE_REFUSED:
        print(f"{SOURCE_REFUSED}：沒有呼叫任何 Agent，也沒有進行審核｜草稿：{draft}")
    else:
        print(f"審核狀態：{record['verdict']}{note}｜呼叫過的 Agent：{called or '無'}｜草稿：{draft}")
    if record["problems"]:
        print("未通過的檢查：" + "、".join(record["problems"]))
    exportable = record["draft_created"] and not record["injected"]
    print("下一步：uv run python export_handoff_excel.py" if exportable else "這一批不能匯出。")
    return record