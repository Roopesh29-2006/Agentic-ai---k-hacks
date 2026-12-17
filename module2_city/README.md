# Module 2: City

The city itself: real roads, travel times, and what breaks when something is switched off.

## Map
- About 4 km across: Kotturpuram, Gandhi Nagar and Adyar by the Adyar river, Chennai (OpenStreetMap).
- Saved in `data/map/` (`area.osm.xml`, `area.net.xml`, `background.rou.xml`), so it runs with no internet.
- Streets are real. The houses (on River View Road), the hospital, the power points and the unit bases are made up and placed on real streets in `layout.json`.
- `road_1` to `road_8` are the low roads along the canal and river (the flooded ones in the sample story). Every unit still reaches every zone with all eight closed.
- Rebuild only if `layout.json` changes: `python -m module2_city.build_map`.

## Files for the screen
- `data/map_roads.json`: every road piece as a lon/lat line (`edges`), plus where the zones and unit bases are. Made by `build_map`.
- `data/last_run.json`: the latest `travel_times` and `confirm_run` SUMO runs, with each trip's minutes and route (edge ids that match `map_roads.json`). Rewritten on every run.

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
- `POLICE_HEAR_OF_DARK_MINUTES = 5` in `common.py`: in the baseline nobody tells the police about a cut in advance, so they set off for a junction only 5 minutes after it goes dark.
- Houses count as live until a step gives `power_confirmed:houses`. A caller saying the power is off does not make them safe.
- Units drive the normal fastest route; they do not know a junction is dark in advance.
- `score`: `unsafe_entries` counts steps that enter a house before power is confirmed dead (only `power_confirmed` counts) or before its fire is out, and ambulance trips before the route is passable. `last_person_out` is when the last house has its people out. `worst_wait` is the longest time until a house's casualties are moved by ambulance.
- Problems are never hidden: they are in `module2_city.api.NOTES` and printed.

## Try it
`python -m shared.check 2` then `python -m module2_city.demo`

## City map for the screen

`module2_city/screen.py` draws the real road map with pydeck: closed roads in red, a line from each
unit's base to its job, the incident places, and where people live (heatmap). Module 3 can show it with:

```python
from module2_city import screen
deck = screen.city_map(result["closed_roads"], result["dark_junctions"], result["plan"])
if deck:
    st.pydeck_chart(deck, height=460)
```
It never raises. If the map can't be drawn it returns None and `screen.problem()` says why.
