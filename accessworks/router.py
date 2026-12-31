"""Earliest-arrival routing: vectorised connection scan, plus one-journey traces."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from accessworks.model import Network
from accessworks.paths import INF, WalkTables, build_walks


@dataclass
class _HopTable:
    dep_plat: np.ndarray
    arr_plat: np.ndarray
    dep_time: np.ndarray
    arr_time: np.ndarray
    trip: np.ndarray
    from_stop: np.ndarray
    to_stop: np.ndarray


def _build_hops(network: Network, plat_index: dict[str, int]) -> _HopTable:
    rows = []
    for t_i, trip in enumerate(network.trips):
        for i in range(len(trip.stops) - 1):
            a, b = trip.stops[i], trip.stops[i + 1]
            rows.append((a.depart, b.arrive, plat_index[a.platform], plat_index[b.platform], t_i, i, i + 1))
    rows.sort()
    n = len(rows)
    dep_time = np.empty(n, dtype=np.int32)
    arr_time = np.empty(n, dtype=np.int32)
    dep_plat = np.empty(n, dtype=np.int32)
    arr_plat = np.empty(n, dtype=np.int32)
    trip = np.empty(n, dtype=np.int32)
    from_stop = np.empty(n, dtype=np.int32)
    to_stop = np.empty(n, dtype=np.int32)
    for i, (dt, at, dp, ap, ti, fs, ts) in enumerate(rows):
        dep_time[i] = dt
        arr_time[i] = at
        dep_plat[i] = dp
        arr_plat[i] = ap
        trip[i] = ti
        from_stop[i] = fs
        to_stop[i] = ts
    return _HopTable(dep_plat, arr_plat, dep_time, arr_time, trip, from_stop, to_stop)


IMPOSSIBLE, UNKNOWN, ACCESSIBLE = 0, 1, 2
NAMES = ("impossible", "unknown", "accessible")


class Result:
    """Answers for every demand record, in the order of net.demand.

    `ok` (accessible), `codes` and `arrive` are arrays for bulk work; `status` and `minutes` are the same facts by
    demand id. Telling "unknown" from "impossible" needs a second scan, done only when somebody asks.
    """

    def __init__(self, net: Network, arrive: np.ndarray, optimistic):
        self._net, self.arrive, self._optimistic, self._codes = net, arrive, optimistic, None
        self.ok = arrive < INF

    @property
    def codes(self) -> np.ndarray:
        if self._codes is None:
            self._codes = np.where(self.ok, ACCESSIBLE, np.where(self._optimistic() < INF, UNKNOWN, IMPOSSIBLE)).astype(np.int8)
        return self._codes

    @property
    def status(self) -> dict[str, str]:
        return {d.id: NAMES[c] for d, c in zip(self._net.demand, self.codes)}

    @property
    def minutes(self) -> dict[str, float | None]:
        return {d.id: (int(a) - d.depart) / 60.0 if c == ACCESSIBLE else None
                for d, c, a in zip(self._net.demand, self.codes, self.arrive)}


class Router:
    WALKS_KEPT = 8  # walk tables are large; results are small and all kept

    def __init__(self, net: Network):
        self.net = net
        self._eval_cache: dict[frozenset[str], Result] = {}
        self._walk_cache: dict[tuple[frozenset[str], bool], WalkTables] = {}
        self._hops: _HopTable | None = None
        self._plat_index: dict[str, int] | None = None
        self._street_nodes_of = {}
        for node in net.nodes:
            if node.kind == "street":
                self._street_nodes_of.setdefault(node.station, []).append(node.id)
        self._position = {d.id: i for i, d in enumerate(net.demand)}
        self._node = {n.id: n for n in net.nodes}
        self._link = {lk.id: lk for lk in net.links}
        self._trip = {t.id: t for t in net.trips}

    def _walks(self, state: frozenset[str], optimistic: bool) -> WalkTables:
        key = (state, optimistic)
        cached = self._walk_cache.get(key)
        if cached is None:
            cached = build_walks(self.net, state, optimistic)
            while len(self._walk_cache) >= self.WALKS_KEPT:
                self._walk_cache.pop(next(iter(self._walk_cache)))
            self._walk_cache[key] = cached
        return cached

    def _hop_table(self, walks: WalkTables) -> _HopTable:
        if self._hops is None or self._plat_index != walks.plat_index:
            self._hops = _build_hops(self.net, walks.plat_index)
            self._plat_index = walks.plat_index
        return self._hops

    def evaluate(self, state) -> Result:
        key = frozenset(state)
        cached = self._eval_cache.get(key)
        if cached is not None:
            return cached
        result = self._eval_cache[key] = Result(self.net, self._arrivals(key, optimistic=False),
                                                lambda: self._arrivals(key, optimistic=True))
        return result

    def _arrivals(self, state: frozenset[str], optimistic: bool) -> np.ndarray:
        """Arrival second per demand record; INF when there is no journey within the time limit."""
        demand = self.net.demand
        out = np.full(len(demand), INF, dtype=np.int32)
        if not demand:
            return out
        walks = self._walks(state, optimistic)
        hops = self._hop_table(walks)
        col_index: dict[tuple[str, int], int] = {}
        for d in demand:
            col_index.setdefault((d.origin, d.depart), len(col_index))
        n_cols, n_plat = len(col_index), len(walks.platforms)
        change = np.int32(self.net.settings.change_seconds)
        departs = np.array([dep for _, dep in col_index], dtype=np.int32)
        limits = departs + np.int32(self.net.settings.max_journey_minutes * 60)

        walk_ready = np.full((n_plat, n_cols), INF, dtype=np.int32)
        alight = np.full((n_plat, n_cols), INF, dtype=np.int32)
        streets = {s: [walks.street_index[n] for n in ids] for s, ids in self._street_nodes_of.items()}
        for (origin, dep), c in col_index.items():
            if streets.get(origin):
                walk_ready[:, c] = np.minimum(dep + walks.street_plat[streets[origin]].min(axis=0), INF)

        start = int(np.searchsorted(hops.dep_time, departs.min(), side="left"))
        end = int(np.searchsorted(hops.dep_time, limits.max(), side="right"))
        onboard: dict[int, np.ndarray] = {}
        # From each platform, only the few platforms that can be walked to are touched.
        near, away = [], []
        for p in range(n_plat):
            row = walks.plat_plat[p]
            q = np.flatnonzero(row < INF)
            q = q[q != p]
            near.append(q)
            away.append(row[q][:, None])
        columns = zip(hops.dep_plat[start:end].tolist(), hops.arr_plat[start:end].tolist(),
                      hops.dep_time[start:end].tolist(), hops.arr_time[start:end].tolist(), hops.trip[start:end].tolist())
        for dep_p, arr_p, dt, at, trip in columns:
            riding = (walk_ready[dep_p] <= dt) | (alight[dep_p] <= dt - change)
            before = onboard.get(trip)
            if before is not None:
                riding |= before
            onboard[trip] = riding
            improved = riding & (at < alight[arr_p]) & (at <= limits)
            if not improved.any():
                continue
            alight[arr_p][improved] = at
            if near[arr_p].size:
                # `at` only applies to improved columns; the others get INF, which changes nothing.
                then = np.where(improved, at, INF)
                walk_ready[near[arr_p]] = np.minimum(walk_ready[near[arr_p]], then + away[arr_p])

        # best arrival at every station's streets, for every column
        reach = np.full((len(streets), n_cols), INF, dtype=np.int32)
        order = {s: i for i, s in enumerate(streets)}
        for s, i in order.items():
            if n_plat:
                exit_walk = walks.plat_street[:, streets[s]].min(axis=1)
                p = np.flatnonzero(exit_walk < INF)
                if p.size:
                    reach[i] = (alight[p] + exit_walk[p][:, None]).min(axis=0)
        for (origin, dep), c in col_index.items():
            if streets.get(origin):
                on_foot = walks.street_street[streets[origin]].min(axis=0)
                for s, i in order.items():
                    reach[i, c] = min(int(reach[i, c]), dep + int(on_foot[streets[s]].min()))
        reach[reach > limits] = INF
        for k, d in enumerate(demand):
            if d.destination in order:
                out[k] = reach[order[d.destination], col_index[d.origin, d.depart]]
        return out

    def trace(self, demand_id, state):
        key = frozenset(state)
        k = self._position[demand_id]
        result = self.evaluate(key)
        if not result.ok[k]:
            return None
        built = self._trace_one(self.net.demand[k], key, int(result.arrive[k]))
        if built is None:
            raise AssertionError(f"{demand_id}: the traced route disagrees with the timetable scan")
        return built

    def _trace_one(self, demand, state: frozenset[str], target: int):
        walks = self._walks(state, optimistic=False)
        hops = self._hop_table(walks)
        n_plat = len(walks.platforms)
        n_trip = len(self.net.trips)
        change = self.net.settings.change_seconds
        limit = demand.depart + self.net.settings.max_journey_minutes * 60
        platforms = walks.platforms

        walk_ready = [INF] * n_plat
        alight = [INF] * n_plat
        onboard = [False] * n_trip
        # walk parent: ('origin', street, links) or ('alight', plat_index, links)
        walk_parent: list[tuple | None] = [None] * n_plat
        # alight parent: (trip_index, board_stop, alight_stop)
        alight_parent: list[tuple | None] = [None] * n_plat
        trip_board_stop = [-1] * n_trip
        trip_board_via: list[str | None] = [None] * n_trip

        origin_streets = [s for s in self._street_nodes_of.get(demand.origin, ()) if s in walks.street_index]
        dest_streets = [s for s in self._street_nodes_of.get(demand.destination, ()) if s in walks.street_index]

        best_dest = INF
        dest_parent = None  # ('walk', street_o, street_d) or ('alight', plat, street_d)

        for street in origin_streets:
            si = walks.street_index[street]
            for p, plat in enumerate(platforms):
                dist = int(walks.street_plat[si, p])
                if dist >= INF:
                    continue
                arrive = demand.depart + dist
                if arrive < walk_ready[p]:
                    walk_ready[p] = arrive
                    seq = walks.path(street, plat) or ()
                    walk_parent[p] = ("origin", street, seq, demand.depart, arrive)
            for ds in dest_streets:
                dist = int(walks.street_street[si, walks.street_index[ds]])
                if dist >= INF:
                    continue
                arrive = demand.depart + dist
                if arrive < best_dest:
                    best_dest = arrive
                    dest_parent = ("walk", street, ds, walks.path(street, ds) or (), demand.depart, arrive)

        if hops.dep_time.size:
            start = int(np.searchsorted(hops.dep_time, demand.depart, side="left"))
            end = int(np.searchsorted(hops.dep_time, limit, side="right"))
        else:
            start = end = 0

        for h in range(start, end):
            dep_p = int(hops.dep_plat[h])
            arr_p = int(hops.arr_plat[h])
            dt = int(hops.dep_time[h])
            at = int(hops.arr_time[h])
            trip = int(hops.trip[h])
            if dt > limit or at > limit:
                continue
            can_board = walk_ready[dep_p] <= dt or alight[dep_p] + change <= dt
            if not onboard[trip] and can_board:
                onboard[trip] = True
                trip_board_stop[trip] = int(hops.from_stop[h])
                if walk_ready[dep_p] <= dt:
                    trip_board_via[trip] = "walk"
                else:
                    trip_board_via[trip] = "stay"
            if not onboard[trip]:
                continue
            if at < alight[arr_p]:
                alight[arr_p] = at
                alight_parent[arr_p] = (trip, trip_board_stop[trip], int(hops.to_stop[h]))
                for q in range(n_plat):
                    if q == arr_p:
                        continue
                    dist = int(walks.plat_plat[arr_p, q])
                    if dist >= INF:
                        continue
                    arrive_q = at + dist
                    if arrive_q < walk_ready[q]:
                        walk_ready[q] = arrive_q
                        seq = walks.path(platforms[arr_p], platforms[q]) or ()
                        walk_parent[q] = ("alight", arr_p, seq, at, arrive_q)
                for ds in dest_streets:
                    dist = int(walks.plat_street[arr_p, walks.street_index[ds]])
                    if dist >= INF:
                        continue
                    arrive_d = at + dist
                    if arrive_d < best_dest:
                        best_dest = arrive_d
                        dest_parent = (
                            "alight",
                            arr_p,
                            ds,
                            walks.path(platforms[arr_p], ds) or (),
                            at,
                            arrive_d,
                        )

        if dest_parent is None or best_dest != target:
            return None

        legs: list[dict] = []
        used_links: list[str] = []

        def add_walk(links, depart, arrive):
            if not links and depart == arrive:
                return
            legs.append({"type": "walk", "links": list(links), "depart": int(depart), "arrive": int(arrive)})
            used_links.extend(links)

        def reconstruct_alight(p: int) -> None:
            parent = alight_parent[p]
            if parent is None:
                raise RuntimeError("missing alight parent")
            trip_i, board_stop, alight_stop = parent
            trip = self.net.trips[trip_i]
            board_plat = walks.plat_index[trip.stops[board_stop].platform]
            reconstruct_board(board_plat, trip_board_via[trip_i], trip.stops[board_stop].depart)
            legs.append(
                {
                    "type": "ride",
                    "trip": trip.id,
                    "line": trip.line,
                    "from": trip.stops[board_stop].platform,
                    "to": trip.stops[alight_stop].platform,
                    "depart": trip.stops[board_stop].depart,
                    "arrive": trip.stops[alight_stop].arrive,
                }
            )

        def reconstruct_board(p: int, via: str | None, board_depart: int) -> None:
            if via == "stay":
                reconstruct_alight(p)
                return
            parent = walk_parent[p]
            if parent is None:
                raise RuntimeError("missing walk parent")
            if parent[0] == "origin":
                _, street, seq, dep, arr = parent
                add_walk(seq, dep, arr)
                return
            _, from_p, seq, dep, arr = parent
            reconstruct_alight(from_p)
            add_walk(seq, dep, arr)

        kind = dest_parent[0]
        if kind == "walk":
            _, street_o, street_d, seq, dep, arr = dest_parent
            add_walk(seq, dep, arr)
        else:
            _, p, street_d, seq, dep, arr = dest_parent
            reconstruct_alight(p)
            add_walk(seq, dep, arr)

        elevators = []
        inferred = False
        for lid in used_links:
            link = self._link[lid]
            if link.elevator:
                elevators.append(link.elevator)
            if link.evidence == "inferred":
                inferred = True

        arrive = legs[-1]["arrive"] if legs else demand.depart
        return {
            "arrive": int(arrive),
            "minutes": (arrive - demand.depart) / 60.0,
            "elevators": elevators,
            "links": used_links,
            "relies_on_inferred": inferred,
            "legs": legs,
        }
