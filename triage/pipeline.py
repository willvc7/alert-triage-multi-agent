"""研判 → 審核 → 登錄。只負責流程與放行判斷，不碰檔案系統與雲端 SDK。"""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from . import prompts
from .draft import DraftError, build_draft, parse_notes
from .review import PASSING, SINGLE_STATUSES, STATUSES, parse_review, review_status, validate_review
from .source import source_problem

SOURCE_REFUSED = "原始資料不符"


@dataclass(frozen=True)
class Reply:
    text: str
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    response_id: str | None = None
    tools: list[str] = field(default_factory=list)  # 這次呼叫用到的工具，例如 web_search_call
    raw: dict | None = None  # 完整回應，只存本機
    cleanup: str | None = None  # 雲端的對話與回應是否已刪除：deleted 或 failed:<例外>；離線或舊快取為 None


Ask = Callable[[str, str], Reply]
Save = Callable[[str, str], None]
OnCall = Callable[[dict], None]


def call(ask: Ask, agent: str, message: str, record: dict, on_call: OnCall = lambda entry: None) -> str:
    """呼叫一個 Agent。紀錄只留耗時、狀態、模型與 token；完整往來內容交給 on_call。"""
    print(f"正在呼叫 {agent}…", flush=True)
    step = {"agent": agent, "status": "error"}
    record["steps"].append(step)
    started = time.perf_counter()
    text = raw = None
    try:
        reply = ask(agent, message)
        step.update(model=reply.model, input_tokens=reply.input_tokens, output_tokens=reply.output_tokens,
                    response_id=reply.response_id, tools=reply.tools, cleanup=reply.cleanup)
        raw = reply.raw
        text = reply.text.strip()
        if not text:
            raise RuntimeError(f"{agent} 沒有回傳文字，停止流程。")
        step["status"] = "ok"
        return text
    finally:
        step["seconds"] = round(time.perf_counter() - started, 2)
        on_call({**step, "message": message, "reply": text, "raw": raw})


def run_pipeline(
    ask: Ask,
    source: str,
    record: dict,
    save: Save = lambda name, text: None,
    candidate: str | None = None,
    inject_review: str | None = None,
    on_call: OnCall = lambda entry: None,
) -> dict:
    """回傳 {"candidate", "review", "draft", "rejected_draft"}；draft 只在全部檢查通過時有值。

    candidate、inject_review 只供測試：前者跳過研判 Agent，後者以固定文字取代審核回覆。
    兩者都會記在 record["injected"]，注入過的執行不能匯出。
    """
    result = {"candidate": candidate, "review": None, "draft": None, "rejected_draft": None}
    if _source_refused(source, record):
        return result

    if candidate is None:
        candidate = result["candidate"] = call(ask, "AlertCorrelationAgent", prompts.correlation_message(source), record, on_call)
    else:
        record["injected"] = "candidate"
    save("candidate.md", candidate)

    if inject_review is not None:  # 注入時不呼叫審核 Agent，避免白花一次模型呼叫
        record["injected"], review_text = "review", inject_review
    else:
        review_text = call(ask, "AlertReviewAgent", prompts.review_message(source, candidate), record, on_call)
    return _release(ask, source, record, review_text, result, save, on_call)


def run_single_pipeline(
    ask: Ask,
    source: str,
    record: dict,
    save: Save = lambda name, text: None,
    on_call: OnCall = lambda entry: None,
) -> dict:
    """對照組：單一 Agent 直接產出分流 JSON，之後的程式校驗、登錄與草稿都和三個 Agent 的流程相同。"""
    record["mode"] = "single"
    result = {"candidate": None, "review": None, "draft": None, "rejected_draft": None}
    if _source_refused(source, record):
        return result
    review_text = call(ask, "AlertTriageSingleAgent", prompts.single_message(source), record, on_call)
    return _release(ask, source, record, review_text, result, save, on_call)


def _source_refused(source: str, record: dict) -> bool:
    """原始資料本身不能用（例如沒有告警、告警 ID 像依賴列編號）：不呼叫任何 Agent 就停止。"""
    problem = source_problem(source)
    if problem is None:
        return False
    record["verdict"], record["problems"] = SOURCE_REFUSED, [problem]
    print(f"原始資料不符（{problem}），不呼叫任何 Agent。")
    return True


def _release(ask: Ask, source: str, record: dict, review_text: str, result: dict, save: Save, on_call: OnCall) -> dict:
    """校驗分流 JSON；通過才呼叫登錄 Agent 並由程式產生草稿。"""
    result["review"] = review_text
    save("review.md", review_text)

    review = parse_review(review_text)
    record["verdict"] = review_status(review, SINGLE_STATUSES if record.get("mode") == "single" else STATUSES)
    if record["verdict"] in PASSING:
        record["problems"] = validate_review(review, source)
    if record["verdict"] not in PASSING or record["problems"]:
        reason = f"審核結論是「{record['verdict']}」" if record["verdict"] not in PASSING else "審核結果沒通過程式校驗"
        print(f"{reason}，不放行，略過登錄 Agent。")
        return result
    save("review.json", json.dumps(review, ensure_ascii=False, indent=1))

    reply = call(ask, "AlertRegistrationAgent", prompts.registration_message(source, review), record, on_call)
    try:
        draft = build_draft(review, source, parse_notes(reply, review, source))
    except DraftError as error:
        record["problems"] = [str(error) if str(error).startswith("draft_") else "draft_unreadable"]
        print("登錄 Agent 的補充說明不符規定，不放行。")
        result["rejected_draft"] = reply
        save("draft_rejected.md", reply)
        return result

    result["draft"] = draft
    save("draft.md", draft)
    record["draft_created"] = True
    return result