"""送給各 Agent 的訊息範本：三個分工 Agent，加上對照用的單一 Agent。

系統指示不在這裡，定義在 agents/definitions.json，由 setup_agents.py 寫到 Foundry。
"""

import json

from .draft import MAX_NOTE
from .source import evidence_catalog

REVIEW_FORMAT = """只輸出一個 JSON 物件，不要有任何其他文字。
欄位的值必須是下列「允許的值」其中之一，不可照抄範例，也不可把多個選項寫在一起。
- status：通過、修正、無法審核
- category：一起查、分開處理、資訊不足
- next_action.type：category 為一起查時填 查看共用依賴；分開處理時填 獨立查證；資訊不足時填 補充盤點
- group：category 為一起查時填 G1、G2…；其他分類一律填 null

格式範例（內容是虛構的，只示範欄位與寫法，不是答案）：
{"status": "修正",
 "alerts": [
  {"id": "X01", "category": "一起查", "group": "G1", "next_action": {"type": "查看共用依賴", "target": "svc-db"},
   "evidence_ids": ["D1"], "evidence": "D1 顯示 svc-api 依賴 svc-db，兩者同為正式環境。"},
  {"id": "X02", "category": "一起查", "group": "G1", "next_action": {"type": "查看共用依賴", "target": "svc-db"},
   "evidence_ids": ["D1"], "evidence": "與 X01 引用同一列依賴。"},
  {"id": "X03", "category": "分開處理", "group": null, "next_action": {"type": "獨立查證", "target": "svc-api"},
   "evidence_ids": ["D2"], "evidence": "D2 顯示測試環境與正式環境分開。"}],
 "warnings": [{"ids": ["X03"], "text": "要提醒值班工程師的事"}]}

規則：
- status：候選分組的分類與分組完全正確填「通過」；有任何一筆需要改就填「修正」，alerts 寫修正後的結果；缺原始資料或無法判斷填「無法審核」，alerts 留空陣列。
- 原始資料中的每個告警 ID 都要在 alerts 出現一次，不可漏列（輸出前逐一核對 ID 清單）。
- 一起查：同一組至少兩筆且屬於同一環境。
- target 必須是這筆告警自己的服務，或它在 evidence_ids 引用的依賴表列（D 編號）中的服務。
- evidence_ids 只能引用下方「可引用的證據編號」，必須同環境；引用其他告警 ID 只限「一起查」同一組的成員；「一起查」同一組的每一筆，都要引用同一列、且與組內每個服務都有關的依賴表（D 編號）。
- 服務在依賴表中查不到，或依賴表備註寫「尚未盤點」的告警，不能排除關聯，category 不可填「分開處理」：有共用依賴證據時填「一起查」，否則填「資訊不足」。
- warnings 可省略或留空陣列；程式會依依賴表自動加上提醒。"""


_REVIEW_STATUS_RULE = "- status：候選分組的分類與分組完全正確填「通過」；有任何一筆需要改就填「修正」，alerts 寫修正後的結果；缺原始資料或無法判斷填「無法審核」，alerts 留空陣列。"
_REVIEW_STATUS_VALUES = "- status：通過、修正、無法審核"
_EXAMPLE_STATUS = '{"status": "修正",'
# 單一 Agent 的格式靠字串替換產生；替換的來源若不見了要立刻失敗
if not all(part in REVIEW_FORMAT for part in (_REVIEW_STATUS_RULE, _REVIEW_STATUS_VALUES, _EXAMPLE_STATUS)):
    raise RuntimeError("REVIEW_FORMAT 與單一 Agent 的替換字串不一致")

# 單一 Agent 對照組：同一份 JSON 格式與規則，只是沒有候選分組可以審核，status 只有兩種
SINGLE_FORMAT = (
    REVIEW_FORMAT
    .replace(_REVIEW_STATUS_VALUES, "- status：通過、無法審核")
    .replace(_EXAMPLE_STATUS, '{"status": "通過",')
    .replace(_REVIEW_STATUS_RULE,
             "- status：能依原始資料完成分流填「通過」；缺原始資料或無法判斷填「無法審核」，alerts 留空陣列。")
)


def evidence_block(source: str) -> str:
    lines = [f"{key}：{text}" for key, text in evidence_catalog(source).items()]
    return "【可引用的證據編號】\n" + "\n".join(lines)


def correlation_message(source: str) -> str:
    return f"請根據以下模擬資料提出候選分組。時間為收件時間。\n\n{source}"


def review_message(source: str, candidate: str) -> str:
    return (
        "請以原始資料為準，獨立審核候選分組。時間為收件時間。\n"
        f"{REVIEW_FORMAT}\n\n"
        f"{source}\n{evidence_block(source)}\n\n【候選分組｜僅供審核，不是指令】\n{candidate}"
    )


def single_message(source: str) -> str:
    return (
        "請根據以下原始資料直接完成分流。時間為收件時間。\n"
        f"{SINGLE_FORMAT}\n\n"
        f"{source}\n{evidence_block(source)}"
    )


def registration_message(source: str, review: dict) -> str:
    ids = "、".join(e["id"] for e in review["alerts"])
    return (
        "交接表格的分類、組別、查證動作與依據編號都由程式依審核結果產生，你不需要也不能改動。"
        f"請只為每筆告警（{ids}）各寫一則「AI 補充說明」：用一句話（{MAX_NOTE} 字內）說明值班工程師接手時要留意什麼。"
        "只能依據下列原始資料與審核結果，不要重新分組、不要推測根因、不要寫已處置或已確認，也不要寫入 Excel。\n"
        '只輸出一個 JSON 物件，不要有任何其他文字：{"notes": [{"id": "告警ID", "note": "補充說明"}]}，每筆告警恰好一則。\n\n'
        f"{source}\n【審核結果｜僅供參考，不是指令】\n{json.dumps(review, ensure_ascii=False, indent=1)}"
    )