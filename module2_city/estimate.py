"""Roads nobody reported on: how likely are they hit too? A small spatial kriging step.

Idea from UniSTOK (Uniform Inductive Spatio-Temporal Kriging, Xie, Zhang, Chen et al., arXiv 2603.05301):
estimate a reading where there is no sensor from the readings nearby. Here a "reading" is a road's
state: a reported closed road reads 1 (blocked). Roads with no report get an estimate from the
closed roads near them, by simple kriging with a Gaussian covariance: the closer a road is to
closed roads, the more likely it is flooded, jammed or blocked as well. Kriging also gives how
sure the estimate is (its spread), which the screen can show as a confidence label.

The estimate slows a road in SUMO (its speed limit is cut in proportion to the estimate). Traffic
that is redirected round the closed roads is not estimated here: SUMO drives those cars round the
closure itself (see sumo_worker._background).

    road_estimates(closed_roads) -> {road_id: {"name", "p", "spread", "factor"}}  roads not closed
"""
import math

import numpy as np

from .common import DATA, load_json

# OUR ASSUMPTIONS (named, so they can be argued with and changed):
RANGE_M = 300        # beyond ~300 m (a city block or two) a closure says little about another road (Gaussian covariance range)
NUGGET = 0.05        # reports are not perfect: a little noise on each closed-road reading
SLOWEST = 0.5        # a road estimated surely blocked keeps half its speed limit (p = 1 -> factor 0.5)
MIN_P = 0.15         # below this the road is left alone

MAX_POINTS = 400     # at most this many closed road pieces are used as readings (evenly picked)

_cache: dict = {}


def _xy(lon, lat, lat0):
    return (lon * 111320 * math.cos(math.radians(lat0)), lat * 110540)


def _pieces():
    """Every road piece (SUMO edge): id -> (road id or None, name, midpoint x, y in metres)."""
    if "pieces" not in _cache:
        m = load_json(DATA / "map_roads.json")
        lat0 = sum(z["lat"] for z in m["zones"]) / len(m["zones"])
        out = {}
        for e in m["edges"]:
            mid = e["path"][len(e["path"]) // 2]
            out[e["id"]] = (e.get("road"), e["name"], *_xy(mid[0], mid[1], lat0))
        _cache["pieces"] = out
    return _cache["pieces"]


def _cov(d):
    return np.exp(-(d / RANGE_M) ** 2)


def _krige(closed_roads):
    """Simple kriging (mean 0, Gaussian covariance) of 'blocked' from the closed road pieces.
    Returns ({edge: p}, {edge: spread}) for every open piece within 2 ranges of a closure."""
    key = tuple(sorted(set(closed_roads or [])))
    if key in _cache:
        return _cache[key]
    P = _pieces()
    closed = [e for e, (r, *_) in P.items() if r in key]
    if not closed:
        _cache[key] = ({}, {})
        return _cache[key]
    obs = closed[:: max(1, len(closed) // MAX_POINTS)]
    X = np.array([P[e][2:] for e in obs])
    K = _cov(np.sqrt(((X[:, None] - X[None]) ** 2).sum(-1))) + NUGGET * np.eye(len(obs))
    w1 = np.linalg.solve(K, np.ones(len(obs)))
    targets = [e for e, (r, *_) in P.items() if r not in key]
    T = np.array([P[e][2:] for e in targets])
    D = np.sqrt(((T[:, None] - X[None]) ** 2).sum(-1))
    near = D.min(1) < 2 * RANGE_M
    k = _cov(D[near])
    p = np.clip(k @ w1, 0, 1)
    spread = np.sqrt(np.clip(1 - np.einsum("ij,ij->i", k, np.linalg.solve(K, k.T).T), 0, 1))
    names = [e for e, n in zip(targets, near) if n]
    _cache[key] = (dict(zip(names, p.round(2).tolist())), dict(zip(names, spread.round(2).tolist())))
    return _cache[key]


def _factor(p):
    return round(1 - (1 - SLOWEST) * p, 2) if p >= MIN_P else 1.0


def road_estimates(closed_roads) -> dict:
    """Named roads (data/roads.json) that are not closed: the most likely-hit piece of each,
    {road: {"name", "p", "spread", "factor"}}. For the screen and the agents."""
    p, spread = _krige(closed_roads)
    out = {}
    for e, (r, name, *_) in _pieces().items():
        if r and e in p and p[e] > out.get(r, {}).get("p", -1):
            out[r] = {"name": name, "p": p[e], "spread": spread[e], "factor": _factor(p[e])}
    return out


def slow_edges(closed_roads):
    """[{"edges": [edge], "factor": f}] for SUMO: every open road piece estimated likely hit."""
    p, _ = _krige(closed_roads)
    return [{"edges": [e], "factor": _factor(v)} for e, v in sorted(p.items()) if _factor(v) < 1.0]
