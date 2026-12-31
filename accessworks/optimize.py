"""Value of a repair set, exact search, and greedy planners."""

from __future__ import annotations

import multiprocessing
from datetime import date, datetime, timedelta
from typing import NamedTuple

import numpy as np

from accessworks.router import IMPOSSIBLE, Router


class Value(NamedTuple):
    restored: float
    minutes_saved: float


class Plan(NamedTuple):
    method: str
    chosen: tuple
    steps: list
    cost: float
    value: Value


def _round6(value: float) -> float:
    return round(float(value), 6)


def _value_key(value: Value) -> tuple[float, float]:
    return (_round6(value.restored), _round6(value.minutes_saved))


def _strictly_worse(bound: Value, best: Value) -> bool:
    br, bm = _value_key(bound)
    er, em = _value_key(best)
    return (br, bm) < (er, em)


def _better_plan(value: Value, cost: float, ids: tuple, best_value: Value, best_cost: float, best_ids: tuple) -> bool:
    vr, vm = _value_key(value)
    br, bm = _value_key(best_value)
    if (vr, vm) != (br, bm):
        return (vr, vm) > (br, bm)
    if cost != best_cost:
        return cost < best_cost
    return ids < best_ids


def _iso(day) -> str:
    if isinstance(day, str):
        return day
    if isinstance(day, datetime):
        return day.date().isoformat()
    if isinstance(day, date):
        return day.isoformat()
    return str(day)


def _as_date(day):
    if isinstance(day, datetime):
        return day.date()
    if isinstance(day, date):
        return day
    if isinstance(day, str):
        return date.fromisoformat(day)
    return day


def _covers(outage, instant: datetime) -> bool:
    if instant < outage.start:
        return False
    if outage.end is None:
        return True
    return instant < outage.end


_shared = None  # the Problem that worker processes copy when they start


def _score_slot(job):
    index, sets = job
    return [_shared._slot_value(index, repaired) for repaired in sets]


