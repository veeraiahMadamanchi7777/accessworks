"""How far is the planner from the provably best set? Small cases only, because the exact search grows very fast.

Fixed before the first run: made-up cities 200-223 (not used elsewhere), days from the start until 12 elevators have
failed, budgets 2, 3 and 4. Writes docs/gap.json.

The first run found no gap at all in 75 "repairs" cases, because elevators there seldom fail together. "New elevators" was
then added, with its rules also fixed before it ran, as a harder test: in cities 200-223, stations drawn at random lose all
their elevators until 9 to 12 are missing, and the planner chooses which to build. One is often worthless without another.
"""
import json
import random
import sys
from datetime import date, timedelta
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
from accessworks.model import load_network, network_from_dict
from accessworks.optimize import Problem, gap
from accessworks.replay import build_slots
from accessworks.router import Router
from fixtures.gridport import make_city, periods

CITIES, BUDGETS, MOST = range(200, 224), (2, 3, 4), 12


def solve(name, problem):
    rows = []
    for k in BUDGETS:
        best = problem.exact(k)
        rows.append(dict(case=name, candidates=len(problem.candidates), budget=k, exact=best.value.restored,
                         **{m: getattr(problem, m)(k).value.restored for m in ("greedy_single", "greedy_bundle")},
                         **{m + "_gap": gap(best, getattr(problem, m)(k)) for m in ("greedy_single", "greedy_bundle")}))
    return rows


def city(c):
    net = network_from_dict(make_city(c))
    router, days, problem = Router(net), list(periods()[0]), None
    for n in range(1, len(days) + 1):
        bigger = Problem(router, build_slots(net, days[:n]))
        if len(bigger.candidates) > MOST:
            break
        problem = bigger
    return solve(f"Gridport {c}", problem) if problem and problem.candidates else []


def upgrades(c):
    raw, rand = make_city(c), random.Random(c)
    at = {}
    for e in raw["elevators"]:
        at.setdefault(e["station"], []).append(e)
    stations, missing = sorted(at), []
    rand.shuffle(stations)
    for s in stations:
        if len(missing) < 9 and len(missing) + len(at[s]) <= MOST:
            missing += at[s]
    for e in missing:
        e["status"] = "proposed"
    raw["outages"] = []
    net = network_from_dict(raw)
    return solve(f"Gridport {c}, new elevators", Problem(Router(net), build_slots(net, periods()[0][:1])))


def summary(rows):
    out = {"cases": len(rows)}
    for m in ("greedy_single", "greedy_bundle"):
        gaps = [r[m + "_gap"] for r in rows]
        out[m] = dict(exactly_best=sum(g < 1e-9 for g in gaps), mean_gap=sum(gaps) / len(gaps), worst_gap=max(gaps))
    return out


def main():
    with Pool(4) as pool:
        rows, built = ([r for part in pool.map(f, CITIES, chunksize=1) for r in part] for f in (city, upgrades))
    net = load_network(ROOT / "fixtures" / "harbor.json")
    rows += solve("Harbor City", Problem(Router(net), build_slots(net, [date(2030, 1, 1) + timedelta(i) for i in range(10)])))
    out = {"repairs": summary(rows), "new elevators": summary(built)}
    print(json.dumps(out, indent=1))
    (ROOT / "docs" / "gap.json").write_text(json.dumps(dict(summary=out, rows=rows + built), indent=1) + "\n")


if __name__ == "__main__":
    main()
