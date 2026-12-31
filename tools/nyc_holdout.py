"""New York, weekday 8 a.m. journeys: choose elevators on autumn outages, score them on later ones.

Fixed before the first run: choose on 5 Oct to 25 Nov 2026, score on 30 Nov to 30 Dec 2026, weekdays, public holidays left
out; budget 10 is the headline, 5 and 20 are also shown. "Repair" here means: this elevator had stayed in service.
Ridership is one October 2026 Wednesday, 8 to 9 a.m., all riders. Timetable is Wednesday 4 November 2026.
"""
import json
import random
import statistics
import sys
import time
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
from accessworks.baselines import busiest_station, hours_times_riders, longest_outage
from accessworks.model import network_from_dict
from accessworks.nyc import build
from accessworks.optimize import Problem
from accessworks.replay import build_slots
from accessworks.router import Router

HOLIDAYS = {date(2026, 10, 12), date(2026, 11, 3), date(2026, 11, 11), date(2026, 11, 26), date(2026, 11, 27),
            date(2026, 12, 24), date(2026, 12, 25)}
CHOOSE, SCORE = (date(2026, 10, 5), date(2026, 11, 25)), (date(2026, 11, 30), date(2026, 12, 30))
BUDGETS = (5, 10, 20)


def weekdays(span):
    a, b = span
    return [d for i in range((b - a).days + 1) if (d := a + timedelta(i)).weekday() < 5 and d not in HOLIDAYS]


def main():
    t0 = time.time()
    raw, report = build(ROOT / "data" / "nyc", date(2026, 11, 4), hours=(8,), departures_per_hour=1)
    net = network_from_dict(raw)
    router = Router(net)
    train, test = (Problem(router, build_slots(net, weekdays(p)), workers=4) for p in (CHOOSE, SCORE))
    names = {s.id: s.name for s in net.stations}
    label = {e.id: f"{names[e.station]}: {e.label}" for e in net.elevators}
    base = router.evaluate(net.baseline_state)
    riders = {k: round(sum(d.riders for d, c in zip(net.demand, base.codes) if c == i))
              for i, k in enumerate(("impossible", "unknown", "accessible"))}
    print("riders per morning", riders, "candidates", len(train.candidates), flush=True)
    out = dict(source="New York, one weekday morning hour", choose=[str(d) for d in CHOOSE], score=[str(d) for d in SCORE],
               choose_days=len(weekdays(CHOOSE)), score_days=len(weekdays(SCORE)), riders_per_morning=riders,
               candidates=len(train.candidates), loader=report, budgets={})
    lost_all = test.value(test.candidates).restored
    out["lost_in_score_period"] = lost_all
    big = train.greedy_bundle(max(BUDGETS))
    print("greedy done", round(time.time() - t0), flush=True)
    for k in BUDGETS:
        plans = {"accessworks": train.greedy_bundle(k).chosen}
        for f in (busiest_station, longest_outage, hours_times_riders):
            plans[f.__name__] = f(train, k).chosen
        rand = random.Random(1)
        draws = [rand.sample(train.candidates, k) for _ in range(20)]
        test.prepare([*plans.values(), *draws])
        train.prepare(plans.values())
        score = {m: test.value(R).restored for m, R in plans.items()}
        score["random"] = statistics.mean(test.value(R).restored for R in draws)
        out["budgets"][k] = dict(restored_in_score_period=score, chosen=plans,
                                 restored_in_choose_period={m: train.value(R).restored for m, R in plans.items()})
        print(k, {m: round(v) for m, v in score.items()}, round(time.time() - t0), flush=True)
    out["ranked"] = [dict(elevators=s["added"], what=[label[e] for e in s["added"]],
                          restored_in_choose_period=s["gain"].restored) for s in big.steps]
    for r in out["ranked"]:
        print(round(r["restored_in_choose_period"]), r["elevators"], r["what"])
    (ROOT / "docs" / "nyc_holdout.json").write_text(json.dumps(out, indent=1) + "\n")


if __name__ == "__main__":
    main()