class Problem:
    def __init__(self, router: Router, slots, costs=None, workers=1):
        """`workers` above 1 scores sets in that many processes. The answers are the same, only sooner."""
        self.workers = workers
        self._pool = None
        self.router = router
        self.net = router.net
        self.slots = list(slots)
        self.costs = {e.id: float(e.cost) for e in self.net.elevators}
        if costs:
            self.costs.update({k: float(v) for k, v in costs.items()})
        unavailable = set()
        for slot in self.slots:
            unavailable |= set(slot.state)
        self.candidates = sorted(unavailable)
        n = len(self.net.demand)
        self._riders = np.fromiter((d.riders for d in self.net.demand), dtype=np.float64, count=n)
        self._departs = np.fromiter((d.depart for d in self.net.demand), dtype=np.int32, count=n)
        self._masks = [self._departs == np.int32(slot.depart) for slot in self.slots]
        self._before = [router.evaluate(slot.state) for slot in self.slots]
        self._value_cache: dict[frozenset, Value] = {}
        self._slot_cache: dict[tuple[int, frozenset], Value] = {}
        self._elevator = {e.id: e for e in self.net.elevators}
        self._link = {lk.id: lk for lk in self.net.links}
        self._outages_by_elev: dict[str, list] = {}
        for outage in self.net.outages:
            self._outages_by_elev.setdefault(outage.elevator, []).append(outage)
        self._bundle_groups: dict[frozenset, float] | None = None

    def _cost(self, ids) -> float:
        return float(sum(self.costs[e] for e in ids))

    def _slot_value(self, index: int, repaired: frozenset) -> Value:
        key = (index, repaired)
        cached = self._slot_cache.get(key)
        if cached is not None:
            return cached
        slot = self.slots[index]
        after = self.router.evaluate(slot.state - repaired)
        before = self._before[index]
        mask = self._masks[index]
        days = float(slot.days)
        was_ok = before.ok
        now_ok = after.ok
        restored_mask = mask & now_ok & ~was_ok
        both_mask = mask & was_ok & now_ok
        restored = float(self._riders[restored_mask].sum()) * days
        if both_mask.any():
            cut = (before.arrive[both_mask].astype(np.float64) - after.arrive[both_mask].astype(np.float64)) / 60.0
            minutes = float((self._riders[both_mask] * cut).sum()) * days
        else:
            minutes = 0.0
        value = Value(restored, minutes)
        self._slot_cache[key] = value
        return value

    def prepare(self, sets) -> None:
        """Score many sets at once in the worker processes, so that value() finds them ready."""
        if self.workers < 2:
            return
        jobs = []
        for i, slot in enumerate(self.slots):
            todo = {part for R in sets if (part := frozenset(R) & slot.state) and (i, part) not in self._slot_cache}
            # Larger sets last: each can start from the arrival times of a smaller one.
            jobs.append((i, sorted(todo, key=lambda part: (len(part), sorted(part)))))
        jobs = sorted((j for j in jobs if j[1]), key=lambda j: -len(j[1]))
        if sum(len(j[1]) for j in jobs) < 2 * self.workers:
            return
        if self._pool is None:
            global _shared
            _shared = self
            self._pool = multiprocessing.get_context("fork").Pool(self.workers)
            _shared = None
        for (i, parts), values in zip(jobs, self._pool.map(_score_slot, jobs, chunksize=1)):
            self._slot_cache.update({(i, part): value for part, value in zip(parts, values)})

    def value(self, R) -> Value:
        key = frozenset(R)
        cached = self._value_cache.get(key)
        if cached is not None:
            return cached
        restored = 0.0
        minutes = 0.0
        for i, slot in enumerate(self.slots):
            part = self._slot_value(i, key & slot.state)
            restored += part.restored
            minutes += part.minutes_saved
        result = Value(restored, minutes)
        self._value_cache[key] = result
        return result

    def _outages_for(self, elevator: str, slot) -> list:
        if not slot.dates:
            return []
        records = self._outages_by_elev.get(elevator, [])
        covering = []
        for day in slot.dates:
            instant = datetime.combine(_as_date(day), datetime.min.time()) + timedelta(seconds=int(slot.depart))
            for outage in records:
                if outage not in covering and _covers(outage, instant):
                    covering.append(outage)
        return covering

    def rows(self, R, beyond=()) -> list[dict]:
        """Every journey that repairing R restores, with its route. `beyond` leaves out those that set restores already."""
        work, less = frozenset(R), frozenset(beyond)
        out = []
        for index, slot in enumerate(self.slots):
            repaired = work & slot.state
            if not repaired:
                continue
            after_state = slot.state - repaired
            after = self.router.evaluate(after_state)
            before = self._before[index]
            mask = self._masks[index]
            already = self.router.evaluate(slot.state - less).ok
            restored_idx = np.flatnonzero(mask & after.ok & ~before.ok & ~already)
            iso_dates = tuple(_iso(d) for d in slot.dates)
            for i in restored_idx.tolist():
                demand = self.net.demand[i]
                trace = self.router.trace(demand.id, after_state)
                used = set(trace["elevators"])
                needs = sorted(e for e in repaired if e in used)
                outage_ids = []
                end_kinds = []
                for elev in needs:
                    covering = self._outages_for(elev, slot)
                    if covering:
                        for rec in covering:
                            if rec.id not in outage_ids:
                                outage_ids.append(rec.id)
                                end_kinds.append(rec.end_kind)
                    elif self._elevator.get(elev) is not None and self._elevator[elev].status == "proposed":
                        if not self._outages_by_elev.get(elev):
                            token = f"proposed:{elev}"
                            if token not in outage_ids:
                                outage_ids.append(token)
                links = list(trace["links"])
                evidence = sorted({self._link[lid].evidence for lid in links})
                status_before = "impossible" if before.codes[i] == IMPOSSIBLE else "unknown"
                minutes_after = (int(after.arrive[i]) - int(demand.depart)) / 60.0
                out.append(
                    {
                        "demand": demand.id,
                        "origin": demand.origin,
                        "destination": demand.destination,
                        "riders": demand.riders,
                        "depart": slot.depart,
                        "days": slot.days,
                        "dates": iso_dates,
                        "restored": demand.riders * slot.days,
                        "status_before": status_before,
                        "needs": needs,
                        "outages": sorted(outage_ids),
                        "outage_end_kinds": sorted(set(end_kinds)),
                        "links": links,
                        "evidence": evidence,
                        "relies_on_inferred": bool(trace["relies_on_inferred"]),
                        "minutes_after": minutes_after,
                    }
                )
        return out

    def _plan(self, method: str, chosen, steps) -> Plan:
        ids = tuple(sorted(chosen))
        return Plan(method, ids, steps, self._cost(ids), self.value(ids))

    def exact(self, budget, max_candidates=20) -> Plan:
        if len(self.candidates) > max_candidates:
            raise ValueError("too many candidates for exact search")
        cands = self.candidates
        n = len(cands)
        costs = [self.costs[e] for e in cands]
        best_ids: tuple = ()
        best_value = self.value(())
        best_cost = 0.0

        def consider(chosen_idx):
            nonlocal best_ids, best_value, best_cost
            ids = tuple(cands[i] for i in chosen_idx)
            cost = self._cost(ids)
            value = self.value(ids)
            if _better_plan(value, cost, ids, best_value, best_cost, best_ids):
                best_ids, best_value, best_cost = ids, value, cost

        def dfs(i, chosen, cost):
            remaining = cands[i:]
            bound = self.value(frozenset(cands[j] for j in chosen) | frozenset(remaining))
            if _strictly_worse(bound, best_value):
                return
            if i == n:
                consider(chosen)
                return
            dfs(i + 1, chosen, cost)
            if cost + costs[i] <= budget:
                chosen.append(i)
                dfs(i + 1, chosen, cost + costs[i])
                chosen.pop()

        consider([])
        dfs(0, [], 0.0)
        steps = [
            {
                "added": best_ids,
                "cost": best_cost,
                "gain": best_value,
                "total": best_value,
            }
        ]
        return Plan("exact", best_ids, steps, best_cost, best_value)

    def _gain(self, chosen: frozenset, added) -> Value:
        before = self.value(chosen)
        after = self.value(chosen | frozenset(added))
        return Value(after.restored - before.restored, after.minutes_saved - before.minutes_saved)

    def _positive(self, gain: Value) -> bool:
        return _round6(gain.restored) > 0 or _round6(gain.minutes_saved) > 0

    def _rank_key(self, gain: Value, cost: float, ids: tuple):
        if cost <= 0:
            restored_ratio = gain.restored
            minutes_ratio = gain.minutes_saved
        else:
            restored_ratio = gain.restored / cost
            minutes_ratio = gain.minutes_saved / cost
        return (-restored_ratio, -minutes_ratio, cost, ids)

    def greedy_single(self, budget) -> Plan:
        chosen: list[str] = []
        steps = []
        remaining_budget = float(budget)
        leftover = list(self.candidates)
        while leftover:
            self.prepare([frozenset(chosen) | {e} for e in leftover if self.costs[e] <= remaining_budget])
            best = None
            for elev in leftover:
                cost = self.costs[elev]
                if cost > remaining_budget:
                    continue
                gain = self._gain(frozenset(chosen), (elev,))
                if not self._positive(gain):
                    continue
                key = self._rank_key(gain, cost, (elev,))
                if best is None or key < best[0]:
                    best = (key, elev, cost, gain)
            if best is None:
                break
            _, elev, cost, gain = best
            chosen.append(elev)
            leftover.remove(elev)
            remaining_budget -= cost
            total = self.value(chosen)
            steps.append({"added": (elev,), "cost": cost, "gain": gain, "total": total})
        return self._plan("greedy_single", chosen, steps)

    def _groups_from_traces(self) -> dict[frozenset, float]:
        if self._bundle_groups is not None:
            return self._bundle_groups
        all_repaired = frozenset(self.candidates)
        scored = []
        after_all = {}
        for index, slot in enumerate(self.slots):
            repaired_state = slot.state - all_repaired
            after_all[index] = self.router.evaluate(repaired_state)
            before = self._before[index]
            mask = self._masks[index]
            fixable = np.flatnonzero(mask & ~before.ok & after_all[index].ok)
            days = float(slot.days)
            for i in fixable.tolist():
                scored.append((self._riders[i] * days, index, i))
        scored.sort(reverse=True)
        groups: dict[frozenset, float] = {}
        for weight, index, i in scored[:400]:
            slot = self.slots[index]
            demand = self.net.demand[i]
            trace = self.router.trace(demand.id, slot.state - all_repaired)
            if trace is None:
                continue
            group = frozenset(e for e in trace["elevators"] if e in slot.state)
            if group:
                groups[group] = groups.get(group, 0.0) + float(weight)
        self._bundle_groups = groups
        return groups

    def greedy_bundle(self, budget) -> Plan:
        base_groups = self._groups_from_traces()
        chosen: list[str] = []
        steps = []
        remaining_budget = float(budget)
        while True:
            chosen_set = frozenset(chosen)
            remaining = [e for e in self.candidates if e not in chosen_set]
            current: dict[frozenset, float] = {}
            for group, weight in base_groups.items():
                reduced = frozenset(e for e in group if e not in chosen_set)
                if reduced:
                    current[reduced] = current.get(reduced, 0.0) + weight
            for elev in remaining:
                current.setdefault(frozenset({elev}), 0.0)
            options = []
            for group, weight in current.items():
                cost = self._cost(group)
                if not group or cost > remaining_budget:
                    continue
                options.append((group, weight, cost))
            if len(options) > 150:
                singles = [row for row in options if len(row[0]) == 1]
                bundles = [row for row in options if len(row[0]) > 1]
                bundles.sort(key=lambda row: row[1] / row[2] if row[2] else row[1], reverse=True)
                room = max(0, 150 - len(singles))
                options = singles + bundles[:room]
            self.prepare([chosen_set | group for group, _, _ in options])
            best = None
            for group, weight, cost in options:
                gain = self._gain(chosen_set, group)
                if not self._positive(gain):
                    continue
                ids = tuple(sorted(group))
                key = self._rank_key(gain, cost, ids)
                if best is None or key < best[0]:
                    best = (key, group, cost, gain, ids)
            if best is None:
                break
            _, group, cost, gain, ids = best
            chosen.extend(ids)
            remaining_budget -= cost
            total = self.value(chosen)
            steps.append({"added": ids, "cost": cost, "gain": gain, "total": total})
        return self._plan("greedy_bundle", chosen, steps)


def gap(exact, method) -> float:
    exact_restored = exact.restored if isinstance(exact, Value) else exact.value.restored
    method_restored = method.restored if isinstance(method, Value) else method.value.restored
    if exact_restored == 0:
        return 0.0
    return (exact_restored - method_restored) / exact_restored
