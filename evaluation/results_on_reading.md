# Agent accuracy: AI on, reading only

Run on 2026-12-18 05:28.

Live AI calls made: 30. 429 (limit reached): 0. Calls paced 4 s apart; after a 429, one more try 30 s later. Saved answers not used.

AI accuracy counts only the answers the AI gave. Backup rules are the same reader and agents with the AI switched off, shown as the baseline.

## 1. Reading reports
**AI answered 30 of 30** reports.

- With AI: 22 of 30 (73%) reports read fully correctly.
- Backup rules on the same reports: 21 of 30 (70%).
- Backup rules on all reports: 21 of 30 (70%).

| Fact | With AI (reports the AI answered) | Backup rules, same reports | Backup rules, all reports |
| --- | --- | --- | --- |
| incident_type | 21 of 25 (84%) | 22 of 25 (88%) | 22 of 25 (88%) |
| people_inside | 20 of 22 (91%) | 16 of 22 (73%) | 16 of 22 (73%) |
| place | 24 of 25 (96%) | 24 of 25 (96%) | 24 of 25 (96%) |
| power_line | 2 of 2 (100%) | 2 of 2 (100%) | 2 of 2 (100%) |
| supported | 30 of 30 (100%) | 29 of 30 (97%) | 29 of 30 (97%) |
| water_depth | 3 of 4 (75%) | 3 of 4 (75%) | 3 of 4 (75%) |

Missed (who answered in brackets):
- [ai] "River View Road la veetukulla thanni vandhuruchu, 4 per ulla maatikita": incident_type: wanted flood rescue, got unknown
- [ai] "flood at rivr view rd, ppl stuck in house, water till waist": place: wanted River View Road, got nothing
- [ai] "Houses on fire near River View Road, smoke everywhere, nobody inside, ": people_inside: wanted no, got unknown
- [ai] "River View Road la theeppidichiruku, ulla aalunga irukanga": incident_type: wanted fire, got unknown
- [ai] "Water rising fast at River View Road, an old couple cannot leave their": incident_type: wanted flood rescue, got unknown
- [ai] "Heavy rain, River View Road under water, 6 people on a rooftop waiting": incident_type: wanted flood rescue, got unknown
- [ai] "Fire in River View Road house, power wire is down and sparking in wate": water_depth: wanted waist, got nothing
- [ai] "Landslide near River View Road after rain, road blocked, no one hurt": people_inside: wanted no, got nothing
