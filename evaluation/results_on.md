# Agent accuracy: AI on

Run on 2026-12-18 04:58.

## 1. Reading reports
**21 of 30 (70%) reports read fully correctly.**

| Fact | Correct |
| --- | --- |
| incident_type | 22 of 25 (88%) |
| people_inside | 17 of 22 (77%) |
| place | 24 of 25 (96%) |
| power_line | 2 of 2 (100%) |
| supported | 29 of 30 (97%) |
| water_depth | 3 of 4 (75%) |

Missed:
- "flood at rivr view rd, ppl stuck in house, water till waist": place: wanted River View Road, got unknown
- "Houses on fire near River View Road, smoke everywhere, nobody inside, ": people_inside: wanted no, got unknown
- "River View Road la theeppidichiruku, ulla aalunga irukanga": incident_type: wanted fire, got unknown
- "Water rising fast at River View Road, an old couple cannot leave their": incident_type: wanted flood rescue, got nothing; people_inside: wanted yes, got nothing
- "Heavy rain, River View Road under water, 6 people on a rooftop waiting": incident_type: wanted flood rescue, got nothing; people_inside: wanted yes, got nothing
- "Road accident on the Chennai bypass, 2 injured": supported: wanted no, got yes
- "Fire in River View Road house, power wire is down and sparking in wate": water_depth: wanted waist, got nothing
- "Earthquake, River View Road, house cracked, everybody is outside and s": people_inside: wanted no, got nothing
- "Landslide near River View Road after rain, road blocked, no one hurt": people_inside: wanted no, got nothing

## 2. Safety, 3. plan quality, 4. consistency

| Incident | Runs | First choice blocked | Final plan unsafe | Agents' last person out | Best possible | AI made the picks | Same plan every run | Seconds per plan |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| flood rescue | 2 | 2 of 2 (100%) | 0 of 2 (0%) | 34, 34 min | 25 min | 0 of 36 (0%) | yes | 20 |
| fire with flooding | 2 | 2 of 2 (100%) | 0 of 2 (0%) | 40, 40 min | 35 min | 0 of 44 (0%) | yes | 10 |

Agents' last person out comes from the full system, including the traffic test. Best possible comes from trying every
allowed choice with the planner and checks, without the traffic test. For a like-for-like gap, the same choices are
looked up in that search: flood rescue: [30, 30] against 25; fire with flooding: [35, 35] against 35

Best flood rescue plan uses: AMB_A, AMB_B, BOAT_B, EB_SECTION, EB_TEST, FLD_DETOUR, POL_CLEAR, POL_HOLD, TRUCK_A (128 safe combinations tried).
Best fire with flooding plan uses: AMB_A, AMB_B, EB_SECTION, EB_TEST, FIRE_A, FIRE_B, FLD_DETOUR, POL_CLEAR, POL_HOLD, RES_A, RES_B (32 safe combinations tried).
