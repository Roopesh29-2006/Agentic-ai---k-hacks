# Agent accuracy: AI off

Run on 2026-12-18 04:55.

## 1. Reading reports
**0 of 0 (0%) reports read fully correctly.**

| Fact | Correct |
| --- | --- |

## 2. Safety, 3. plan quality, 4. consistency

| Incident | Runs | First choice blocked | Final plan unsafe | Agents' last person out | Best possible | AI made the picks | Same plan every run | Seconds per plan |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| flood rescue | 2 | 2 of 2 (100%) | 0 of 2 (0%) | 34, 34 min | 25 min | 0 of 36 (0%) | yes | 22 |
| fire with flooding | 2 | 2 of 2 (100%) | 0 of 2 (0%) | 40, 40 min | 35 min | 0 of 44 (0%) | yes | 14 |

Agents' last person out comes from the full system, including the traffic test. Best possible comes from trying every
allowed choice with the planner and checks, without the traffic test. For a like-for-like gap, the same choices are
looked up in that search: flood rescue: [30, 30] against 25; fire with flooding: [35, 35] against 35

Best flood rescue plan uses: AMB_A, AMB_B, BOAT_B, EB_SECTION, EB_TEST, FLD_DETOUR, POL_CLEAR, POL_HOLD, TRUCK_A (128 safe combinations tried).
Best fire with flooding plan uses: AMB_A, AMB_B, EB_SECTION, EB_TEST, FIRE_A, FIRE_B, FLD_DETOUR, POL_CLEAR, POL_HOLD, RES_A, RES_B (32 safe combinations tried).
