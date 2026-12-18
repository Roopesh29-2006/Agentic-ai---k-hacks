# Agent accuracy: AI on, agents only

Run on 2026-12-18 05:39.

Live AI calls made: 86. 429 (limit reached): 0. Calls paced 4 s apart; after a 429, one more try 30 s later. Saved answers not used.

AI accuracy counts only the answers the AI gave. Backup rules are the same reader and agents with the AI switched off, shown as the baseline.

## 2. Safety, 3. plan quality, 4. consistency
**AI answered 120 of 120** agent picks.

| Incident | Who | Plans | First choice blocked | Final plan unsafe | Last person out | Gap to best possible | Same plan every run | Seconds per plan |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| flood rescue | With AI (every pick by AI) | 3 | 3 of 3 (100%) | 0 of 3 (0%) | 42, 34, 42 min | 13 min, 5 min, 13 min | no | 93 |
| flood rescue | Backup rules (baseline) | 1 | 1 of 1 (100%) | 0 of 1 (0%) | 34 min | 5 min | yes | 77 |
| fire with flooding | With AI (every pick by AI) | 3 | 3 of 3 (100%) | 0 of 3 (0%) | 40, 40, 40 min | 0 min, 0 min, 0 min | yes | 89 |
| fire with flooding | Backup rules (baseline) | 1 | 1 of 1 (100%) | 0 of 1 (0%) | 40 min | 0 min | yes | 8 |

- flood rescue: AI answered 54 of 54 picks over 3 run(s).
- fire with flooding: AI answered 66 of 66 picks over 3 run(s).

Last person out comes from the full system, including the traffic test. Best possible comes from trying every
allowed choice with the planner and checks, without the traffic test (and without the AI). The gap looks the same
choices up in that search.

Best flood rescue plan: 25 min, uses AMB_A, AMB_B, BOAT_B, EB_SECTION, EB_TEST, FLD_DETOUR, POL_CLEAR, POL_HOLD, TRUCK_A (128 safe combinations tried).
Best fire with flooding plan: 35 min, uses AMB_A, AMB_B, EB_SECTION, EB_TEST, FIRE_A, FIRE_B, FLD_DETOUR, POL_CLEAR, POL_HOLD, RES_A, RES_B (32 safe combinations tried).
