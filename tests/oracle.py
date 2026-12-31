"""Independent reference answers, written without looking at the engine.

The engine scans the timetable in departure order for many riders at once. This runs one rider at a time
through a best-first search over (place, readiness) states, straight from SPEC section 3, on raw JSON.
"""
import heapq


def usable(link, state, optimistic):
    if link["kind"] == "stairs":
        return False
    if link["kind"] == "unknown" and not optimistic:
        return False
    return link["elevator"] is None or link["elevator"] not in state


class Oracle:
    def __init__(self, raw):
        self.raw = raw
        self.kind = {n["id"]: n["kind"] for n in raw["nodes"]}
        self.station = {n["id"]: n["station"] for n in raw["nodes"]}
        self.boardings = {}
        for t in raw["trips"]:
            for i, s in enumerate(t["stops"][:-1]):
                self.boardings.setdefault(s["platform"], []).append((s["depart"], t, i))

    def arrival(self, d, state, optimistic):
        nbr = {}
        for l in self.raw["links"]:
            if usable(l, state, optimistic):
                nbr.setdefault(l["from"], []).append((l["to"], l["seconds"]))
                nbr.setdefault(l["to"], []).append((l["from"], l["seconds"]))
        limit = d["depart"] + self.raw["settings"]["max_journey_minutes"] * 60
        heap = [(d["depart"], "ready", n) for n, k in self.kind.items()
                if k == "street" and self.station[n] == d["origin"]]
        heapq.heapify(heap)
        seen = set()
        while heap:
            t, mode, n = heapq.heappop(heap)
            if t > limit:
                return None
            if (mode, n) in seen:
                continue
            seen.add((mode, n))
            if self.kind[n] == "street" and self.station[n] == d["destination"]:
                return t
            for m, s in nbr.get(n, []):
                heapq.heappush(heap, (t + s, "ready", m))
            if mode == "alighted":
                heapq.heappush(heap, (t + self.raw["settings"]["change_seconds"], "ready", n))
            else:
                for dep, trip, i in self.boardings.get(n, []):
                    if dep >= t:
                        for s in trip["stops"][i + 1:]:
                            heapq.heappush(heap, (s["arrive"], "alighted", s["platform"]))
        return None

    def answer(self, d, state):
        a = self.arrival(d, state, False)
        if a is not None:
            return "accessible", (a - d["depart"]) / 60
        return ("unknown" if self.arrival(d, state, True) is not None else "impossible"), None


def best_set(raw, slots, candidates, costs, budget):
    """Plain enumeration of every affordable set. slots: [(depart, state, days)]."""
    o, memo = Oracle(raw), {}

    def ans(d, s):
        k = (d["id"], s)
        if k not in memo:
            memo[k] = o.answer(d, s)
        return memo[k]

    best = None
    for mask in range(1 << len(candidates)):
        pick = tuple(c for i, c in enumerate(candidates) if mask >> i & 1)
        cost = sum(costs[c] for c in pick)
        if cost > budget:
            continue
        restored = minutes = 0.0
        for dep, state, days in slots:
            for d in raw["demand"]:
                if d["depart"] != dep:
                    continue
                (a, x), (b, y) = ans(d, state), ans(d, state - set(pick))
                if b == "accessible":
                    if a != "accessible":
                        restored += days * d["riders"]
                    else:
                        minutes += days * d["riders"] * (x - y)
        key = (-round(restored, 6), -round(minutes, 6), cost, pick)
        if best is None or key < best[0]:
            best = (key, pick, restored, minutes)
    return best[1:]
