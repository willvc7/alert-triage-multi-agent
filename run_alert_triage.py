"""跑一批模擬告警：研判 → 審核 → 登錄草稿。

    uv run python run_alert_triage.py
"""

from triage.app import run_once
from triage.config import utf8_console
from triage.foundry import foundry_agents

if __name__ == "__main__":
    utf8_console()
    run_once(foundry_agents)