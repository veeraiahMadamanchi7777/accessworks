"""Simple ranking baselines that spend a budget on candidate elevators."""

from __future__ import annotations

import random

from accessworks.optimize import Plan, Problem, Value


def _station_riders(problem: Problem) -> dict[str, float]:
    riders = {s.id: 0.0 for s in problem.net.stations}
    for demand in problem.net.demand:
        riders[demand.origin] = riders.get(demand.origin, 0.0) + demand.riders
        riders[demand.destination] = riders.get(demand.destination, 0.0) + demand.riders
    return riders


def _outage_days(problem: Problem) -> dict[str, float]:
    days = {e: 0.0 for e in problem.candidates}
    for slot in problem.slots:
        for elev in slot.state:
            if elev in days:
                days[elev] += slot.days
    return days


def _affordable(problem: Problem, budget, order) -> list[str]:
    chosen, remaining = [], float(budget)
    for elev in order:
        if problem.costs[elev] <= remaining:
            chosen.append(elev)
            remaining -= problem.costs[elev]
    return chosen


def _walk(problem: Problem, budget, order, method: str) -> Plan:
    chosen = _affordable(problem, budget, order)
    problem.prepare([chosen[:i + 1] for i in range(len(chosen))])
    steps, before = [], problem.value(())
    for i, elev in enumerate(chosen):
        total = problem.value(chosen[:i + 1])
        gain = Value(total.restored - before.restored, total.minutes_saved - before.minutes_saved)
        steps.append({"added": (elev,), "cost": problem.costs[elev], "gain": gain, "total": total})
        before = total
    ids = tuple(sorted(chosen))
    return Plan(method, ids, steps, float(sum(problem.costs[e] for e in ids)), problem.value(ids))


def busiest_station(problem: Problem, budget) -> Plan:
    riders = _station_riders(problem)
    outage = _outage_days(problem)
    station = {e.id: e.station for e in problem.net.elevators}
    order = sorted(
        problem.candidates,
        key=lambda e: (-riders.get(station[e], 0.0), -outage[e], e),
    )
    return _walk(problem, budget, order, "busiest_station")


def longest_outage(problem: Problem, budget) -> Plan:
    outage = _outage_days(problem)
    order = sorted(problem.candidates, key=lambda e: (-outage[e], e))
    return _walk(problem, budget, order, "longest_outage")


def hours_times_riders(problem: Problem, budget) -> Plan:
    riders = _station_riders(problem)
    outage = _outage_days(problem)
    station = {e.id: e.station for e in problem.net.elevators}
    order = sorted(
        problem.candidates,
        key=lambda e: (-(outage[e] * riders.get(station[e], 0.0)), e),
    )
    return _walk(problem, budget, order, "hours_times_riders")


def random_mean(problem: Problem, budget, draws=200, seed=0) -> Value:
    rng = random.Random(seed)
    if draws <= 0:
        return Value(0.0, 0.0)
    drawn = []
    for _ in range(draws):
        order = list(problem.candidates)
        rng.shuffle(order)
        drawn.append(_affordable(problem, budget, order))
    problem.prepare(drawn)
    values = [problem.value(chosen) for chosen in drawn]
    return Value(sum(v.restored for v in values) / draws, sum(v.minutes_saved for v in values) / draws)
