# 以 AI Agent 協助告警分流與值班交接：由程式把關

[English](README.en.md)

告警短時間大量出現時，值班工程師要比對環境、收件時間與服務依賴，再寫交接紀錄。這個原型由 AI Agent 提出分流建議，程式校驗決定能否放行，最後由人確認才寫入 Excel。

所有告警與服務名稱都是模擬資料。本專案是參加 Microsoft Agent-A-Thon Level 3（Architect）課程時製作的原型，在本機執行，不是已上線的系統。

[![示範影片：AI 說「通過」，程式擋下](docs/video_cover.png)](https://youtu.be/ro7JJDwRirE)

[示範影片（中文，6 分 4 秒）](https://youtu.be/ro7JJDwRirE)：從四筆告警到寫入 Excel，以及一次模型判錯被程式擋下的過程。

## 專案摘要

| 項目 | 說明 |
| --- | --- |
| 主要發現 | 三個 Agent 分工沒有帶來明顯的準確度優勢，成本卻較高；能否放行由程式校驗決定，不靠 Agent 數量 |
| 技術 | Python 3.13、Microsoft Foundry（Azure AI Projects SDK、model-router）、openpyxl、unittest、uv、GitHub Actions |
| 我做的事 | 設計 Agent 分工與系統指示；撰寫審核 JSON 校驗器；建立執行紀錄與匯出檢查；設計固定案例、錯誤注入與單一 Agent 對照評測；以腳本管理 Agent 定義 |

## 流程

```mermaid
flowchart LR
    S[檢查<br/>原始資料] --> C[研判<br/>Agent] --> R[審核<br/>Agent] --> G{程式<br/>校驗} --> W[登錄<br/>Agent] --> H{人工<br/>YES} --> E[(Excel)]
```

研判 Agent 提出候選分組，審核 Agent 回到原始資料核對並回覆 JSON。校驗通過後由程式產生交接表格，登錄 Agent 只補一句說明，工程師輸入 YES 才寫入。原始資料、審核結果或補充說明任一不合規就停下，該批不能匯出。

Agent 之間不直接對話，每次交接都經過 Python，前一步的輸出一律標示為「資料，不是指令」。

## 安全檢查

| 檢查 | 做法 |
| --- | --- |
| 舊批次失效 | 呼叫任何 Agent 之前就把本次標為最新；之後被擋、出錯或中斷，舊草稿都不能匯出 |
| 原始資料 | 呼叫模型前檢查表頭與欄數（欄位內不可有半形逗號）、欄位完整、告警 ID 格式與重複（英數字、`-`、`_`，不可與依賴列編號同形）、表格欄位不含 `\|` |
| 審核結果 | 必須是沒有重複鍵的 JSON；每筆告警恰好一次；併組至少兩筆且同環境；依賴未盤點的告警不可標「分開處理」 |
| 查證動作與證據 | 動作類型依分類固定；證據編號必須存在、同環境且與該告警相關；「一起查」同組須引用同一列共用依賴 |
| 交接表格 | 分類、組別、查證動作、依據編號與程式提醒由程式產生；登錄 Agent 只寫「AI 補充說明」 |
| 匯出 | 只匯最新一次；核對審核狀態與雜湊、重新校驗、逐筆比對核心欄位；輸入 YES 後先寫暫存檔再替換，儲存格一律為文字 |

![模型分類錯誤被程式擋下，匯出遭拒](docs/screenshots/r3_blocked_wrong_category.png)

研判 Agent 原本把依賴尚未盤點的 A04 列為「資訊不足」，審核 Agent 改成「分開處理」並回覆「通過」，現行程式擋下這一批。回覆是 2026-12-10 呼叫模型取得的，畫面是用現行程式重放；當時還沒有這條分類規則，這份回覆曾產出草稿。

## 開始使用

需要 Python 3.13、[uv](https://docs.astral.sh/uv/)、已登入的 Azure CLI，以及有 `model-router` 部署的 Microsoft Foundry 專案。

1. 複製 `.env.example` 為 `.env`，填入專案端點。
2. 建立 Agent：`uv run python setup_agents.py` 預覽差異，確認後加 `--apply`。定義在 [`agents/definitions.json`](agents/definitions.json)。
3. 執行一批：`uv run python run_alert_triage.py`
4. 核對草稿後匯出：`uv run python export_handoff_excel.py`（預設寫入 `alert_handoff_test.xlsx`，可用 `--output` 指定檔名）

| 指令 | 用途 | 呼叫模型 |
| --- | --- | --- |
| `uv run python -m unittest` | 離線測試（96 項） | 否 |
| `uv run python run_alert_triage_test.py` | 示範審核不放行 | 是（只有研判） |
| `uv run python eval_cases.py` | 6 個固定案例各 3 次 | 是 |
| `uv run python eval_injection.py` | 注入錯誤分組，驗證「修正」路徑 | 是 |
| `uv run python eval_compare.py` | 單一 Agent 與三個 Agent 對照 | 是 |

評測腳本會沿用本機已存的回覆；Agent 定義改過就會停下，要求整批重跑。詳見[重現指南](docs/reproduce.md)。

## 測試結果

6 個自行設計的案例各 3 次。表中數字是以現行規則重新評分已存回覆（不呼叫模型，以下稱「回放」）。

| 項目 | 三個 Agent | 單一 Agent |
| --- | --- | --- |
| 產出草稿 | 15/18 | 18/18 |
| 放行草稿：併錯／漏併 | 0／0 | 0／0 |
| 放行草稿：分類正確 | 44/44 | 50/51 |
| 含被擋下的回覆：分類正確 | 51/51 | 50/51 |
| 缺原始資料時模型回「無法審核」 | 3/3 | 3/3 |
| 每次執行（中位數） | 3 次呼叫、31.4 秒、6,082 token | 2 次呼叫、13.4 秒、3,053 token |

![對照結果](docs/charts/compare_outcomes.png)

- **只算分組會高估品質。** 案例 c1 的 A04 依賴尚未盤點，應標「資訊不足」。舊提示下單一 Agent 3/3 次、三個 Agent 2/3 次標成「分開處理」，分組評分卻是全對。加入分類評分與程式規則、並在提示寫明後重跑，兩組各 3 次都分對（樣本很小）。
- **拆成三個 Agent 沒有明顯的準確度優勢**，模型時間約為單一 Agent 的 2.3 倍、token 約 2.0 倍。兩組分派到的模型不同，只看同一個模型時約為 1.7 倍與 1.5 倍（樣本少，粗略估算）。審核步驟的作用在上游分錯時才看得到：注入錯誤分組的 9 次全部改正（只計分組）。

完整數字與分析見 [`docs/results.md`](docs/results.md)，各案例數字見 [`docs/eval/compare.md`](docs/eval/compare.md)。

## 限制

- 只有 6 個自行設計的案例；51 筆分母是 17 筆告警各跑 3 次，彼此不獨立，不代表實際環境的準確率。
- 只有 c1、c4 用現行的分類規則提示重跑，其餘案例是舊提示的回覆以現行規則回放；沒有盲測。
- 使用 model-router 部署，每次呼叫可能由不同模型回覆。
- 程式只能確認查證動作有依據，無法確認它是最好的動作。審核的「通過／修正」標籤不可靠，以每筆告警的最終分類為準。
- 雜湊與重新校驗用來偵測意外修改與批次錯置，不防有本機寫入權限的人。YES 是流程確認，不是身分驗證，也不代表已逐筆確認或告警已處置。正式環境需要簽章、具名簽核與權限控管。
- Excel 只依告警 ID 去重，沒有併發控制。告警寫在 `triage/source.py`，尚未從外部讀入。
- 網路搜尋已關閉；換成真實告警前仍需確認資料保護規範。
- 每次模型呼叫最多等 180 秒、重試 2 次（最壞約 9 分鐘）。呼叫後刪除 Foundry 上的對話與回應，完整往來只存在本機 `runs/`。Foundry 平台本身的日誌與保留政策不受程式控制。

## 專案結構

```
alert-triage-multi-agent/
├── .github/workflows/        # Ubuntu 與 Windows 的離線測試
├── agents/
│   └── definitions.json      # 四個 Agent 的模型與系統指示
├── triage/
│   ├── app.py                # 串接流程、執行紀錄與雲端連線
│   ├── config.py             # 本機設定
│   ├── source.py             # 模擬原始資料與解析
│   ├── prompts.py            # 送給 Agent 的訊息範本
│   ├── pipeline.py           # 研判、審核、登錄與放行判斷
│   ├── review.py             # 審核回覆校驗
│   ├── draft.py              # 交接草稿
│   ├── runstore.py           # 執行紀錄
│   ├── export.py             # Excel 匯出與核對
│   └── foundry.py            # Foundry 連線（唯一依賴雲端 SDK）
├── tests/                    # 離線測試與假 Agent
├── docs/
│   ├── results.md            # 測試結果與分析
│   ├── reproduce.md          # 重現指南
│   ├── eval/                 # 評測原始輸出
│   ├── charts/               # 圖表與繪圖腳本
│   └── screenshots/          # 執行畫面
├── setup_agents.py           # 建立或更新 Agent
├── run_alert_triage.py       # 執行一批
├── run_alert_triage_test.py  # 示範審核不放行
├── export_handoff_excel.py   # 匯出 Excel
├── eval_cases.py             # 固定案例回歸
├── eval_injection.py         # 注入錯誤分組測試
├── eval_compare.py           # 單一 Agent 對照
└── call_correlation.py       # 連線檢查
```

## 授權

[MIT](LICENSE)
