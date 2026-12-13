"""連線檢查：對研判 Agent 送一句問候，確認端點與登入可用。

    uv run python call_correlation.py
"""

from triage.config import utf8_console
from triage.foundry import foundry_agents

if __name__ == "__main__":
    utf8_console()
    with foundry_agents() as ask:
        print(ask("AlertCorrelationAgent", "Hi AlertCorrelationAgent").text)