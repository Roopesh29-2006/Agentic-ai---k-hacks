# Module 2: City

The city itself: real roads, travel times, and what breaks when something is switched off.

## Map
- About 4 km across: Kotturpuram, Gandhi Nagar and Adyar by the Adyar river, Chennai (OpenStreetMap).
- Saved in `data/map/` (`area.osm.xml`, `area.net.xml`, `background.rou.xml`), so it runs with no internet.
- Streets are real. The houses (on River View Road), the hospital, the power points and the unit bases are made up and placed on real streets in `layout.json`.
- `road_1` to `road_8` are the low roads along the canal and river (the flooded ones in the sample story). Every unit still reaches every zone with all eight closed.
- Rebuild only if `layout.json` changes: `python -m module2_city.build_map`.

## Functions (`api.py`)
| Function | How |
| --- | --- |
| `travel_times(closed_roads, dark_junctions)` | SUMO, with background traffic. `minutes=None` means it never got there. |
| `find_cascades(proposals)` | Plain code over `data/links.json`. Warns about hospitals and the ambulance route; `no_data=True` when nothing is known about an item. |
| `confirm_run(plan, closed_roads)` | Plays the plan in SUMO. Junctions go dark after a cut and recover while police hold them. |
| `run_baseline(facts, times)` | Each department takes the first option of each group and waits only for its own department. |
| `score(plan, facts)` | Same code for our plan and the baseline. |

## Assumptions
- `DARK_JUNCTION_SPEED = 1.5` m/s in `common.py`: SUMO does not jam when signals go off, so roads into a dark junction are capped at this speed. Lifted while a step that gives `manned:<junction>` is in place.
- SUMO runs in its own process (`sumo_worker.py`, JSON in, JSON out), because starting it twice in one program fails.
- Units drive the normal fastest route; they do not know a junction is dark in advance.
- `score`: `unsafe_entries` counts steps that enter a house before power is confirmed dead or before its fire is out, and ambulance trips before the route is passable. `last_person_out` is when the last house has its people out. `worst_wait` is the longest time until a house's casualties are moved by ambulance.
- Problems are never hidden: they are in `module2_city.api.NOTES` and printed.

## Try it
`python -m shared.check 2` then `python -m module2_city.demo`
