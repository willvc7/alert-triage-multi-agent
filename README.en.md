# AI Agents for Alert Triage and On-Call Handoff, Gated by Code

> Code checks gate an LLM alert-triage pipeline, with a measured comparison of a three-agent split against a single agent.

When alerts pile up, the on-call engineer has to compare environments, arrival times and service dependencies, then write a handoff note. In this prototype AI agents propose how to triage the alerts, **code decides what may move on**, and a person confirms before anything is written to Excel. An experiment compares a three-agent split with a single agent.

All alerts and service names are simulated. This is a course final project running locally, not a production system.

[中文](README.md)

## At a glance

**The AI only proposes. Code decides what passes. A person confirms before anything is written.**

| | |
| --- | --- |
| What it does | Correlation agent proposes candidate groups → Review agent re-checks them against the raw data and answers in JSON → code validates the review and builds the handoff table → Registration agent adds one note per alert → the engineer types YES before the table is written to Excel |
| Stack | Python 3.13, Microsoft Foundry (Azure AI Projects SDK, model-router), openpyxl, unittest, uv, GitHub Actions |
| Key results (simulated data, 6 cases × 3 runs) | Released drafts: 0 wrong merges, 0 missed merges; the models' own category accuracy (including replies blocked by code): three agents 49/51, single agent 47/51 · replies that marked an alert with an uninventoried dependency as "handle separately" were blocked by code (three agents 2, single agent 3) · missing source data released 0/3 times · 85 offline tests |
| What these numbers do **not** show | Only 6 self-designed simulated cases; 51 = 17 alerts × 3 runs, and the 3 runs of a case are not independent; model-router may pick a different model each time; most of the new rules were applied by replaying saved replies, with no blind test. They hold for these cases only, not as an overall accuracy |
| Baseline experiment | Single agent and three agents are about equally accurate; the three-agent pipeline's model time is about 2.8× the single agent's, and its token use about 2.0×. **On these cases the safety comes from the code checks, not from the number of agents** |
| My part | Designed the agent split and system instructions; wrote the review validator (evidence IDs, same environment, every alert exactly once, category rules); built the run records and export guards (a blocked batch cannot export even an older draft); designed the fixed-case, fault-injection and single-agent evaluations, and after finding that scoring groups alone overstated quality, added category scoring and replayed the saved replies; agent definitions live in version control and are created by a script |

## Flow

```mermaid
flowchart TD
    S[Raw alerts + service dependency table] --> P{Code checks the source data<br/>complete fields, valid and unique alert IDs}
    P -- invalid --> X
    P -- valid --> C[Correlation agent<br/>proposes candidate groups]
    C --> R[Review agent<br/>re-checks raw data, replies in JSON]
    R --> G{Code validates the review<br/>categories, next actions, evidence IDs}
    G -- blocked --> X[Stop: this batch cannot be exported]
    G -- passed --> T[Code builds the core table<br/>and program reminders]
    T --> W[Registration agent<br/>adds one AI note per alert]
    W --> M{Notes follow the rules?}
    M -- no --> X
    M -- yes --> H{Engineer types YES<br/>to approve writing}
    H --> E[(Excel)]
```

The agents never talk to each other directly; every handoff goes through Python, and what a later step receives from an earlier one is marked as data, not instructions.

## Guards

