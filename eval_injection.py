"""「修正」路徑實測：注入刻意分錯的候選分組，看審核是否改正、登錄是否照改正後的結果寫。

    uv run python eval_injection.py              會呼叫 Foundry（審核與登錄 Agent）
    uv run python eval_injection.py --score-only 只重新彙整

候選分組是注入的固定文字（不是研判 Agent 的輸出），審核與登錄為真實呼叫。
"""

import json
import sys

from eval_cases import (CALLS, CASES, OUT, REPEAT, agent_table, category_hits, check_definitions, grouping,
                        model_category_hits, no_saved_results, replay, run_one, stop_if_blocked)
from triage.review import parse_review
from triage.config import utf8_console
from triage.source import SOURCE

RAW = OUT / "injection"
IDS = ["A01", "A02", "A03", "A04"]
EXPECTED = [["A01", "A02"]]
EXPECTED_CATEGORIES = CASES[0]["expected"]  # 與固定案例 c1 相同的原始資料

WRONG_CANDIDATES = {
    "i1": ("把資訊不足的 A04 併入訂單組",
           "建議一起查：A01、A02、A04（皆為正式環境、時間接近）。建議分開處理：A03。"),
    "i2": ("把測試環境的 A03 併入正式組",
           "建議一起查：A01、A02、A03（服務名稱相同、時間接近）。資訊不足，暫不併入：A04。"),
    "i3": ("把有依賴關係的 A01、A02 拆開",
           "建議分開處理：A01、A02、A03（告警類型或環境不同）。資訊不足，暫不併入：A04。"),
}


def collect():
    from triage.foundry import foundry_agents

    check_definitions(CALLS)
    RAW.mkdir(parents=True, exist_ok=True)
    blocked = 0
    with foundry_agents() as ask:
        for key, (_, candidate) in WRONG_CANDIDATES.items():
            for n in range(1, REPEAT + 1):
                blocked += run_one(ask, RAW / f"{key}_{n}.json", SOURCE, candidate=candidate)
                stop_if_blocked(blocked)


def score():
    if no_saved_results(RAW, "注入測試"):
        return
    lines = ["# 「修正」路徑實測（注入錯誤的候選分組；以現行規則回放）", "",
             "| 注入的錯誤 | 執行 | 審核回「修正」 | 產出草稿（執行當下的規則） | 草稿分組正確 | 草稿分類全對 | 審核分類全對（通過／修正的回覆，含被擋下） |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    blocked = []
    for key, (title, _) in WRONG_CANDIDATES.items():
        count = revised = drafted = original = correct = all_right = model_right = 0
        for path in sorted(RAW.glob(f"{key}_*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            result = replay(data, SOURCE)
            count += 1
            revised += data["record"]["verdict"] == "修正"
            original += result["original_draft"]
            if result["categories"] is not None:
                model_right += model_category_hits(result["categories"], EXPECTED_CATEGORIES) == len(IDS)
            if not result["draft"]:
                blocked.append(f"{path.stem}（{result['reason']}）")
                continue
            drafted += 1
            correct += grouping(result["outcome"], IDS) == EXPECTED
            all_right += category_hits(result["outcome"], EXPECTED_CATEGORIES) == len(IDS)
        lines.append(f"| {title} | {count} | {revised} | {drafted}（{original}） | {correct} | {all_right} | {model_right} |")
    lines += ["", f"未產出草稿：{'；'.join(blocked) or '無'}", "", *agent_table([key + "_" for key in WRONG_CANDIDATES])]
    OUT.mkdir(exist_ok=True)
    (OUT / "injection.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n" + "\n".join(lines))


def show(name):
    """並排印出一次執行的注入候選、審核修正後的分流與交接草稿（只讀已存的結果）。"""
    data = json.loads((RAW / f"{name}.json").read_text(encoding="utf-8"))
    title, candidate = WRONG_CANDIDATES[name.split("_")[0]]
    review = parse_review(data["review"])
    print(f"【注入的錯誤】{title}\n{candidate}\n")
    print(f"【審核結果】狀態：{data['record']['verdict']}")
    for entry in review["alerts"]:
        action = entry.get("next_action") or {}
        print(f"  {entry['id']}  {entry['category']}  {entry.get('group') or '—'}  動作：{action.get('type')}→{action.get('target')}"
              f"  證據：{'、'.join(entry.get('evidence_ids') or [])}")
    print("\n【交接草稿（核心欄位由程式依審核結果產生）】")
    print(data["draft"])


if __name__ == "__main__":
    utf8_console()
    if "--show" in sys.argv:
        show(sys.argv[sys.argv.index("--show") + 1])
        raise SystemExit
    if "--score-only" not in sys.argv:
        collect()
    score()