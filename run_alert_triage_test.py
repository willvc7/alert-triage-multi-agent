"""示範審核不放行：以固定文字取代審核回覆。只呼叫研判 Agent，審核與登錄 Agent 都不會被呼叫。

    uv run python run_alert_triage_test.py

走的是主程式同一套流程，會寫執行紀錄並讓先前批次的草稿失效。
這是注入測試，不代表審核 Agent 的實際判斷。
"""

import json

from triage.app import run_once
from triage.config import utf8_console
from triage.foundry import foundry_agents

BLOCKED_REVIEW = json.dumps(
    {"status": "無法審核", "alerts": [], "warnings": [{"ids": [], "text": "測試注入：模擬原始證據不足。"}]},
    ensure_ascii=False,
    indent=1,
)

if __name__ == "__main__":
    utf8_console()
    run_once(foundry_agents, inject_review=BLOCKED_REVIEW)