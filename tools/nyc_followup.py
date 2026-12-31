"""Harder questions about docs/nyc_holdout.json, asked AFTER seeing it. Not a pre-planned test.

1. Many outages ran through both periods, so past outages partly give the answer away. Scored on failures that began on or
   after 26 November only, are the choices still good?
2. "Busiest station first" spent its budget on many elevators at a few hubs. What if it may take only one per station?
3. How much of the result is the single elevator at Flushing-Main St?
"""
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from accessworks.model import network_from_dict
from accessworks.nyc import build
from accessworks.optimize import Problem
from accessworks.replay import build_slots
from accessworks.router import Router
from nyc_holdout import CHOOSE, SCORE, weekdays

K, FROM = 10, "2026-11-26"


def main():
    held = json.loads((ROOT / "docs" / "nyc_holdout.json").read_text())
    raw, _ = build(ROOT / "data" / "nyc", date(2026, 11, 4), hours=(8,), departures_per_hour=1)
    net = network_from_dict(raw)
    fresh = network_from_dict(raw | {"outages": [o for o in raw["outages"] if o["start"] >= FROM]})
    router = Router(net)
    station = {e.id: e.station for e in net.elevators}
    plans = dict(held["budgets"][str(K)]["chosen"])
    broken = sorted(set().union(*(s.state for s in build_slots(net, weekdays(CHOOSE)))))
    riders = {}
    for d in net.demand:
        for s in (d.origin, d.destination):
            riders[s] = riders.get(s, 0) + d.riders
    days = {e: sum(s.days for s in build_slots(net, weekdays(CHOOSE)) if e in s.state) for e in broken}
    first = {}
    for e in sorted(broken, key=lambda e: (-riders.get(station[e], 0), -days[e], e)):
        first.setdefault(station[e], e)
    plans["busiest_one_per_station"] = list(first.values())[:K]
    everything = Problem(router, build_slots(net, weekdays(SCORE)))
    began_later = Problem(router, build_slots(fresh, weekdays(SCORE)))
    flushing = next(e.id for e in net.elevators if e.id == "EL414")
    out = {"after_the_fact": True, "budget": K, "plans": plans}
    for name, p in (("all_outages", everything), ("only_failures_that_began_later", began_later)):
        out[name] = {m: p.value(R).restored for m, R in plans.items()} | {"everything_repaired": p.value(p.candidates).restored}
    out["all_outages_without_flushing"] = {m: everything.value(set(R) - {flushing}).restored for m, R in plans.items()}
    print(json.dumps({k: v for k, v in out.items() if k != "plans"}, indent=1))
    (ROOT / "docs" / "nyc_followup.json").write_text(json.dumps(out, indent=1) + "\n")


if __name__ == "__main__":
    main()