| Guard | How |
| --- | --- |
| Older batches expire at once | Each run is marked latest **before** any agent is called, so if it is blocked, fails, is interrupted or crashes, no older draft can be exported |
| Source data check | **Before** any agent is called: fields are complete (alert type included); alert IDs are letters and digits (`-` and `_` allowed, but not first) and unique, and none looks like a dependency row ID (such as D01); fields that reach the handoff table (service, environment, and a dependency row's service and dependency) contain no table separator `\|`; otherwise no model is called |
| Review validation | Must be JSON (no duplicate keys); every alert exactly once; groups have at least two alerts in one environment; an alert whose dependency is missing or "not yet inventoried" may not be marked "handle separately" |
| Next actions and evidence IDs | Action type is fixed by category; evidence IDs must exist, be in the same environment and relate to the alert (a dependency row involving its service, the alert itself, or another alert in the same "check together" group; an unrelated alert in the same environment may not be cited); every alert in a "check together" group must cite the same shared dependency row; the target must appear in the evidence |
| Code builds the core table | Category, group, next action, evidence IDs and program reminders all come from code; the registration agent only writes the "AI note" and cannot pose as a program reminder |
| Export checks | Only the latest run; review passed, not an injection test, source and draft hashes match, the review file passes validation again, and the draft's core columns match it alert by alert (matched by alert ID, row order ignored; Excel also de-duplicates by alert ID) |
| Human confirmation | The content is listed and the engineer types YES before writing (an interrupted prompt counts as cancel); everything is checked once more first; the workbook is saved to a temporary file and then swapped in, so a failed save cannot damage an existing Excel file; Excel cells are written as text, never as formulas |

Anything that cannot be read or does not match is not released.

| State | Means | Does **not** mean |
| --- | --- | --- |
| Review verdict "pass / corrected" | The review agent re-checked the raw data, and code validated format, coverage, groups, category rules and evidence | The next action is the best one |
| Engineer types YES | This engineer approves writing the draft to Excel (run ID and approval time are recorded) | Each row was confirmed, alerts were handled, or a root cause was found |
| Status "pending review" | The content is an AI and code draft that no one has confirmed row by row | Someone has reviewed it |

![Export refused after a blocked run](docs/screenshots/r2_b_real_block_refused.png)

A **real** run: the evidence IDs in the review did not pass validation, no draft was produced, and the export was refused. The cause at the time was a bug in my validator (fixed, with a regression test).

## Getting started

You need Python 3.13, [uv](https://docs.astral.sh/uv/), a signed-in Azure CLI, and a Microsoft Foundry project with a `model-router` deployment.

1. Copy `.env.example` to `.env` and fill in your project endpoint.
2. Create the agents: `uv run python setup_agents.py` previews the differences; add `--apply` once they look right. Definitions are in [`agents/definitions.json`](agents/definitions.json).
3. Run one batch: `uv run python run_alert_triage.py`
4. Check the draft, then export: `uv run python export_handoff_excel.py` (writes `alert_handoff_test.xlsx` by default; an existing file with different columns is refused, so pass `--output` with a new file name)

| Command | Purpose | Calls a model |
| --- | --- | --- |
| `uv run python -m unittest` | Offline tests | No |
| `uv run python run_alert_triage_test.py` | Shows a review that is not released | Yes (correlation only) |
| `uv run python eval_cases.py` | 6 fixed cases, 3 runs each | Yes |
| `uv run python eval_injection.py` | Injects wrong groups to test the correction path | Yes |
| `uv run python eval_compare.py` | Single agent vs three agents | Yes |

All three evaluation scripts reuse saved replies (a rerun after an interruption does not repeat calls); `--score-only` replays the saved replies under the current rules without calling a model. The saved replies hold the full model exchanges and stay in the local `eval_results/` folder (not in version control); in a fresh clone without them, `--score-only` says so and stops instead of overwriting the results. The baseline experiment's scores are also saved to [`docs/eval/compare.json`](docs/eval/compare.json), and the charts are drawn from it (`uv run --with matplotlib python docs/charts/make_charts.py`).

## Results

Simulated alerts, 6 cases I designed, 3 runs each; not an overall accuracy figure. Full numbers, history and screenshots (in Chinese): [`docs/results.md`](docs/results.md).

| Item (replayed under current rules) | Three agents | Single agent |
| --- | --- | --- |
| Drafts produced | 13/18 | 15/18 |
| Released drafts: wrong / missed merges | 0 / 0 | 0 / 0 |
| Released drafts: categories correct | 36/36 | 38/39 |
| Replies with status pass / corrected (including those blocked by code): categories correct | 49/51 | 47/51 |
| Missing source data released | 0/3 | 0/3 |
| Per run (median) | 3 calls, 38.0 s, 6,082 tokens | 2 calls, 13.4 s, 3,053 tokens |

51 = 17 alerts across the 6 cases × 3 runs; the 3 runs of a case share the prompt and the model pool, so they are not independent. Per-case figures, including the models' own category accuracy: [`docs/eval/compare.md`](docs/eval/compare.md).

Why replies were blocked: of the three-agent pipeline's 5, 2 were the category rule described below (A04 in c1) and 3 were unrelated evidence or a bad format (c2_3, c4_1, c5_2), already blocked at run time; all 3 of the single agent's were the category rule.

![Outcomes](docs/charts/compare_outcomes.png)

- **Scoring groups alone overstates quality.** In case c1, alert A04's dependency row says shared infrastructure is "not yet inventoried", so it should be "insufficient information". The single agent marked it "handle separately" 3/3 times, the three-agent pipeline 2/3 times. These used to count as 0 wrong and 0 missed merges and were released; since 12/12 code blocks them. That is also why category accuracy among released drafts (36/36, 38/39) looks almost perfect: the wrong ones have been blocked. The models' own accuracy is the figure over every reply with status pass or corrected, including those blocked by code (49/51, 47/51; the two differ by 2 alerts, one in c1 (A04) and one in c6, too few to say either is more accurate).
- **Code does the gating, not the number of agents.** Splitting the work brought no clear accuracy gain, at about 2.8× the model time and 2.0× the tokens. The review step only shows its value when the step before it gets the groups wrong (12/9 injection test: groups corrected 9/9, scored on groups only).
- Answering "is the extra step worth it" needs harder, engineer-labelled cases.

## Limitations

- Only 6 cases, 3 runs each, designed by me; not real-world accuracy. Apart from rerunning c4, the 12/12 rules were applied by replaying saved replies; the models have not seen the new prompt.
- model-router may pick a different model each time; pinning one version failed (the gpt-6.2-sol deployment returned empty replies).
- Code can confirm a next action is *grounded*, not that it is the *best* action; the category rule only covers the "dependency data missing" situation that code can judge.
- The review's "pass / corrected" label is unreliable; only each alert's final category counts.
- **Hashes and re-validation detect accidental edits and mixed-up batches; they do not stop someone with local write access** (editing the review file, the draft and the recorded hash together still exports). **YES is a workflow confirmation, not authentication** (it can be piped in). Production would need signing, named approvals and access control.
- "Pending review" means nobody has confirmed the rows; YES approves writing the whole batch.
- Excel deduplicates by alert ID only, with no concurrency control; alerts are hard-coded in `triage/source.py` (the parser does not handle quoted fields with commas).
- Web search is off; real alerts would still need a data-protection review.
- Each model call waits at most 180 seconds and is retried up to 2 times (the openai client defaults to 600 seconds per attempt; on 12/9 one review call took 789 seconds), about 9 minutes in the worst case. After each call the conversation and response are deleted from Foundry, and the full exchange is kept only in the local `runs/`; a failed deletion is recorded in the run record and reported. Logging and retention on the Foundry platform itself are outside the code's control.

## Project layout

```
agents/definitions.json  model and system instructions of the four agents (version-controlled)
setup_agents.py          create or update the agents in Foundry from that file (preview by default)
triage/                  pipeline, validation, run records, export (only foundry.py needs the cloud SDK)
tests/                   offline tests and a fake agent
run_alert_triage.py      run one batch
run_alert_triage_test.py demo of a review that is not released
export_handoff_excel.py  export
eval_cases.py            fixed-case regression (with replay and category scoring)
eval_injection.py        correction path
eval_compare.py          single-agent baseline
call_correlation.py      connection check
docs/                    results and history (results.md), reproduction guide, raw eval output (eval/), charts, screenshots
.github/workflows/       GitHub Actions: offline tests on Ubuntu and Windows
runs/, eval_results/     run artifacts and reply cache created at run time (gitignored)
```

## License

[MIT](LICENSE)
