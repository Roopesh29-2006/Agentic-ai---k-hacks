"""The merge switch. Import every function from here, never from another module's folder:

    from shared.connect import travel_times, propose, make_plan

If moduleX/api.py exists and has the function, you get the real one. Otherwise you get the fake.
"""
import importlib
from importlib.util import find_spec
from . import fakes

OWNERS = {
    "module1_think": ["read_report", "next_question", "read_change", "propose", "judge"],
    "module2_city": ["travel_times", "find_cascades", "confirm_run", "run_baseline", "score"],
    "module3_plan": ["make_plan", "run_pipeline"],
}
STATUS = {}


def _pick(module, name):
    def call(*args, **kwargs):                      # looked up on first use, so modules can import each other's work
        fn = None
        if find_spec(module) and find_spec(f"{module}.api"):
            fn = getattr(importlib.import_module(f"{module}.api"), name, None)
        STATUS[name] = "real" if fn else "FAKE"
        return (fn or getattr(fakes, name))(*args, **kwargs)
    call.__name__ = name
    return call


for _m, _names in OWNERS.items():
    for _n in _names:
        globals()[_n] = _pick(_m, _n)


def status():
    """Which functions are real right now. Show this on screen while building."""
    out = {}
    for module, names in OWNERS.items():
        api = importlib.import_module(f"{module}.api") if find_spec(module) and find_spec(f"{module}.api") else None
        for n in names:
            out[n] = "real" if api and hasattr(api, n) else "FAKE"
    return out
