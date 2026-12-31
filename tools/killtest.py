"""Rehearsal of the kill test on made-up cities. The real one needs real stations checked by people.

Pass marks, fixed before the first run:
 A. 200 journeys over at least 30 stations, checked against tests/oracle.py: 98% right, none wrongly called accessible.
 B. Choose 5 repairs on days 1-60, score them on days 61-90, 20 cities: pooled restored journeys at least 1.2 times
    those from "busiest station first".
"""
import json
import random
import statistics
import sys
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from accessworks.baselines import busiest_station, hours_times_riders, longest_outage, random_mean
from accessworks.model import network_from_dict
from accessworks.optimize import Problem
from accessworks.replay import build_slots
from accessworks.router import Router
from fixtures.gridport import make_city, periods
from tests.oracle import Oracle

CITIES, K = range(100, 120), 5


def part_a():
    raw, r = make_city(999), random.Random(7)
    router, oracle = Router(network_from_dict(raw)), Oracle(raw)
    right = false_accessible = 0
    stations, kinds = set(), {}
    for _ in range(200):
        d = r.choice(raw["demand"])
        state = frozenset(e["id"] for e in raw["elevators"] if r.random() < .12)
        want, got = oracle.answer(d, state), router.evaluate(state)
        status = got.status[d["id"]]
        right += (status, got.minutes[d["id"]]) == want
        false_accessible += status == "accessible" != want[0]
        kinds[want[0]] = kinds.get(want[0], 0) + 1
        stations |= {d["origin"], d["destination"]}
    return dict(journeys=200, stations=len(stations), right=right, wrongly_accessible=false_accessible, truth=kinds,
                passed=right >= 196 and not false_accessible and len(stations) >= 30)


def one_city(c):
    net = network_from_dict(make_city(c))
    router = Router(net)
    train, test = (Problem(router, build_slots(net, p)) for p in periods())
    rand = random.Random(c)
    plans = dict(accessworks=train.greedy_bundle(K).chosen, single_greedy=train.greedy_single(K).chosen,
                 busiest_station=busiest_station(train, K).chosen, longest_outage=longest_outage(train, K).chosen,
                 hours_times_riders=hours_times_riders(train, K).chosen)
    score = {m: test.value(R).restored for m, R in plans.items()}
    score["random"] = statistics.mean(test.value(rand.sample(train.candidates, K)).restored for _ in range(50))
    score["hindsight_all"] = test.value(train.candidates).restored
    row = dict(city=c, broken_in_training=len(train.candidates), restored_in_held_out=score, chosen=plans,
               restored_in_training={m: train.value(R).restored for m, R in plans.items()})
    print(c, {k: round(v) for k, v in score.items()}, flush=True)
    return row


def part_b():
    with Pool(4) as pool:
        rows = pool.map(one_city, CITIES, chunksize=1)
    pooled = {m: sum(x["restored_in_held_out"][m] for x in rows) for m in rows[0]["restored_in_held_out"]}
    wins = {m: sum(x["restored_in_held_out"]["accessworks"] > x["restored_in_held_out"][m] for x in rows)
            for m in pooled if m not in ("accessworks", "hindsight_all")}
    ties = {m: sum(x["restored_in_held_out"]["accessworks"] == x["restored_in_held_out"][m] for x in rows) for m in wins}
    return dict(cities=len(rows), budget=K, pooled=pooled, accessworks_wins=wins, ties=ties, rows=rows,
                ratio_to_busiest=pooled["accessworks"] / pooled["busiest_station"] if pooled["busiest_station"] else None,
                passed=pooled["accessworks"] >= 1.2 * pooled["busiest_station"])


if __name__ == "__main__":
    out = dict(made_up=True, a=part_a())
    print(out["a"], flush=True)
    out["b"] = part_b()
    print({k: v for k, v in out["b"].items() if k != "rows"})
    (Path(__file__).parent.parent / "docs" / "killtest.json").write_text(json.dumps(out, indent=1) + "\n")
