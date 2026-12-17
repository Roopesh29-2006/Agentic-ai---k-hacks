"""Load the incident's playbook (data/playbooks.json) into the parts that plan and judge it.

Module 1's agents already pick only the jobs tagged for this incident (options.json "incidents").
The hazards, the far-hospital and remote-hold options and the SOP duties are read once at import,
from data/area.json, which only describes the fire story. So before each run we put this incident's
hazards and SOP duties into module 1's dicts and sets, in place (the same objects its functions
already hold). Fire uses data/area.json exactly as before.
"""
from module2_city import playbooks as pb


def activate(facts) -> str:
    import module1_think.agents as A
    import module1_think.judges as J

    kind = pb.kind_of(facts)
    hz = pb.hazards_for(facts)
    J.HZ.clear()
    J.HZ.update(hz)
    A.REMOTE_HOLD.clear()
    A.REMOTE_HOLD.update(hz.get("remote_hold_options", []))
    A.FAR_HOSPITAL.clear()
    A.FAR_HOSPITAL.update(hz.get("far_hospital_options", []))
    A.TRADE_OFFS.clear()
    A.TRADE_OFFS.update({**{o: "Slower, but the team is free afterwards: it does not have to stay." for o in A.REMOTE_HOLD},
                         **{o: "Longer trip, but that hospital's power is not at risk." for o in A.FAR_HOSPITAL}})
    A.SOP.clear()
    A.SOP.update({d: pb.sop_for(facts, d) for d in A.DEPARTMENTS})
    return kind
