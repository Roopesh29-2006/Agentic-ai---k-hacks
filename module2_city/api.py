"""Module 2: City. The five functions shared.connect looks for.

    travel_times(closed_roads, dark_junctions) -> list[TravelTime]   SUMO
    find_cascades(proposals)                   -> list[CascadeWarning] plain code
    confirm_run(plan, closed_roads)            -> list[Arrival]      SUMO
    run_baseline(facts, times)                 -> Plan               plain code (+ SUMO for dark times)
    score(plan, facts)                         -> Scores             plain code
Extra (not in shared.connect): move_times(closed_roads, dark_junctions) -> {(zone, zone): minutes},
zone-to-zone drive times from the same SUMO run, for a unit that goes on to its next job.
last_move_times() gives the same for the latest travel_times call.
road_estimates(closed_roads) -> {road: {"name", "p", "spread", "factor"}}: roads nobody reported on,
how likely each is hit too (kriging from the closed roads, after UniSTOK); SUMO drives them slower.

SUMO problems (a unit that never arrives, a missing route) are listed in module2_city.city.NOTES
and printed, never hidden. The map is built once by: python -m module2_city.build_map
"""
from .cascades import find_cascades
from .estimate import road_estimates
from .city import NOTES, confirm_run, last_move_times, move_times, travel_times
from .scoring import run_baseline, score

__all__ = ["travel_times", "find_cascades", "confirm_run", "run_baseline", "score", "move_times", "last_move_times", "road_estimates", "NOTES"]
