"""依 docs/eval/compare.json 產生 README 用的三張圖（不呼叫模型）。

    uv run --with matplotlib python docs/charts/make_charts.py

compare.json 由 `uv run python eval_compare.py --score-only` 產生並寫進 docs/eval/，
所以 clone 下來的人不需要本機的回覆快取也能重畫。
"""

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import MaxNLocator  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
DATA = json.loads((ROOT / "docs" / "eval" / "compare.json").read_text(encoding="utf-8"))
ARMS = ("multi", "single")
COLORS = {"multi": "#2563eb", "single": "#ea580c"}
plt.rcParams.update({"font.family": ["Microsoft JhengHei", "sans-serif"], "font.size": 12,
                     "axes.spines.top": False, "axes.spines.right": False})


def bars(ax, labels, values_by_arm, fmt="{:g}", texts_by_arm=None):
    """texts_by_arm 給定時用它當長條上的文字（例如同時標百分比與筆數），否則依 fmt 顯示數值。"""
    width = 0.38
    for n, arm in enumerate(ARMS):
        xs = [i + (n - 0.5) * width for i in range(len(labels))]
        rects = ax.bar(xs, values_by_arm[arm], width, color=COLORS[arm], label=DATA[arm]["label"])
        texts = texts_by_arm[arm] if texts_by_arm else [fmt.format(v) for v in values_by_arm[arm]]
        ax.bar_label(rects, texts, padding=3)
    ax.set_xticks(range(len(labels)), labels)
    ax.grid(axis="y", color="#e5e7eb")
    ax.set_axisbelow(True)


def outcomes():
    """產出草稿（原始／現行規則回放）與分類正確率。"""
    fig, (left, right) = plt.subplots(1, 2, figsize=(12, 5), gridspec_kw={"width_ratios": [1, 1]})
    bars(left, ["產出草稿\n（執行當下的規則）", "產出草稿\n（現行規則回放）"],
         {arm: [DATA[arm]["original_drafts"], DATA[arm]["drafts"]] for arm in ARMS})
    left.set_ylim(0, 23)  # 上方留給圖例，滿分 18 的長條才不會被蓋住
    left.yaxis.set_major_locator(MaxNLocator(integer=True))
    left.set_ylabel("次數（共 18 次）")
    left.legend(frameon=False, loc="upper right", ncols=2)
    left.set_title("草稿產出")

    # 樣本很小（每組約 40–50 筆告警），長條上同時標筆數，避免幾筆之差看起來像明顯差距
    pairs = {arm: [(DATA[arm]["category_hits"], DATA[arm]["expected"]),
                   (DATA[arm]["model_category_hits"], DATA[arm]["model_expected"])] for arm in ARMS}
    rates = {arm: [round(100 * h / t) if t else 0 for h, t in pairs[arm]] for arm in ARMS}
    texts = {arm: [f"{r}%\n({h}/{t})" for r, (h, t) in zip(rates[arm], pairs[arm], strict=True)] for arm in ARMS}
    bars(right, ["放行草稿中", "狀態為通過／修正的回覆\n（含被程式擋下的）"], rates, texts_by_arm=texts)
    right.set_ylim(0, 120)
    right.set_yticks(range(0, 101, 20))
    right.set_title("分類正確率（括號內為筆數）")
    fig.suptitle("同樣 6 個案例 × 3 次，模擬資料；放行草稿的併錯、漏併兩組皆為 0", x=0.02, ha="left")
    fig.tight_layout()
    fig.savefig(HERE / "compare_outcomes.png", dpi=110)


def cost():
    fig, axes = plt.subplots(1, 3, figsize=(12, 4.2))
    for ax, (key, title, fmt) in zip(axes, [("median_calls", "模型呼叫次數", "{:g}"),
                                            ("median_seconds", "模型時間（秒）", "{:g}"),
                                            ("median_tokens", "token", "{:,.0f}")], strict=True):
        bars(ax, [""], {arm: [DATA[arm][key]] for arm in ARMS}, fmt=fmt)
        ax.set_title(f"{title}（每次執行中位數）")
        ax.set_xticks([])
        ax.margins(y=0.2)
    axes[0].legend(frameon=False, loc="upper right")
    fig.tight_layout()
    fig.savefig(HERE / "compare_cost.png", dpi=110)


def per_case():
    keys = list(DATA["multi"]["per_case"])
    fig, ax = plt.subplots(figsize=(12, 4.6))
    bars(ax, keys, {arm: [DATA[arm]["per_case"][k]["drafts"] for k in keys] for arm in ARMS})
    ax.set_ylim(0, 3.8)
    ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    ax.set_ylabel("產出草稿（現行規則回放，共 3 次）")
    ax.legend(frameon=False, loc="upper right", ncols=2)
    ax.set_title("各案例產出草稿次數", loc="left")
    fig.tight_layout()
    fig.savefig(HERE / "compare_per_case.png", dpi=110)


if __name__ == "__main__":
    outcomes()
    cost()
    per_case()
    print("charts written to", HERE)
