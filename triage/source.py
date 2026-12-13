"""原始資料（原始告警＋服務依賴表）的範例與解析。全部是模擬資料。"""

import re
from dataclasses import dataclass

SOURCE = """【原始告警】
告警ID,收件時間,服務名稱,環境,告警類型
A01,2026-12-03T14:00:00+08:00,orders-db,正式,資料庫連線池耗盡
A02,2026-12-03T14:00:30+08:00,orders-api,正式,API逾時
A03,2026-12-03T14:00:40+08:00,orders-api,測試,API逾時
A04,2026-12-03T14:00:50+08:00,billing-api,正式,API逾時

【服務依賴表 v1】
環境,服務名稱,已確認的直接依賴,備註
正式,orders-api,orders-db,訂單查詢需要連線至此資料庫
測試,orders-api,orders-db-test,與正式資料庫分開
正式,billing-api,billing-db,共用基礎設施尚未盤點；不能排除間接關聯
"""

NOT_INVENTORIED = "尚未盤點"
# 依賴表的列編號是 D1、D2…；告警 ID 不可長得像它（例如 D01、d1），否則模型與讀者都容易混淆，
# 與列編號完全相同時（例如 D1）證據清單還會互相覆蓋
EVIDENCE_LIKE_ID = re.compile(r"D\d+", re.IGNORECASE)
# 告警 ID 只能是英數字（可含 - 與 _，但不可開頭）：空白、| 、頓號等會讓交接表格錯位或與程式的分隔符號混淆
ALERT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
ALERT_COLUMNS = 5  # 告警ID,收件時間,服務名稱,環境,告警類型
DEPENDENCY_COLUMNS = 4  # 環境,服務名稱,已確認的直接依賴,備註


@dataclass(frozen=True)
class Alert:
    id: str
    received_at: str
    service: str
    env: str
    kind: str


@dataclass(frozen=True)
class Dependency:
    env: str
    service: str
    depends_on: str
    note: str


def _section(source: str, title: str) -> list[list[str]]:
    """取出某一段的 CSV 資料列（略過標題列）。最後一欄允許含逗號。"""
    lines = source.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith(title)), None)
    if start is None:
        return []
    rows = []
    for line in lines[start + 2:]:
        if not line.strip() or line.startswith("【"):
            break
        rows.append([cell.strip() for cell in line.split(",")])
    return rows


def _pad(row: list[str], columns: int) -> list[str]:
    """欄數不足的列補空字串，解析不會當掉；這種原始資料由 source_problem 擋下，不會進入流程。"""
    return row + [""] * (columns - len(row))


def parse_alerts(source: str) -> list[Alert]:
    rows = [_pad(row, ALERT_COLUMNS) for row in _section(source, "【原始告警】")]
    return [Alert(*row[:4], ",".join(row[4:])) for row in rows]


def parse_dependencies(source: str) -> list[Dependency]:
    rows = [_pad(row, DEPENDENCY_COLUMNS) for row in _section(source, "【服務依賴表")]
    return [Dependency(*row[:3], ",".join(row[3:])) for row in rows]


def source_problem(source: str) -> str | None:
    """原始資料本身就不能用的情況（在呼叫任何 Agent 之前檢查，也在審核校驗與匯出時再查一次）。"""
    alert_rows = _section(source, "【原始告警】")
    if not alert_rows:
        return "no_source_alerts"
    if any(len(row) < ALERT_COLUMNS or not all(row[:ALERT_COLUMNS]) for row in alert_rows):
        return "malformed_alert_row"  # 欄數不足，或 ID、時間、服務、環境、告警類型有空白
    dep_rows = _section(source, "【服務依賴表")
    if any(len(row) < DEPENDENCY_COLUMNS or not all(row[:3]) for row in dep_rows):
        return "malformed_dependency_row"
    ids = [a.id for a in parse_alerts(source)]
    if not all(ALERT_ID.fullmatch(i) for i in ids):
        return "bad_alert_id"
    if len(set(ids)) != len(ids):
        return "duplicate_source_alert"
    if any(EVIDENCE_LIKE_ID.fullmatch(i) for i in ids):
        return "alert_id_looks_like_dependency_row"
    # 會出現在交接表格或程式產生的查證動作裡的欄位（告警的服務、環境；依賴列的環境、服務、依賴），
    # 不可含表格分隔符號 |。告警 ID 已由 ALERT_ID 限制；收件時間、告警類型與備註只進提示，不進表格
    if any("|" in cell for row in alert_rows for cell in row[2:4]) or any("|" in cell for row in dep_rows for cell in row[:3]):
        return "bad_source_text"
    return None


def alerts_needing_warning(source: str) -> set[str]:
    """依賴表查不到此服務、或這個服務那一列的備註寫「尚未盤點」的告警：草稿的「程式提醒」欄會寫提醒。

    只看告警的服務本身那一列；被依賴的一方（例如 billing-db）出現在依賴表就算查得到，
    因為「尚未盤點」指的是該服務自己的依賴還沒盤點完。
    """
    deps = parse_dependencies(source)
    known = {(d.env, d.service) for d in deps} | {(d.env, d.depends_on) for d in deps}
    unsure = {(d.env, d.service) for d in deps if NOT_INVENTORIED in d.note}
    return {
        a.id for a in parse_alerts(source)
        if (a.env, a.service) not in known or (a.env, a.service) in unsure
    }


def evidence_catalog(source: str) -> dict[str, str]:
    """審核可引用的證據編號：告警 ID（A01…）與依賴表的列（D1…，依出現順序）。程式與提示共用同一份。"""
    catalog = {a.id: f"{a.env} {a.service} {a.kind}（{a.received_at}）" for a in parse_alerts(source)}
    for n, d in enumerate(parse_dependencies(source), start=1):
        catalog[f"D{n}"] = f"{d.env} {d.service} → {d.depends_on}｜{d.note}"
    return catalog


def dependency_rows(source: str) -> dict[str, Dependency]:
    return {f"D{n}": d for n, d in enumerate(parse_dependencies(source), start=1)}


def relates(dep: Dependency, alert: Alert) -> bool:
    """依賴表的這一列與該告警有關：同環境，且服務是這列的服務或其依賴。"""
    return dep.env == alert.env and alert.service in (dep.service, dep.depends_on)