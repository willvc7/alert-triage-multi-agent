"""審核回覆的解析與校驗。原則：讀不懂、對不上就不放行（fail closed）。

問題代碼只包含原始資料裡的告警 ID 與組號，不夾帶模型回覆內容，可安全寫進執行紀錄。
"""

import json
import re
from collections import Counter

from .source import alerts_needing_warning, dependency_rows, parse_alerts, relates, source_problem

PASSING = ("通過", "修正")
STATUSES = (*PASSING, "無法審核")
# 單一 Agent 沒有候選分組可以「修正」，格式只允許這兩種；回「修正」代表沒照格式，不放行
SINGLE_STATUSES = ("通過", "無法審核")
UNREADABLE = "格式不符"

# 審核 JSON 的 category → 交接草稿顯示的最終分類
CATEGORY_LABELS = {
    "一起查": "建議一起查",
    "分開處理": "建議分開處理",
    "資訊不足": "資訊不足，暫不併入",
}
GROUP_ID = re.compile(r"G[1-9][0-9]?")

# 每種分類對應的查證動作類型；程式依類型、目標與證據編號產生「下一個查證動作」
ACTION_TYPES = {"一起查": "查看共用依賴", "分開處理": "獨立查證", "資訊不足": "補充盤點"}


def _reject_duplicate_keys(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate key")
    return data


def parse_json_object(text: str) -> dict | None:
    """整則回覆必須就是一個 JSON 物件（可包一層程式碼框、不可有重複的鍵）；否則回傳 None。審核與登錄共用。"""
    body = text.strip()
    fenced = re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.*)\r?\n```", body, re.S)
    if fenced:
        body = fenced.group(1)
    try:
        data = json.loads(body, object_pairs_hook=_reject_duplicate_keys)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


parse_review = parse_json_object


def review_status(data: dict | None, allowed: tuple[str, ...] = STATUSES) -> str:
    """回覆的 status；不在允許的值之內就是「格式不符」。單一 Agent 傳入 SINGLE_STATUSES。"""
    status = data.get("status") if data else None
    return status if status in allowed else UNREADABLE


def validate_review(data: dict, source: str) -> list[str]:
    """放行狀態的審核結果必須通過的檢查。回傳問題代碼，空串列代表可放行。"""
    problem = source_problem(source)  # 沒有告警，或告警 ID 像依賴列編號（例如 D01、d1）
    if problem:
        return [problem]
    alerts = {a.id: a for a in parse_alerts(source)}
    deps = dependency_rows(source)
    needs_gap = alerts_needing_warning(source)
    entries = data.get("alerts")
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        return ["bad_alert_list"]

    problems = []
    ids = [e.get("id") for e in entries if isinstance(e.get("id"), str)]
    counts = Counter(ids)
    problems += [f"missing_alert:{i}" for i in alerts if counts[i] == 0]
    problems += [f"duplicate_alert:{i}" for i in alerts if counts[i] > 1]
    if len(ids) != len(entries) or any(i not in alerts for i in ids):
        problems.append("unknown_alert")

    by_id = {e["id"]: e for e in entries if isinstance(e.get("id"), str)}
    groups: dict[str, list[str]] = {}
    for entry in entries:
        alert_id = entry.get("id")
        if not isinstance(alert_id, str) or alert_id not in alerts:
            continue
        category, group = entry.get("category"), entry.get("group")
        if not isinstance(category, str) or category not in CATEGORY_LABELS:
            problems.append(f"bad_category:{alert_id}")
        elif category == "一起查":
            if isinstance(group, str) and GROUP_ID.fullmatch(group):
                groups.setdefault(group, []).append(alert_id)
            else:
                problems.append(f"missing_group:{alert_id}")
        elif group not in (None, ""):
            problems.append(f"unexpected_group:{alert_id}")
        if category == "分開處理" and alert_id in needs_gap:
            # 依賴表查不到或尚未盤點：不能排除關聯，只能是「資訊不足」（或有共用依賴證據時一起查）
            problems.append(f"gap_alert_not_insufficient:{alert_id}")
        problems += _check_action_and_evidence(entry, alerts[alert_id], deps, alerts, by_id)

    for group, members in groups.items():
        if len(members) < 2:
            problems.append(f"single_member_group:{group}")
        if len({alerts[i].env for i in members}) > 1:
            problems.append(f"cross_env_group:{group}")
        elif len(members) >= 2 and not _common_dependency(members, alerts, deps, by_id):
            problems.append(f"group_without_shared_evidence:{group}")

    # 「尚未盤點／查不到」的提醒由程式依依賴表產生（見 draft.build_draft），不要求模型附 warnings
    return problems


def evidence_ids(entry: dict) -> list[str]:
    ids = entry.get("evidence_ids")
    return [i for i in ids if isinstance(i, str)] if isinstance(ids, list) else []


def _check_action_and_evidence(entry: dict, alert, deps: dict, alerts: dict, by_id: dict) -> list[str]:
    """查證動作與證據編號：編號必須存在、同環境且與這筆告警有關；動作類型與目標必須對得上。

    與這筆告警有關＝依賴表中服務或其依賴是這筆告警的服務的列、這筆告警本身，或「一起查」同組的其他告警。
    """
    alert_id = alert.id
    problems = []
    cited = evidence_ids(entry)
    raw = entry.get("evidence_ids")
    if not isinstance(raw, list) or not cited or len(cited) != len(raw):
        return [f"bad_evidence:{alert_id}"]
    for item in cited:
        if item in deps:
            if deps[item].env != alert.env:
                problems.append(f"evidence_cross_env:{alert_id}")
        elif item not in alerts:
            problems.append(f"unknown_evidence:{alert_id}")
        elif alerts[item].env != alert.env:
            problems.append(f"evidence_cross_env:{alert_id}")

    group = entry.get("group") if entry.get("category") == "一起查" else None
    peers = {i for i, e in by_id.items() if group and e.get("category") == "一起查" and e.get("group") == group}
    stray_alert = any(i in alerts and i != alert_id and alerts[i].env == alert.env and i not in peers for i in cited)
    available = {i for i, d in deps.items() if relates(d, alert)}
    irrelevant = any(i in deps and deps[i].env == alert.env and i not in available for i in cited)
    if stray_alert or irrelevant or (available and not available & set(cited)) or (not available and alert_id not in cited):
        problems.append(f"evidence_unrelated:{alert_id}")

    action = entry.get("next_action")
    if not isinstance(action, dict) or not isinstance(action.get("type"), str) or not isinstance(action.get("target"), str):
        return problems + [f"bad_action:{alert_id}"]
    category = entry.get("category")
    if isinstance(category, str) and category in ACTION_TYPES and action["type"] != ACTION_TYPES[category]:
        problems.append(f"action_type_mismatch:{alert_id}")
    targets = {alert.service} | {x for i in cited if i in deps for x in (deps[i].service, deps[i].depends_on) if deps[i].env == alert.env}
    if action["target"] not in targets:
        problems.append(f"action_target_unsupported:{alert_id}")
    return problems


def _common_dependency(members: list[str], alerts: dict, deps: dict, by_id: dict) -> str | None:
    """同一組的每一筆都引用、且與每一筆都有關的依賴表列。回傳列編號，沒有就回傳 None。"""
    shared = set.intersection(*[set(evidence_ids(by_id[m])) for m in members]) & set(deps)
    for item in sorted(shared):
        if all(relates(deps[item], alerts[m]) for m in members):
            return item
    return None