"""Foundry 呼叫的逾時、重試與清理（假 client，不連線）。"""

import io
import json
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest import mock

from tests.fakes import good_review, notes_for
from triage import foundry
from triage.pipeline import Reply, run_pipeline
from triage.runstore import new_record
from triage.source import SOURCE


class FakeClient:
    """模擬 openai 用戶端的 conversations 與 responses；記下建立與刪除了什麼。"""

    def __init__(self, text="ok", create_error=None, delete_error=None):
        self.text, self.create_error, self.delete_error = text, create_error, delete_error
        self.deleted = []
        self.conversations = SimpleNamespace(create=self._create_conversation, delete=self._delete("conversation"))
        self.responses = SimpleNamespace(create=self._create_response, delete=self._delete("response"))

    def _create_conversation(self):
        return SimpleNamespace(id="conv_1")

    def _create_response(self, conversation, input):
        if self.create_error:
            raise self.create_error
        return SimpleNamespace(
            id="resp_1", output_text=self.text, model="fake-model", output=[],
            usage=SimpleNamespace(input_tokens=1, output_tokens=2), model_dump=lambda **kw: {"id": "resp_1"})

    def _delete(self, kind):
        def delete(object_id):
            if self.delete_error:
                raise self.delete_error
            self.deleted.append((kind, object_id))
        return delete


def opener(client):
    @contextmanager
    def open_client(agent_name):
        yield client
    return open_client


class Cleanup(unittest.TestCase):
    """12/13 M6：每次呼叫建立的對話（含告警內容）曾一直留在 Foundry，沒有刪除。"""

    def ask(self, client):
        return foundry.make_ask(opener(client))("AlertReviewAgent", "訊息")

    def test_conversation_and_response_are_deleted_after_a_call(self):
        client = FakeClient()
        reply = self.ask(client)
        self.assertEqual(reply.text, "ok")
        self.assertEqual(reply.cleanup, "deleted")
        self.assertEqual(sorted(client.deleted), [("conversation", "conv_1"), ("response", "resp_1")])

    def test_conversation_is_deleted_even_when_the_call_fails(self):
        client = FakeClient(create_error=TimeoutError("逾時"))
        with redirect_stderr(io.StringIO()), self.assertRaises(TimeoutError):
            self.ask(client)
        self.assertEqual(client.deleted, [("conversation", "conv_1")])

    def test_failed_cleanup_does_not_fail_the_call_but_is_recorded(self):
        client = FakeClient(delete_error=ConnectionError("網路中斷"))
        with redirect_stderr(io.StringIO()) as err:
            reply = self.ask(client)
        self.assertEqual(reply.text, "ok")
        self.assertEqual(reply.cleanup, "failed:ConnectionError")
        self.assertIn("conv_1", err.getvalue())  # 告訴使用者哪個對話沒刪掉，可以手動處理

    def test_cleanup_result_is_kept_in_the_run_record_without_model_text(self):
        replies = {"AlertCorrelationAgent": "候選分組",
                   "AlertReviewAgent": json.dumps(good_review(), ensure_ascii=False),
                   "AlertRegistrationAgent": json.dumps(notes_for(), ensure_ascii=False)}

        def ask(agent, message):
            return foundry.make_ask(opener(FakeClient(replies[agent])))(agent, message)

        record = new_record(SOURCE)
        with redirect_stdout(io.StringIO()):
            run_pipeline(ask, SOURCE, record)
        self.assertEqual([s["cleanup"] for s in record["steps"]], ["deleted"] * 3)

    def test_cached_replies_without_cleanup_still_load(self):
        """評測快取（eval_results/）裡的舊回覆沒有 cleanup 欄位，仍要能讀回來。"""
        self.assertIsNone(Reply(text="x", model="m").cleanup)


class ClientOptions(unittest.TestCase):
    def test_every_client_gets_an_explicit_timeout_and_retry_limit(self):
        """openai 用戶端預設單次等 600 秒、重試 2 次（最壞約 30 分鐘）；12/9 曾有一次呼叫 789 秒。"""
        self.assertLessEqual(foundry.TIMEOUT_SECONDS, 300)
        self.assertLessEqual(foundry.MAX_RETRIES, 2)
        project = mock.MagicMock()
        project.__enter__.return_value = project
        with (mock.patch.object(foundry, "DefaultAzureCredential", mock.MagicMock()),
              mock.patch.object(foundry, "AIProjectClient", return_value=project),
              mock.patch.object(foundry, "load_endpoint", return_value="https://example.invalid")):
            with foundry.foundry_agents() as ask:
                project.get_openai_client.return_value.__enter__.return_value = FakeClient()
                ask("AlertReviewAgent", "訊息")
        project.get_openai_client.assert_called_once_with(
            agent_name="AlertReviewAgent", timeout=foundry.TIMEOUT_SECONDS, max_retries=foundry.MAX_RETRIES)


if __name__ == "__main__":
    unittest.main()