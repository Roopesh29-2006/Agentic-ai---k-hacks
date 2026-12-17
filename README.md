# Coordinated city emergency response

Team name: Devbuddy

1. M.Roopesh - Roopesh29-2006
2. M.A Rohit Surya - rohitsurya3010
3. Inbarasu - Inba2468

Three equal modules. Each is built alone, then merged.

| Module | Folder | Takes in | Gives out |
| --- | --- | --- | --- |
| 1 Think | `module1_think/` | Report text, facts, travel times, warnings, finished plan | Facts, next question, proposals, verdicts |
| 2 City | `module2_city/` | Closed roads, proposals, finished plan | Travel times, cascade warnings, arrivals, baseline, scores |
| 3 Plan and show | `module3_plan/` | Proposals, travel times, changes, operator's taps | Plan, full pipeline result, log, screen |

## Start
1. Clone the repo and switch to your branch: `git switch module1` (or `module2`, `module3`).
2. `pip install -r requirements.txt`
3. `python -m shared.check all` should show only `ok   FAKE` and `skip FAKE` lines.
4. Open Claude in this folder and paste the line for your module.

This repo is public. Keep API keys in `.env`, which Git ignores, and never in code.

## How the merge works
- `shared/connect.py` uses your real function if `moduleX/api.py` has it, and a sample answer if not.
- So merging is only adding folders. Nobody rewrites imports.
- `shared/` is frozen. Change it only if all three agree, and then everyone pulls at once.
- Data files: Module 1 owns options, rules and area; Module 2 owns links, roads, zones and the map; Module 3 owns units and replay.

## Merge at build hours 4, 8 and 11
1. On your branch: `python -m shared.check 1` (or 2, or 3), then commit and push.
2. One person merges into `main`, in the order module2, module1, module3.
3. On `main`: `python -m shared.check all`, then `streamlit run module3_plan/app.py`. Push only if both work.
4. Everyone goes back to their branch and runs `git pull origin main`.
5. Before the demo, no line may say FAKE.

## The sample story
The first try cuts the whole feeder (`EB_WHOLE`). That also powers down a made-up hospital, so the safety judge blocks it. The second try cuts one section (`EB_SECTION`) after police are at the junction. All times and units are invented.
