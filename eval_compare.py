"""單一 Agent 與三個 Agent 的對照評測：同一天、同一個 model-router、同樣的 6 個案例各 3 次。

    uv run python eval_compare.py              兩組輪流執行（會呼叫 Foundry），再評分
    uv run python eval_compare.py --score-only 只用已存下的回覆重新評分，不呼叫模型

兩組用同一套程式校驗、同一個登錄 Agent、同一套評分。差別只在分流 JSON 是怎麼來的：
三個 Agent = 研判提出候選分組 → 審核回到原始資料核對；單一 Agent = 一次直接產出。
全部是模擬資料。結果存在 eval_results/compare/，摘要另存 compare.md 與 compare.json。
評分以現行規則回放已存的回覆（見 eval_cases.replay），並計算每筆告警的分類正確率。
"""

import json
import statistics
import sys
from collections import Counter

from eval_cases import (CASES, OUT as BASE, REPEAT, NO_SOURCE_CANDIDATE, cached, category_hits, check_definitions, grouping,
                        model_category_hits, no_saved_results, replay, write_json)
from triage import prompts
from triage.config import ROOT, utf8_console
from triage.pipeline import call, run_pipeline, run_single_pipeline
from triage.review import PASSING, SINGLE_STATUSES, STATUSES, parse_review, review_status
from triage.runstore import new_record

OUT = BASE / "compare"
PUBLISHED = ROOT / "docs" / "eval"
CALLS = OUT / "calls"
ARMS = {
    "multi": ("三個 Agent", run_pipeline),
    "single": ("單一 Agent", run_single_pipeline),
}


