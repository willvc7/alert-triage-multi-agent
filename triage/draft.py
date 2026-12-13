"""交接草稿（Markdown 表格）。

核心欄位（分類、組號、查證動作、依據編號、程式提醒）全部由程式依審核 JSON 與原始資料產生；
登錄 Agent 只提供「AI 補充說明」，而且只能附在原始資料裡的告警上。
程式提醒放在獨立欄位，模型寫的補充說明無法冒充它。
"""

import re
from collections import Counter

from .review import CATEGORY_LABELS, evidence_ids, parse_json_object
from .source import alerts_needing_warning, parse_alerts

HEADERS = [
    "告警 ID", "環境", "服務", "最終分類", "調查組別", "下一個查證動作", "依據編號", "審核結論", "程式提醒", "AI 補充說明",
    "登錄狀態",
]
PENDING = "待人工確認"
GAP_NOTE = "依賴表查不到此服務或標示尚未盤點，不能當作已排除關聯。"
NO_GROUP = "—"
NO_NOTE = "—"
NO_REMINDER = "—"
TEXT_COLUMNS = {HEADERS.index("下一個查證動作"), HEADERS.index("程式提醒"), HEADERS.index("AI 補充說明")}
NOTE_COLUMN = HEADERS.index("AI 補充說明")
MAX_NOTE = 80


class DraftError(ValueError):
    pass


def render_action(entry: dict, group_members: list[str], target_env: str, service: str) -> str:
    """查證動作的文字由程式依「動作類型＋目標＋證據編號」產生，不使用模型自由撰寫的句子。"""
    action, evidence = entry["next_action"], "、".join(evidence_ids(entry))
    if action["type"] == "查看共用依賴":
        peers = "、".join(m for m in group_members if m != entry["id"])
        return f"與 {peers} 一起查：先確認 {action['target']} 的狀態（依據 {evidence}）"
    if action["type"] == "獨立查證":
        return f"獨立查看{target_env}環境的 {service}，不與其他環境或其他組併查（依據 {evidence}）"
    return f"先補盤點 {action['target']} 的依賴，再判斷是否併入（依據 {evidence}）"


def parse_notes(text: str, review: dict, source: str) -> dict[str, str]:
    """登錄 Agent 的回覆：{"notes": [{"id": "A01", "note": "…"}]}。每筆告警恰好一則、長度有限。"""
    data = parse_json_object(text)
    items = data.get("notes") if data is not None else None
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        raise DraftError("draft_unreadable")
    known = {a.id for a in parse_alerts(source)}
    ids = [i.get("id") for i in items]
    if not all(isinstance(i, str) for i in ids):
        raise DraftError("draft_notes_ids")
    counts = Counter(ids)
    if any(i not in known for i in ids) or any(c > 1 for c in counts.values()):
        raise DraftError("draft_notes_ids")
    if known - set(counts):
        raise DraftError("draft_notes_missing")
    notes = {}
    for item in items:
        note = item.get("note")
        if not isinstance(note, str) or not note.strip() or len(note.strip()) > MAX_NOTE:
            raise DraftError("draft_note_invalid")
        # 表格分隔符號與程式標記用的【】都換掉，補充說明不能偽裝成表格結構或程式產生的內容
        note = re.sub(r"\s+", " ", note.strip()).replace("|", "／").replace("【", "「").replace("】", "」")
        notes[item["id"]] = note
    return notes


def build_draft(review: dict, source: str, notes: dict[str, str]) -> str:
    alerts = {a.id: a for a in parse_alerts(source)}
    by_id = {e["id"]: e for e in review["alerts"]}
    members: dict[str, list[str]] = {}
    for e in review["alerts"]:
        if e["category"] == "一起查":
            members.setdefault(e["group"], []).append(e["id"])
    needs_gap = alerts_needing_warning(source)
    lines = ["| " + " | ".join(HEADERS) + " |", "|" + "---|" * len(HEADERS)]
    for alert_id in alerts:
        entry, alert = by_id[alert_id], alerts[alert_id]
        group = entry.get("group") or NO_GROUP
        cells = [
            alert.id, alert.env, alert.service, CATEGORY_LABELS[entry["category"]], group,
            render_action(entry, members.get(entry.get("group"), []), alert.env, alert.service),
            "、".join(evidence_ids(entry)), review["status"],
            GAP_NOTE if alert_id in needs_gap else NO_REMINDER, notes.get(alert_id, NO_NOTE), PENDING,
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def parse_draft(text: str) -> list[list[str]]:
    lines = [line.strip() for line in text.splitlines()]
    table = [line.strip("|").split("|") for line in lines if line.startswith("|") and line.endswith("|")]
    table = [
        [cell.strip() if i in TEXT_COLUMNS else cell.strip().strip("*`").strip() for i, cell in enumerate(row)]
        for row in table
    ]
    if len(table) < 3 or table[0] != HEADERS:
        raise DraftError("找不到符合預期的交接表格。")
    if len(table[1]) != len(HEADERS) or not all(re.fullmatch(r":?-{3,}:?", c) for c in table[1]):
        raise DraftError("Markdown 表格分隔列不正確。")
    rows = table[2:]
    if any(len(row) != len(HEADERS) or not all(row) for row in rows):
        raise DraftError("交接表格有空白或多出的欄位。")
    return rows


def check_draft(rows: list[list[str]], review: dict, source: str) -> list[str]:
    """匯出前的再核對：表格必須與審核結果一致（程式產生的表格正常情況下一定相符，檔案被改動時才會不符）。"""
    alerts = {a.id: a for a in parse_alerts(source)}
    expected = parse_draft(build_draft(review, source, {i: NO_NOTE for i in alerts}))
    counts = Counter(row[0] for row in rows)
    problems = [f"draft_missing:{i}" for i in alerts if counts[i] == 0]
    problems += [f"draft_duplicate:{i}" for i in alerts if counts[i] > 1]
    if any(row[0] not in alerts for row in rows):
        problems.append("draft_unknown_alert")
    by_id = {row[0]: row for row in expected}
    core = [i for i in range(len(HEADERS)) if i != NOTE_COLUMN]
    for row in rows:
        want = by_id.get(row[0])
        if want and any(row[i] != want[i] for i in core):
            problems.append(f"draft_differs:{row[0]}")
    return problems