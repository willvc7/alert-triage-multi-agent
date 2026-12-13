"""本機設定。端點只放在環境變數或 .env，不寫進程式。"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENDPOINT_VAR = "FOUNDRY_PROJECT_ENDPOINT"


def utf8_console() -> None:
    """命令列腳本一開始就呼叫：輸出一律用 UTF-8。

    Windows 把輸出導向檔案或管線時預設用系統字碼頁（繁中是 cp950），模型回覆只要含簡體字或 emoji，
    print 就會丟 UnicodeEncodeError，連已產生草稿的批次都會被標成出錯。
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def load_endpoint(root: Path = ROOT) -> str:
    value = os.environ.get(ENDPOINT_VAR, "").strip()
    env_file = root / ".env"
    if not value and env_file.exists():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            name, _, rest = line.partition("=")
            if name.strip() == ENDPOINT_VAR:
                value = rest.strip().strip("\"'")
    if not value.startswith("https://"):
        raise SystemExit(f"請在 .env 設定 {ENDPOINT_VAR}（格式見 .env.example）。")
    return value