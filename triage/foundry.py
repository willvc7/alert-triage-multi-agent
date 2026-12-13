"""Microsoft Foundry 連線。只有這個模組依賴 Azure SDK。"""

import sys
from collections.abc import Callable
from contextlib import AbstractContextManager, contextmanager

from azure.ai.projects import AIProjectClient
from azure.identity import DefaultAzureCredential

from .config import load_endpoint
from .pipeline import Ask, Reply

TIMEOUT_SECONDS = 180.0
MAX_RETRIES = 2

OpenClient = Callable[[str], AbstractContextManager]


def make_ask(open_client: OpenClient) -> Ask:
    """提供 ask(agent_name, message) -> Reply。每次呼叫都開新的對話，結束後（不論成敗）刪除對話與回應。

    對話與回應含告警內容；完整往來已存在本機的執行資料夾，雲端不需要保留。
    刪除失敗不影響這次的結果，但會記在 Reply.cleanup（進執行紀錄）並提示對話編號，方便手動處理。
    """
    def ask(agent_name: str, message: str) -> Reply:
        with open_client(agent_name) as client:
            conversation = client.conversations.create()
            response = None
            try:
                response = client.responses.create(
                    conversation=conversation.id,
                    input=[{"role": "user", "content": message}],
                )
            finally:
                cleanup = _delete(client, conversation.id, getattr(response, "id", None))
        usage = getattr(response, "usage", None)
        return Reply(
            text=response.output_text or "",
            model=getattr(response, "model", None),
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
            response_id=getattr(response, "id", None),
            tools=[item.type for item in response.output if item.type.endswith("_call")],
            raw=response.model_dump(mode="json", warnings=False),
            cleanup=cleanup,
        )

    return ask


def _delete(client, conversation_id: str, response_id: str | None) -> str:
    """刪除這次的回應與對話；回傳 "deleted" 或 "failed:<例外類別>"，不丟例外。"""
    failures = []
    for kind, delete, object_id in (("response", client.responses.delete, response_id),
                                    ("conversation", client.conversations.delete, conversation_id)):
        if object_id is None:
            continue
        try:
            delete(object_id)
        except Exception as error:
            failures.append(type(error).__name__)
            print(f"警告：無法刪除 Foundry 上的 {kind} {object_id}（{type(error).__name__}），請手動刪除。", file=sys.stderr)
    return f"failed:{failures[0]}" if failures else "deleted"


@contextmanager
def foundry_agents():
    """提供 ask(agent_name, message) -> Reply；每次呼叫都有明確的逾時與重試上限。"""
    with (
        DefaultAzureCredential() as credential,
        AIProjectClient(endpoint=load_endpoint(), credential=credential, allow_preview=True) as project,
    ):
        yield make_ask(lambda agent_name: project.get_openai_client(
            agent_name=agent_name, timeout=TIMEOUT_SECONDS, max_retries=MAX_RETRIES))