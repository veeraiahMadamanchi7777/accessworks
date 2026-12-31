"""Earliest-arrival routing: vectorised connection scan, plus one-journey traces."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from accessworks.model import Network
from accessworks.paths import INF, Components, WalkTables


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
    ALIGHTS_KEPT = 200_000_000  # bytes of arrival tables kept as starting points for nearby states
    WALKS_KEPT = 8  # walk tables are large; results are small and all kept
    SCANS_KEPT = 500  # about one New York state's worth of origins

    def __init__(self, net: Network):
        self.net = net
        self._eval_cache: dict[frozenset[str], Result] = {}
        self._walk_cache: dict[tuple[frozenset[str], bool], WalkTables] = {}
        self._scans: dict[tuple, tuple] = {}
        self._traced: dict[tuple[int, int], list[dict]] = {}
        self._components = Components(net)
        self._alights: dict[frozenset[str], np.ndarray] = {}  # state -> arrival table; least recently used first
        self._hops: _HopTable | None = None
        self._columns: tuple | None = None  # how demand records map onto origins, times and destinations
        self._leaving: dict[int, list] | None = None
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
            cached = self._components.walks(state, optimistic)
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
        if self._columns is None:
            col_index: dict[tuple[str, int], int] = {}
            for d in demand:
                col_index.setdefault((d.origin, d.depart), len(col_index))
            order = {s: i for i, s in enumerate(self._street_nodes_of)}
            self._columns = (col_index, order, np.array([col_index[d.origin, d.depart] for d in demand]),
                             np.array([order.get(d.destination, -1) for d in demand]))
        col_index, order, column_of, row_of = self._columns
        n_cols, n_plat = len(col_index), len(walks.platforms)
        departs = np.array([dep for _, dep in col_index], dtype=np.int32)
        limits = departs + np.int32(self.net.settings.max_journey_minutes * 60)
        streets = {s: [walks.street_index[n] for n in ids] for s, ids in self._street_nodes_of.items()}
        station_of = {i: s for s, own in streets.items() for i in own}
        ready = np.full((n_plat, n_cols), INF, dtype=np.int32)  # when each platform can be reached without a train
        for (origin, dep), c in col_index.items():
            if streets.get(origin):
                ready[:, c] = np.minimum(dep + walks.street_plat[streets[origin]].min(axis=0), INF)
        near = None if optimistic else self._closest(state)
        if near is None:
            alight = self._scan(walks, hops, ready, departs, limits)
        else:
            old_state, kept = near
            alight = kept.copy()
            starts, onward = self._components.shorter(old_state, state)
            origins = {station_of[i] for i in starts}
            stale = self._improved_by_walks(onward, alight, limits)
            stale |= np.array([origin in origins for origin, _ in col_index], dtype=bool)
            stale = np.flatnonzero(stale)
            if stale.size:
                alight[:, stale] = self._scan(walks, hops, ready[:, stale], departs[stale], limits[stale])
        if not optimistic:
            self._alights[state] = alight
            while len(self._alights) > max(2, self.ALIGHTS_KEPT // max(alight.nbytes, 1)):
                self._alights.pop(next(iter(self._alights)))

        # best arrival at every station's streets, for every column
        reach = np.full((len(streets), n_cols), INF, dtype=np.int32)
        for s, i in order.items():
            if n_plat:
                exit_walk = walks.plat_street[:, streets[s]].min(axis=1)
                p = np.flatnonzero(exit_walk < INF)
                if p.size:
                    reach[i] = (alight[p] + exit_walk[p][:, None]).min(axis=0)
        for (origin, dep), c in col_index.items():
            if streets.get(origin):
                on_foot = walks.street_street[streets[origin]].min(axis=0)
                for street in np.flatnonzero(on_foot < INF).tolist():
                    i = order[station_of[street]]
                    reach[i, c] = min(int(reach[i, c]), dep + int(on_foot[street]))
        reach[reach > limits] = INF
        known = row_of >= 0
        out[known] = reach[row_of[known], column_of[known]]
        return out

    def _closest(self, state: frozenset[str]):
        """The kept table for the state with the fewest extra elevators out, if any."""
        best = min((k for k in self._alights if k > state), key=len, default=None)
        if best is None:
            return None
        found = self._alights[best] = self._alights.pop(best)  # now the most recently used
        return best, found

    def _improved_by_walks(self, onward: dict, alight: np.ndarray, limits: np.ndarray) -> np.ndarray:
        """Columns whose arrival times could get earlier through new or shorter walks between platforms.

        `onward` gives, per platform walked to, the platforms walked from and the seconds.

        Arrival times that no single trip can beat are the true earliest ones, so the other columns need no new scan.
        """
        stale = np.zeros(alight.shape[1], dtype=bool)
        for q, walks in onward.items():
            at_q = np.min([alight[p] + seconds for p, seconds in walks], axis=0)
            for depart, stops, arrives in self._departures(q):
                can = (at_q <= depart) & ~stale
                if can.any():
                    better = (arrives < alight[stops]) & (arrives <= limits)
                    stale |= can & better.any(axis=0)
        return stale

    def _departures(self, platform: int):
        """Trips leaving a platform: time, platforms still to come, and arrival times there as a column."""
        if self._leaving is None:
            self._leaving = {}
            for trip in self.net.trips:
                stops = [self._plat_index[x.platform] for x in trip.stops]
                arrives = [x.arrive for x in trip.stops]
                for i, x in enumerate(trip.stops[:-1]):
                    self._leaving.setdefault(stops[i], []).append(
                        (x.depart, np.array(stops[i + 1:]), np.array(arrives[i + 1:], dtype=np.int32)[:, None]))
        return self._leaving.get(platform, ())

    def _scan(self, walks, hops, ready, departs, limits) -> np.ndarray:
        """Earliest arrival by train at every platform (rows) for every origin and departure time (columns)."""
        n_plat, n_cols = ready.shape
        change = np.int32(self.net.settings.change_seconds)
        start = int(np.searchsorted(hops.dep_time, departs.min(), side="left"))
        end = int(np.searchsorted(hops.dep_time, limits.max(), side="right"))
        columns = (hops.dep_plat[start:end].tolist(), hops.arr_plat[start:end].tolist(),
                   hops.dep_time[start:end].tolist(), hops.arr_time[start:end].tolist(), hops.trip[start:end].tolist())
        if n_cols <= 12:  # plain loops beat numpy on narrow tables
            near = walks.near()
            out = [self._scan_one(near, columns, ready[:, c].tolist(), int(limits[c])) for c in range(n_cols)]
            return np.array(out, dtype=np.int32).T
        walk_ready = ready.copy()
        alight = np.full((n_plat, n_cols), INF, dtype=np.int32)
        onboard: dict[int, np.ndarray] = {}
        # From each platform, only the few platforms that can be walked to are touched.
        near, away = [], []
        for p in range(n_plat):
            row = walks.plat_plat[p]
            q = np.flatnonzero(row < INF)
            q = q[q != p]
            near.append(q)
            away.append(row[q][:, None])
        for dep_p, arr_p, dt, at, trip in zip(*columns):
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
        return alight

    def _scan_one(self, near, columns, walk_ready: list[int], limit: int) -> list[int]:
        change = self.net.settings.change_seconds
        alight = [int(INF)] * len(walk_ready)
        onboard = set()
        for dep_p, arr_p, dt, at, trip in zip(*columns):
            if trip not in onboard:
                if walk_ready[dep_p] > dt and alight[dep_p] + change > dt:
                    continue
                onboard.add(trip)
            if at < alight[arr_p] and at <= limit:
                alight[arr_p] = at
                for q, seconds in near[arr_p]:
                    if at + seconds < walk_ready[q]:
                        walk_ready[q] = at + seconds
        return alight

    def trace(self, demand_id, state):
        key = frozenset(state)
        k = self._position[demand_id]
        result = self.evaluate(key)
        if not result.ok[k]:
            return None
        arrive = int(result.arrive[k])
        # A route found for another state is still an earliest one here if its elevators work and the arrival is the same.
        for built in self._traced.get((k, arrive), ()):
            if key.isdisjoint(built["elevators"]):
                return built
        built = self._trace_one(self.net.demand[k], key, arrive)
        if built is None:
            raise AssertionError(f"{demand_id}: the traced route disagrees with the timetable scan")
        self._traced.setdefault((k, arrive), []).append(built)
        return built

    def _scan_from(self, origin: str, depart: int, state: frozenset[str]):
        """One rider's scan with parent pointers. Reused for every destination of the same origin, time and state."""
        key = (origin, depart, state)
        found = self._scans.get(key)
        if found is not None:
            return found
        walks = self._walks(state, optimistic=False)
        hops = self._hop_table(walks)
        change = self.net.settings.change_seconds
        limit = depart + self.net.settings.max_journey_minutes * 60
        near = walks.near()
        n = len(walks.platforms)
        inf = int(INF)
        walk_ready, alight = [inf] * n, [inf] * n
        walk_parent: list[tuple | None] = [None] * n  # ("origin", street) or ("alight", platform), depart, arrive
        alight_parent: list[tuple | None] = [None] * n  # trip, boarding stop, alighting stop
        onboard: dict[int, tuple[int, str]] = {}  # trip -> boarding stop, "walk" or "stay"
        for street in self._street_nodes_of.get(origin, ()):
            row = walks.street_plat[walks.street_index[street]]
            for p in np.flatnonzero(row < INF).tolist():
                arrive = depart + int(row[p])
                if arrive < walk_ready[p]:
                    walk_ready[p] = arrive
                    walk_parent[p] = ("origin", street, depart, arrive)
        start = int(np.searchsorted(hops.dep_time, depart, side="left"))
        end = int(np.searchsorted(hops.dep_time, limit, side="right"))
        for dep_p, arr_p, dt, at, trip, a, b in zip(*(x[start:end].tolist() for x in (
                hops.dep_plat, hops.arr_plat, hops.dep_time, hops.arr_time, hops.trip, hops.from_stop, hops.to_stop))):
            if trip not in onboard:
                if walk_ready[dep_p] <= dt:
                    onboard[trip] = (a, "walk")
                elif alight[dep_p] + change <= dt:
                    onboard[trip] = (a, "stay")
                else:
                    continue
            if at < alight[arr_p] and at <= limit:
                alight[arr_p] = at
                alight_parent[arr_p] = (trip, onboard[trip][0], b)
                for q, seconds in near[arr_p]:
                    if at + seconds < walk_ready[q]:
                        walk_ready[q] = at + seconds
                        walk_parent[q] = ("alight", arr_p, at, at + seconds)
        while len(self._scans) >= self.SCANS_KEPT:
            self._scans.pop(next(iter(self._scans)))
        found = self._scans[key] = (walks, alight, walk_parent, alight_parent, onboard)
        return found

    def _trace_one(self, demand, state: frozenset[str], target: int):
        walks, alight, walk_parent, alight_parent, onboard = self._scan_from(demand.origin, demand.depart, state)
        platforms = walks.platforms
        best_dest, dest_parent = int(INF), None
        for ds in self._street_nodes_of.get(demand.destination, ()):
            di = walks.street_index[ds]
            for street in self._street_nodes_of.get(demand.origin, ()):
                dist = int(walks.street_street[walks.street_index[street], di])
                if dist < INF and demand.depart + dist < best_dest:
                    best_dest = demand.depart + dist
                    dest_parent = ("walk", street, ds, walks.path(street, ds) or (), demand.depart, best_dest)
            for p in np.flatnonzero(walks.plat_street[:, di] < INF).tolist():
                arrive = alight[p] + int(walks.plat_street[p, di])
                if arrive < best_dest:
                    best_dest = arrive
                    dest_parent = ("alight", p, ds, walks.path(platforms[p], ds) or (), alight[p], arrive)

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
            reconstruct_board(board_plat, onboard[trip_i][1], trip.stops[board_stop].depart)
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
                _, street, dep, arr = parent
                add_walk(walks.path(street, platforms[p]) or (), dep, arr)
                return
            _, from_p, dep, arr = parent
            reconstruct_alight(from_p)
            add_walk(walks.path(platforms[from_p], platforms[p]) or (), dep, arr)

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
