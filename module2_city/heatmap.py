"""Optional population heatmap. Nothing else depends on this file.

If data/population.json is missing or broken, every function here returns
None or 0 and says so in `problem()`. It never raises, so it can't break the app.

Data: Meta / CIESIN High Resolution Settlement Layer (free, CC BY 4.0).
It shows where people LIVE, not live crowds.
"""
import json
import math
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data" / "population.json"
_cache = {"data": None, "problem": None}


def _load():
    if _cache["data"] is None and _cache["problem"] is None:
        try:
            _cache["data"] = json.loads(DATA.read_text())
        except Exception as e:                      # missing or broken file: say so, don't crash
            _cache["problem"] = f"Population map not loaded: {e}"
    return _cache["data"]


def problem():
    """None if the population data loaded, else a plain-words reason."""
    _load()
    return _cache["problem"]


def cells():
    """[{lat, lon, people}, ...] for about 90 m squares, or [] if not loaded."""
    d = _load()
    return d["cells"] if d else []


def people_near(lat, lon, radius_m=300):
    """About how many people live within radius_m of a point. 0 if not loaded."""
    total = 0
    for c in cells():
        dy = (c["lat"] - lat) * 111_320
        dx = (c["lon"] - lon) * 111_320 * math.cos(math.radians(lat))
        if dx * dx + dy * dy <= radius_m * radius_m:
            total += c["people"]
    return total


def heat_layer(opacity=0.5):
    """A pydeck HeatmapLayer for the screen, or None if the data is missing.

    Module 3 usage:
        layer = heatmap.heat_layer()
        if layer: layers.append(layer)
    """
    if not cells():
        return None
    try:
        import pydeck as pdk
    except Exception as e:
        _cache["problem"] = f"pydeck not installed: {e}"
        return None
    return pdk.Layer(
        "HeatmapLayer",
        data=cells(),
        get_position="[lon, lat]",
        get_weight="people",
        radius_pixels=40,
        opacity=opacity,
    )


def view():
    """A pydeck view centred on the map area."""
    import pydeck as pdk
    d = _load() or {"bbox": {"west": 80.2283, "south": 12.9901, "east": 80.2701, "north": 13.0291}}
    b = d["bbox"]
    return pdk.ViewState(latitude=(b["south"] + b["north"]) / 2,
                         longitude=(b["west"] + b["east"]) / 2, zoom=13.5)


if __name__ == "__main__":                          # quick check: python -m module2_city.heatmap
    if problem():
        print(problem())
    else:
        d = _load()
        print(f"{len(cells())} squares, about {d['total_people']} people live in the map area")
