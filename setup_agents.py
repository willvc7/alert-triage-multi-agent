"""以 agents/definitions.json 為準，檢查並建立 Foundry 上的 Agent。

    uv run python setup_agents.py           只比對、列出差異，不改動 Foundry（預設）
    uv run python setup_agents.py --apply   對有差異或不存在的 Agent 建立新版本

Foundry 會保留舊版本，要回復就把定義檔改回去再 --apply 一次。
"""

import json
import sys

from triage.config import ROOT, utf8_console

DEFINITIONS = ROOT / "agents" / "definitions.json"
FIELDS = ("model", "instructions", "tools")


def load_definitions(path=DEFINITIONS) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))["agents"]


def plan_changes(wanted: dict, live: dict) -> list[tuple[str, str, list[str]]]:
    """回傳 [(名稱, 動作, 不同的欄位)]；動作是 相同、建立、新版本。live 裡沒有的名稱代表 Foundry 上不存在。"""
    plan = []
    for name, spec in wanted.items():
        current = live.get(name)
        if current is None:
            plan.append((name, "建立", list(FIELDS)))
            continue
        changed = [f for f in FIELDS if (current.get(f) or ([] if f == "tools" else None)) != spec[f]]
        plan.append((name, "新版本" if changed else "相同", changed))
    return plan


def fetch_live(project, names) -> dict:
    from azure.core.exceptions import ResourceNotFoundError

    live = {}
    for name in names:
        try:
            agent = project.agents.get(name).as_dict()
        except ResourceNotFoundError:
            continue
        latest = agent["versions"]["latest"]
        live[name] = {**latest["definition"], "version": latest["version"]}
    return live


def main(apply: bool) -> None:
    from azure.ai.projects import AIProjectClient
    from azure.ai.projects.models import PromptAgentDefinition
    from azure.identity import DefaultAzureCredential

    from triage.config import load_endpoint

    wanted = load_definitions()
    with (
        DefaultAzureCredential() as credential,
        AIProjectClient(endpoint=load_endpoint(), credential=credential, allow_preview=True) as project,
    ):
        live = fetch_live(project, wanted)
        plan = plan_changes(wanted, live)
        for name, action, changed in plan:
            version = live.get(name, {}).get("version", "—")
            detail = f"（不同：{'、'.join(changed)}）" if action == "新版本" else ""
            print(f"{name:<24} 目前版本 {version:<3} 模型 {wanted[name]['model']:<14} → {action}{detail}")
        todo = [(name, action) for name, action, _ in plan if action != "相同"]
        if not todo:
            print("\nFoundry 上的 Agent 與定義檔一致。")
            return
        if not apply:
            print(f"\n預覽模式：{len(todo)} 個 Agent 需要變更。確認後加上 --apply 執行。")
            return
        for name, action in todo:
            spec = wanted[name]
            created = project.agents.create_version(
                agent_name=name,
                definition=PromptAgentDefinition(model=spec["model"], instructions=spec["instructions"],
                                                 tools=spec["tools"]),
            )
            print(f"{name}：已{action}，版本 {created.version}")


if __name__ == "__main__":
    utf8_console()
    main(apply="--apply" in sys.argv)