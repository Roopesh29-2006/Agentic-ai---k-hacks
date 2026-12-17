"""Records one run into data/replay.json so the screen's Replay button can play it back.
   python -m module3_plan.save_replay"""
import json
from datetime import datetime

from shared.fakes import _load
from shared.shapes import Fact
from .pipeline import DATA, compare_plans, dump_result, run_pipeline

if __name__ == "__main__":
    r = compare_plans(run_pipeline(_load("facts", Fact), [], "Replay operator"))
    out = dump_result(r)
    out["saved_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    out["about"] = "Recorded run of the sample story. Uses sample answers wherever the notices say so."
    (DATA / "replay.json").write_text(json.dumps(out, indent=1, default=str) + "\n", encoding="utf-8")
    print("saved", DATA / "replay.json", "status:", r["status"], "tries:", r["tries"])
