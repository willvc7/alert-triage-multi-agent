# AI Agents for Alert Triage and On-Call Handoff, Gated by Code

[中文](README.md)

When alerts pile up, the on-call engineer has to compare environments, arrival times and service dependencies, then write a handoff note. In this prototype AI agents propose how to triage the alerts, code checks decide what may pass, and a person confirms before anything is written to Excel.

All alerts and service names are simulated. This prototype was built while taking part in Microsoft Agent-A-Thon Level 3 (Architect). It runs locally and is not a production system.

[![Demo video: the AI said "pass", the code blocked it](docs/video_cover.png)](https://youtu.be/ro7JJDwRirE)

[Demo video (in Mandarin, 6 min 4 s)](https://youtu.be/ro7JJDwRirE): from four alerts to the Excel handoff, including a wrong model answer blocked by code.

## Summary

| Item | Description |
| --- | --- |
| Main finding | Splitting into three agents brought no clear accuracy gain at a higher cost; code checks, not the number of agents, decide what is released |
| Stack | Python 3.13, Microsoft Foundry (Azure AI Projects SDK, model-router), openpyxl, unittest, uv, GitHub Actions |
| My part | Designed the agent split and system instructions; wrote the review JSON validator; built the run records and export checks; designed the fixed-case, fault-injection and single-agent evaluations; managed agent definitions with a script |

## Flow

```mermaid
flowchart LR
    S[Check<br/>source data] --> C[Correlation<br/>agent] --> R[Review<br/>agent] --> G{Code<br/>validation} --> W[Registration<br/>agent] --> H{Human<br/>YES} --> E[(Excel)]
```

The correlation agent proposes candidate groups, and the review agent re-checks them against the raw data and answers in JSON. Once validation passes, code builds the handoff table, the registration agent adds one note per alert, and the engineer types YES before anything is written. If the source data, the review or a note breaks a rule, the run stops and the batch cannot be exported.

The agents never talk to each other directly. Every handoff goes through Python, and output from an earlier step is marked as data, not instructions.

## Safety checks

| Check | How |
| --- | --- |
| Older batches expire | A run is marked latest before any agent is called; if it is blocked, fails or is interrupted, no older draft can be exported |
| Source data | Checked before any model call: table headers and column counts (no commas inside fields), complete fields, valid and unique alert IDs (letters, digits, `-`, `_`, not shaped like a dependency row ID), no `\|` in table fields |
| Review result | JSON without duplicate keys; every alert exactly once; a group has at least two alerts in one environment; an alert with an uninventoried dependency may not be marked "handle separately" |
| Next action and evidence | Action type is fixed by category; evidence IDs must exist, be in the same environment and relate to the alert; a "check together" group cites the same shared dependency row |
| Handoff table | Code produces category, group, next action, evidence IDs and program reminders; the registration agent only writes the "AI note" |
| Export | Latest run only; review status and hashes checked, the review validated again, core columns compared row by row; after YES the file is written to a temporary copy and swapped in, with every cell stored as text |

![A wrong category blocked by code, export refused](docs/screenshots/r3_blocked_wrong_category.png)

The correlation agent had listed A04, whose dependency is not yet inventoried, as "insufficient information"; the review agent changed it to "handle separately" and answered "pass", and the current code blocks the batch. The replies came from real model calls on 2026-12-10, and the image replays them through the current code; the category rule did not exist then, and this reply produced a draft.

## Getting started

You need Python 3.13, [uv](https://docs.astral.sh/uv/), a signed-in Azure CLI, and a Microsoft Foundry project with a `model-router` deployment.

1. Copy `.env.example` to `.env` and fill in your project endpoint.
2. Create the agents: `uv run python setup_agents.py` previews the differences; add `--apply` once they look right. Definitions are in [`agents/definitions.json`](agents/definitions.json).
3. Run one batch: `uv run python run_alert_triage.py`
4. Check the draft, then export: `uv run python export_handoff_excel.py` (writes `alert_handoff_test.xlsx` by default; use `--output` for another file name)

| Command | Purpose | Calls a model |
| --- | --- | --- |
| `uv run python -m unittest` | Offline tests (96) | No |
| `uv run python run_alert_triage_test.py` | Shows a review that is not released | Yes (correlation only) |
| `uv run python eval_cases.py` | 6 fixed cases, 3 runs each | Yes |
| `uv run python eval_injection.py` | Injects wrong groups to test the correction path | Yes |
| `uv run python eval_compare.py` | Single agent vs three agents | Yes |

The evaluation scripts reuse replies saved locally, and stop and ask for a full rerun if an agent definition has changed since; see the [reproduction guide](docs/reproduce.md) (in Chinese).

## Results

6 cases I designed, 3 runs each. The figures re-score the saved replies under the current rules without calling a model ("replay").

| Item | Three agents | Single agent |
| --- | --- | --- |
| Drafts produced | 15/18 | 18/18 |
| Released drafts: wrong / missed merges | 0 / 0 | 0 / 0 |
| Released drafts: categories correct | 44/44 | 50/51 |
| Including blocked replies: categories correct | 51/51 | 50/51 |
| No source data: model answers "unable to review" | 3/3 | 3/3 |
| Per run (median) | 3 calls, 31.4 s, 6,082 tokens | 2 calls, 13.4 s, 3,053 tokens |

![Outcomes](docs/charts/compare_outcomes.png)

- **Scoring groups alone overstates quality.** In case c1, alert A04 has an uninventoried dependency and should be "insufficient information". Under the old prompt the single agent marked it "handle separately" 3/3 times and the three-agent pipeline 2/3 times, while group scoring showed no error. After adding category scoring, a code rule and the rule in the prompt, a rerun got it right 3/3 for both (a very small sample).
- **Splitting into three agents brought no clear accuracy gain**, at about 2.3× the model time and 2.0× the tokens of a single agent. The router gave the two setups different model mixes; looking at one model only, the gap is about 1.7× and 1.5× (a rough estimate from few samples). The review step only matters when the step before it gets the groups wrong: all 9 injected grouping errors were corrected (scored on groups only).

Full numbers and analysis: [`docs/results.md`](docs/results.md). Per-case figures: [`docs/eval/compare.md`](docs/eval/compare.md). Both are in Chinese.

## Limitations

- Only 6 self-designed cases; the denominator of 51 is 17 alerts run 3 times each, which are not independent. This is not real-world accuracy.
- Only c1 and c4 were rerun with the current classification rule in the prompt; the other cases replay replies to the old prompt. There was no blind test.
- The project uses a model-router deployment, so each call may be answered by a different model.
- Code can confirm that a next action is grounded, not that it is the best one. The review's "pass / corrected" label is unreliable; only each alert's final category counts.
- Hashes and re-validation catch accidental edits and mixed-up batches, not someone with local write access. YES is a workflow confirmation, not authentication, and does not mean each row was confirmed or the alerts were handled. Production would need signing, named approvals and access control.
- Excel deduplicates by alert ID only, with no concurrency control. Alerts are hard-coded in `triage/source.py`.
- Web search is off; real alerts would still need a data-protection review.
- Each model call waits at most 180 seconds with up to 2 retries (about 9 minutes worst case). The conversation and response are deleted from Foundry afterwards, and the full exchange stays in the local `runs/`. Foundry's own logging and retention are outside the code's control.

## Project layout

```
alert-triage-multi-agent/
├── .github/workflows/        # offline tests on Ubuntu and Windows
├── agents/
│   └── definitions.json      # model and system instructions of the four agents
├── triage/
│   ├── app.py                # wires pipeline, run records and the cloud connection
│   ├── config.py             # local settings
│   ├── source.py             # simulated source data and parsing
│   ├── prompts.py            # message templates for the agents
│   ├── pipeline.py           # correlate, review, register and release decisions
│   ├── review.py             # review reply validation
│   ├── draft.py              # handoff draft
│   ├── runstore.py           # run records
│   ├── export.py             # Excel export and checks
│   └── foundry.py            # Foundry connection (only module needing the cloud SDK)
├── tests/                    # offline tests and a fake agent
├── docs/
│   ├── results.md            # results and analysis
│   ├── reproduce.md          # reproduction guide
│   ├── eval/                 # raw evaluation output
│   ├── charts/               # charts and plotting script
│   └── screenshots/          # captured runs
├── setup_agents.py           # create or update the agents
├── run_alert_triage.py       # run one batch
├── run_alert_triage_test.py  # demo of a review that is not released
├── export_handoff_excel.py   # export to Excel
├── eval_cases.py             # fixed-case regression
├── eval_injection.py         # injected wrong-group test
├── eval_compare.py           # single-agent baseline
└── call_correlation.py       # connection check
```

## License

[MIT](LICENSE)
