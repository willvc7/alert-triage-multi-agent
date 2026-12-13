"""離線測試用的假 Agent 與範例資料，不呼叫任何雲端服務。"""

import json
from contextlib import contextmanager

from triage.draft import build_draft
from triage.pipeline import Reply
from triage.source import SOURCE, parse_alerts


def good_review(status="通過"):
    def entry(alert_id, category, group, action, target, evidence):
        return {"id": alert_id, "category": category, "group": group,
                "next_action": {"type": action, "target": target}, "evidence_ids": evidence, "evidence": "依賴表"}

    return {
        "status": status,
        "alerts": [
            entry("A01", "一起查", "G1", "查看共用依賴", "orders-db", ["A01", "D1"]),
            entry("A02", "一起查", "G1", "查看共用依賴", "orders-db", ["A02", "D1"]),
            entry("A03", "分開處理", None, "獨立查證", "orders-api", ["A03", "D2"]),
            entry("A04", "資訊不足", None, "補充盤點", "billing-api", ["A04", "D3"]),
        ],
        "warnings": [{"ids": ["A04"], "text": "共用基礎設施尚未盤點"}],
    }


def notes_for(source=SOURCE, text="接手時留意告警時間"):
    return {"notes": [{"id": a.id, "note": f"{text} {a.id}"} for a in parse_alerts(source)]}


def draft_for(review, source=SOURCE):
    return build_draft(review, source, {n["id"]: n["note"] for n in notes_for(source)["notes"]})


def fake_agents(review=None, registration=None, error_at=None, error=RuntimeError):
    """回傳 (agents 工廠, 呼叫過的 Agent 名稱)。review、registration 可給 dict 或原始字串。"""
    review = good_review() if review is None else review
    registration = notes_for() if registration is None else registration
    calls = []

    def text(value):
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)

    def ask(name, message):
        calls.append(name)
        if name == error_at:
            raise error("模擬呼叫失敗")
        if name == "AlertCorrelationAgent":
            return Reply("候選分組", model="fake")
        if name == "AlertReviewAgent":
            return Reply(text(review))
        return Reply(text(registration))

    @contextmanager
    def agents():
        yield ask

    return agents, calls