"""Shortest step-free walks for one elevator state and accessibility mode."""

from __future__ import annotations

import heapq
from collections import defaultdict
from dataclasses import dataclass

import numpy as np

from accessworks.model import Link, Network

INF = np.int32(1_000_000_000)


def link_usable(link: Link, unavailable: frozenset[str], optimistic: bool) -> bool:
    if link.kind == "stairs":
        return False
    if link.kind == "unknown" and not optimistic:
        return False
    if link.elevator is not None and link.elevator in unavailable:
        return False
    return True


@dataclass(frozen=True)
class WalkTables:
    """Distances and reconstructing walks among street and platform nodes."""

    platforms: tuple[str, ...]
    streets: tuple[str, ...]
    plat_index: dict[str, int]
    street_index: dict[str, int]
    plat_plat: np.ndarray  # (P, P) int32
    plat_street: np.ndarray  # (P, S) int32
    street_plat: np.ndarray  # (S, P) int32
    street_street: np.ndarray  # (S, S) int32
    _paths: list[dict[tuple[str, str], tuple[str, ...]]]  # one per connected group: (from, to) -> link ids
    _group_of: dict[str, int]

    def near(self) -> list[list[tuple[int, int]]]:
        """For each platform, the other platforms that can be walked to, with seconds."""
        out = []
        for p in range(len(self.platforms)):
            row = self.plat_plat[p]
            out.append([(q, int(row[q])) for q in np.flatnonzero(row < INF).tolist() if q != p])
        return out

    def path(self, src: str, dst: str) -> tuple[str, ...] | None:
        if src == dst:
            return ()
        group = self._group_of.get(src)
        return None if group is None else self._paths[group].get((src, dst))


def _dijkstra(graph: dict[str, list[tuple[str, int, str]]], source: str):
    dist = {source: 0}
    prev: dict[str, tuple[str, str]] = {}
    heap = [(0, source)]
    while heap:
        d, node = heapq.heappop(heap)
        if d != dist[node]:
            continue
        for nxt, sec, lid in graph.get(node, ()):
            nd = d + sec
            if nd < dist.get(nxt, INF):
                dist[nxt] = nd
                prev[nxt] = (node, lid)
                heapq.heappush(heap, (nd, nxt))
    return dist, prev


def _links_along(prev: dict[str, tuple[str, str]], source: str, target: str) -> tuple[str, ...] | None:
    if source == target:
        return ()
    if target not in prev and target != source:
        return None
    links: list[str] = []
    node = target
    guard = 0
    while node != source:
        if node not in prev:
            return None
        parent, lid = prev[node]
        links.append(lid)
        node = parent
        guard += 1
        if guard > 100000:
            return None
    links.reverse()
    return tuple(links)


class Components:
    """Walk tables built one connected group of places at a time.

    An elevator only changes the group it is in, so each group's answer is kept per set of its own elevators out.
    """

    def __init__(self, network: Network):
        self.platforms = tuple(sorted(n.id for n in network.nodes if n.kind == "platform"))
        self.streets = tuple(sorted(n.id for n in network.nodes if n.kind == "street"))
        self.plat_index = {p: i for i, p in enumerate(self.platforms)}
        self.street_index = {s: i for i, s in enumerate(self.streets)}
        self._row = {x: i for i, x in enumerate(self.platforms + self.streets)}
        root = {n.id: n.id for n in network.nodes}

        def find(x):
            while root[x] != x:
                root[x] = root[root[x]]
                x = root[x]
            return x

        for link in network.links:
            root[find(link.from_id)] = find(link.to)
        groups: dict[str, tuple[list, list]] = {}
        for link in network.links:
            groups.setdefault(find(link.from_id), ([], []))[0].append(link)
        for node in self._row:
            groups.setdefault(find(node), ([], []))[1].append(node)
        self._groups = [(links, nodes, frozenset(lk.elevator for lk in links if lk.elevator is not None))
                        for links, nodes in groups.values() if links and nodes]
        self._group_of = {node: i for i, (_, nodes, _) in enumerate(self._groups) for node in nodes}
        self._kept: dict[tuple, tuple] = {}

    def _group(self, i: int, out: frozenset[str], optimistic: bool):
        key = (i, out, optimistic)
        found = self._kept.get(key)
        if found is None:
            links, nodes, _ = self._groups[i]
            graph: dict[str, list[tuple[str, int, str]]] = defaultdict(list)
            for link in links:
                if link_usable(link, out, optimistic):
                    graph[link.from_id].append((link.to, int(link.seconds), link.id))
                    graph[link.to].append((link.from_id, int(link.seconds), link.id))
            rows, cols, seconds, paths = [], [], [], {}
            for src in nodes:
                dist, prev = _dijkstra(graph, src)
                for dst in nodes:
                    if dst != src and dst in dist:
                        rows.append(self._row[src])
                        cols.append(self._row[dst])
                        seconds.append(dist[dst])
                        paths[src, dst] = _links_along(prev, src, dst)
            found = self._kept[key] = (np.array(rows, dtype=np.intp), np.array(cols, dtype=np.intp),
                                       np.array(seconds, dtype=np.int32), paths)
        return found

    def shorter(self, before: frozenset[str], after: frozenset[str]):
        """Walks that are new or shorter in `after`, when it has fewer elevators out than `before`.

        Returns the streets (by index) with such a walk to a platform, and {platform: [(from platform, seconds)]}.
        """
        streets, onward, n = set(), {}, len(self.platforms)
        for i, (_, _, own) in enumerate(self._groups):
            if before & own != after & own:
                rows, cols, seconds, _ = self._group(i, before & own, False)
                old = dict(zip(zip(rows.tolist(), cols.tolist()), seconds.tolist()))
                rows, cols, seconds, _ = self._group(i, after & own, False)
                for a, b, sec in zip(rows.tolist(), cols.tolist(), seconds.tolist()):
                    if b < n and sec < old.get((a, b), INF):
                        if a < n:
                            onward.setdefault(b, []).append((a, sec))
                        else:
                            streets.add(a - n)
        return streets, onward

    def walks(self, unavailable: frozenset[str], optimistic: bool) -> WalkTables:
        n, p = len(self._row), len(self.platforms)
        table = np.full((n, n), INF, dtype=np.int32)
        np.fill_diagonal(table, 0)
        parts = [self._group(i, unavailable & own, optimistic) for i, (_, _, own) in enumerate(self._groups)]
        if parts:
            table[np.concatenate([x[0] for x in parts]), np.concatenate([x[1] for x in parts])] = \
                np.concatenate([x[2] for x in parts])
        return WalkTables(self.platforms, self.streets, self.plat_index, self.street_index, table[:p, :p], table[:p, p:],
                          table[p:, :p], table[p:, p:], [x[3] for x in parts], self._group_of)
