"""python -m module1_think.demo_propose [--fresh]
Four scenarios, then the first try five times. With AI_CACHE=on in .env, saved answers in data/ai_cache.json
are replayed; --fresh (or AI_CACHE off) asks the AI again."""
import time

from shared.fakes import _load
from shared.shapes import CascadeWarning, Change, Fact, TravelTime
from module1_think import agents, ai
from module1_think.api import propose

F, T = _load("facts", Fact), _load("times", TravelTime)
W1 = _load("warnings_first_try", CascadeWarning)
NO_P1 = [Change(kind="remove_unit", target="police_1", note="Police team 1 is not available")]
F_OK = [f for f in F if f.name != "hospital_backup"] + [Fact(name="hospital_backup", value="confirmed",
                                                             source="question")]
SCENARIOS = [("1. First try", (F, T, [], [], [])),
             ("2. After EB_WHOLE rejected", (F, T, W1, ["EB_WHOLE"], [])),
             ("3. police_1 removed (after rejection)", (F, T, W1, ["EB_WHOLE"], NO_P1)),
             ("4. Hospital backup confirmed (first-try warnings)", (F_OK, T, W1, [], []))]
LIVE = ai.FRESH or not ai.cache_on()
PAUSE = 20 if LIVE else 0              # asking live: stay under the free-tier per-minute limit


def run(args):
    props = {p.option_id: p for p in propose(*args)}
    return props, list(agents.LAST_PICKS), dict(agents.LAST_RUN)


if __name__ == "__main__":
    print(f"live AI calls={LIVE}\n")
    for title, args in SCENARIOS:
        props, picks, status = run(args)
        print(f"=== {title}")
        for d in agents.DEPARTMENTS:
            print(f"  [{d}: {status.get(d)}]")
        for pk in picks:
            p = props.get(pk["option_id"])
            final = p.option_id if p else "(switched/removed by code)"
            print(f"  {pk['option_id']:10} {pk['unit']:11} main_reason={pk['main_reason']:16} "
                  f"{'TRUE ' if pk['true'] else 'FALSE'} needs={p.needs if p else '-'}")
            if p:
                print(f"      {p.reason}")
        time.sleep(PAUSE)
    print("=== First try x5")
    seen = []
    for i in range(5):
        props, picks, status = run(SCENARIOS[0][1])
        fb = {d: s for d, s in status.items() if s.startswith("fallback")}
        seen.append(tuple(sorted((p.option_id, p.unit) for p in props.values())))
        print(f"  run {i + 1}: " + " ".join(f"{pk['option_id']}/{pk['unit']}/{pk['main_reason']}"
                                           f"{'' if pk['true'] else '(FALSE)'}" for pk in picks))
        for d, s in fb.items():
            print(f"      {d} {s}")
        time.sleep(PAUSE)
    print("distinct choice sets:", len(set(seen)))
