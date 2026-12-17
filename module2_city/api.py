"""Module 2: City. The five functions shared.connect looks for.

    travel_times(closed_roads, dark_junctions) -> list[TravelTime]   SUMO
    find_cascades(proposals)                   -> list[CascadeWarning] plain code
    confirm_run(plan, closed_roads)            -> list[Arrival]      SUMO
    run_baseline(facts, times)                 -> Plan               plain code (+ SUMO for dark times)
    score(plan, facts)                         -> Scores             plain code

SUMO problems (a unit that never arrives, a missing route) are listed in module2_city.city.NOTES
and printed, never hidden. The map is built once by: python -m module2_city.build_map
"""
from .cascades import find_cascades
from .city import NOTES, confirm_run, travel_times
from .scoring import run_baseline, score

__all__ = ["travel_times", "find_cascades", "confirm_run", "run_baseline", "score", "NOTES"]
