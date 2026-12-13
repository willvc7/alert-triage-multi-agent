"""每次執行的產物各放在 runs/<執行編號>/，並以 runs/latest.json 指向最新一次。

最新指標在呼叫任何 Agent 之前就更新，所以之後被擋、出錯、中斷或當機，
先前批次的草稿都會立即失效。
"""

import json
import os
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from .source import parse_alerts


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def new_record(source: str) -> dict:
    """一次執行的紀錄。只記 ID、狀態、雜湊與計數，不記告警內容或模型回覆。"""
    now = datetime.now().astimezone()
    return {
        "run_id": f"{now:%Y%m%d-%H%M%S}-{uuid4().hex[:6]}",
        "started_at": now.isoformat(timespec="seconds"),
        "state": "running",
        "source_hash": digest(source.encode("utf-8")),
        "alert_ids": [a.id for a in parse_alerts(source)],
        "injected": None,
        "steps": [],
        "verdict": None,
        "problems": [],
        "draft_created": False,
        "draft_hash": None,
        "error": None,
    }


def _write_atomic(path: Path, text: str) -> None:
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)


class RunStore:
    def __init__(self, root: Path):
        self.runs = root / "runs"
        self.latest_file = self.runs / "latest.json"
        self.log_file = root / "run_log.jsonl"

    def path(self, run_id: str, name: str = "") -> Path:
        return self.runs / run_id / name

    def start(self, record: dict) -> None:
        self.path(record["run_id"]).mkdir(parents=True)
        self._save_record(record)
        _write_atomic(self.latest_file, json.dumps({"run_id": record["run_id"]}))

    def save(self, record: dict, name: str, text: str) -> None:
        data = (text.rstrip("\n") + "\n").encode("utf-8")
        self.path(record["run_id"], name).write_bytes(data)
        if name == "draft.md":
            record["draft_hash"] = digest(data)

    def log_call(self, record: dict, entry: dict) -> None:
        """每次呼叫的完整往來內容，只存在本機的執行資料夾。"""
        with self.path(record["run_id"], "calls.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def finish(self, record: dict) -> None:
        record["state"] = "finished"
        self._save_record(record)
        with self.log_file.open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")

    def latest_record(self) -> dict | None:
        """最新一次的執行紀錄；找不到、讀不懂或不是 JSON 物件時回傳 None。"""
        try:
            run_id = json.loads(self.latest_file.read_text(encoding="utf-8"))["run_id"]
            record = json.loads(self.path(run_id, "record.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return record if isinstance(record, dict) else None

    def _save_record(self, record: dict) -> None:
        _write_atomic(self.path(record["run_id"], "record.json"), json.dumps(record, ensure_ascii=False, indent=1))