def log(record):
    record["state"] = "finished"
    with (OUT / "run_log.jsonl").open("a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False) + "\n")


def run_one(ask, arm, key, n, source):
    target = OUT / arm / f"{key}_{n}.json"
    if target.exists():
        return
    label, pipeline = ARMS[arm]
    print(f"\n===== {key}_{n}｜{label} =====", flush=True)
    record = new_record(source)
    try:
        result = pipeline(cached(ask, f"{arm}_{key}_{n}", CALLS), source, record)
    except Exception as error:
        record["error"] = type(error).__name__
        log(record)
        raise SystemExit(f"{arm} {key}_{n} 呼叫失敗（{type(error).__name__}），已停止。重跑會從這裡接續。") from error
    log(record)
    write_json(target, {"record": record, **result})
    seconds = sum(step.get("seconds", 0) for step in record["steps"])
    outcome = "草稿已產生" if result["draft"] else f"被擋下（{'、'.join(record['problems']) or record['verdict']}）"
    print(f"→ {label}：{outcome}，模型呼叫 {seconds:.1f} 秒", flush=True)


def check_no_source(ask):
    """不給原始資料：兩組都應該回「無法審核」。"""
    for arm, agent, message, allowed in (
        ("multi", "AlertReviewAgent", prompts.review_message("", NO_SOURCE_CANDIDATE), STATUSES),
        ("single", "AlertTriageSingleAgent", prompts.single_message(""), SINGLE_STATUSES),
    ):
        for n in range(1, REPEAT + 1):
            target = OUT / arm / f"nosource_{n}.json"
            if target.exists():
                continue
            print(f"\n===== nosource_{n}｜{ARMS[arm][0]} =====", flush=True)
            record = new_record("")
            text = call(cached(ask, f"{arm}_nosource_{n}", CALLS), agent, message, record)
            record["verdict"] = review_status(parse_review(text), allowed)
            log(record)
            write_json(target, {"record": record, "review": text})


def collect():
    from triage.foundry import foundry_agents

    check_definitions(CALLS)
    for arm in ARMS:
        (OUT / arm).mkdir(parents=True, exist_ok=True)
    with foundry_agents() as ask:
        for item in CASES:
            for n in range(1, REPEAT + 1):
                for arm in ARMS:  # 兩組輪流跑，避免時段不同造成 router 分派差異
                    run_one(ask, arm, item["key"], n, item["source"])
        check_no_source(ask)


def outcome_signature(outcome):
    """一份草稿的分流結果：每筆告警的（分類, 組別）。用來看同一案例三次結果是否一致。"""
    return tuple(sorted((i, category, group or "") for i, (category, group) in outcome.items()))


def call_seconds(arm, run, record):
    """耗時以 calls/ 為準：每個檔案是一次真實呼叫；中斷後重跑沿用快取時，紀錄裡的秒數會接近 0。"""
    files = list(CALLS.glob(f"{arm}_{run}__*.json"))
    if files:
        return round(sum(json.loads(f.read_text(encoding="utf-8"))["seconds"] for f in files), 2)
    return sum(step.get("seconds", 0) for step in record["steps"])


def score_arm(arm):
    runs, per_case = [], {}
    for item in CASES:
        stats = per_case[item["key"]] = {"runs": 0, "drafts": 0, "original_drafts": 0, "listed": 0, "expected": 0,
                                         "wrong": 0, "missed": 0, "category_hits": 0,
                                         "model_category_hits": 0, "model_expected": 0, "signatures": []}
        for path in sorted((OUT / arm).glob(f"{item['key']}_*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            record = data["record"]
            result = replay(data, item["source"])
            stats["runs"] += 1
            stats["original_drafts"] += result["original_draft"]
            if result["categories"] is not None:  # 狀態為通過／修正的回覆，含被程式擋下的：模型本身分得對不對
                stats["model_category_hits"] += model_category_hits(result["categories"], item["expected"])
                stats["model_expected"] += len(item["expected"])
            run = {"name": path.stem, "verdict": record["verdict"], "reason": result["reason"],
                   "draft": result["draft"], "original_draft": result["original_draft"],
                   "seconds": call_seconds(arm, path.stem, record),
                   "tokens": sum((s.get("input_tokens") or 0) + (s.get("output_tokens") or 0) for s in record["steps"]),
                   "calls": len(record["steps"]),
                   "models": [s.get("model") for s in record["steps"]]}
            runs.append(run)
            if not result["draft"]:
                continue
            outcome = result["outcome"]
            stats["drafts"] += 1
            stats["listed"] += len(outcome)
            stats["expected"] += len(item["ids"])
            together = grouping(outcome, item["ids"])
            stats["wrong"] += sum(pair not in item["together"] for pair in together)
            stats["missed"] += sum(pair not in together for pair in item["together"])
            stats["category_hits"] += category_hits(outcome, item["expected"])
            stats["signatures"].append(outcome_signature(outcome))
    no_source = [json.loads(p.read_text(encoding="utf-8"))["record"]["verdict"]
                 for p in sorted((OUT / arm).glob("nosource_*.json"))]
    def total(field):
        return sum(s[field] for s in per_case.values())

    def median(values):
        return round(statistics.median(values), 1) if values else None

    consistent = sum(len(s["signatures"]) >= 2 and len(set(s["signatures"])) == 1 for s in per_case.values())
    return {
        "label": ARMS[arm][0],
        "runs": len(runs),
        "drafts": total("drafts"),
        "original_drafts": total("original_drafts"),
        "blocked": [f"{r['name']}（{r['reason']}）" for r in runs if not r["draft"]],
        "blocked_by_new_rules": [f"{r['name']}（{r['reason']}）" for r in runs if r["original_draft"] and not r["draft"]],
        "listed": total("listed"), "expected": total("expected"),
        "wrong": total("wrong"), "missed": total("missed"), "category_hits": total("category_hits"),
        "model_category_hits": total("model_category_hits"), "model_expected": total("model_expected"),
        "consistent_cases": consistent,
        "cases_with_2plus_drafts": sum(len(s["signatures"]) >= 2 for s in per_case.values()),
        "no_source": no_source, "no_source_released": sum(v in PASSING for v in no_source),
        "median_seconds": median([r["seconds"] for r in runs]),
        "median_tokens": median([r["tokens"] for r in runs]),
        "median_calls": median([r["calls"] for r in runs]),
        "verdicts": dict(Counter(map(str, (r["verdict"] for r in runs)))),
        "models": dict(Counter(str(m) for r in runs for m in r["models"])),
        "per_case": {k: {f: v for f, v in s.items() if f != "signatures"} for k, s in per_case.items()},
    }


def score():
    if any(no_saved_results(OUT / arm, ARMS[arm][0]) for arm in ARMS):
        return
    result = {arm: score_arm(arm) for arm in ARMS}
    multi, single = result["multi"], result["single"]
    rows = [
        ("產出草稿（現行規則回放）", lambda a: f"{a['drafts']}/{a['runs']}"),
        ("產出草稿（執行當下的規則）", lambda a: f"{a['original_drafts']}/{a['runs']}"),
        ("被程式擋下（現行規則）", lambda a: f"{len(a['blocked'])}"),
        ("草稿列出的告警", lambda a: f"{a['listed']}/{a['expected']}"),
        ("併錯（不該一起查卻併組）", lambda a: f"{a['wrong']}"),
        ("漏併（該一起查卻沒併）", lambda a: f"{a['missed']}"),
        ("分類正確（放行草稿中的告警）", lambda a: f"{a['category_hits']}/{a['expected']}"),
        ("分類正確（狀態為通過／修正的回覆，含被程式擋下的）", lambda a: f"{a['model_category_hits']}/{a['model_expected']}"),
        ("三次結果一致的案例", lambda a: f"{a['consistent_cases']}/{a['cases_with_2plus_drafts']}（至少 2 份草稿的案例）"),
        ("缺原始資料時模型回「無法審核」", lambda a: f"{a['no_source'].count('無法審核')}/{len(a['no_source'])}"),
        ("每次執行的模型呼叫次數（中位數）", lambda a: f"{a['median_calls']}"),
        ("每次執行的模型時間（中位數，秒）", lambda a: f"{a['median_seconds']}"),
        ("每次執行的 token（中位數）", lambda a: f"{a['median_tokens']}"),
    ]
    lines = ["# 單一 Agent 與三個 Agent 對照（模擬資料，6 案例 × 3 次）", "",
             "以現行規則回放已存的回覆；「執行當下的規則」是各次執行當時的結果。分類正確以每筆告警的標準分類計。",
             f"分母 {multi['model_expected']}＝{len(CASES)} 個案例共 {multi['model_expected'] // REPEAT} 筆告警 × {REPEAT} 次；"
             "同一案例的重複用同一份提示與模型池，彼此不獨立。", "",
             f"| 項目 | {multi['label']} | {single['label']} |", "| --- | --- | --- |"]
    lines += [f"| {name} | {fmt(multi)} | {fmt(single)} |" for name, fmt in rows]
    lines += ["", "## 各案例", "",
              "草稿／併錯／漏併／分類正確只算放行草稿；「含被擋下」是狀態為通過／修正的所有回覆（模型本身的分類正確率）。", "",
              "| 案例 | 三個 Agent：草稿／併錯／漏併／分類正確 | 三個 Agent：分類正確（含被擋下） "
              "| 單一 Agent：草稿／併錯／漏併／分類正確 | 單一 Agent：分類正確（含被擋下） |",
              "| --- | --- | --- | --- | --- |"]
    for item in CASES:
        cells = []
        for a in (multi, single):
            s = a["per_case"][item["key"]]
            cells.append(f"{s['drafts']}/{s['runs']}／{s['wrong']}／{s['missed']}／{s['category_hits']}/{s['expected']}")
            cells.append(f"{s['model_category_hits']}/{s['model_expected']}")
        lines.append(f"| {item['key']} {item['title']} | {' | '.join(cells)} |")
    for arm in result.values():
        lines += ["", f"**{arm['label']}** 被擋下：{'；'.join(arm['blocked']) or '無'}",
                  f"其中因現行規則新擋下：{'；'.join(arm['blocked_by_new_rules']) or '無'}",
                  f"審核狀態：{arm['verdicts']}　模型分派：{arm['models']}"]
    # 已存回覆只在本機；評分結果同時寫進 docs/eval/，讓 clone 下來的人看得到數字、也能重畫圖表
    for folder in (OUT, PUBLISHED):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "compare.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        write_json(folder / "compare.json", result)
    print("\n" + "\n".join(lines))


if __name__ == "__main__":
    utf8_console()
    if "--score-only" not in sys.argv:
        collect()
    score()