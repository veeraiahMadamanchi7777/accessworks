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
    _paths: dict[tuple[str, str], tuple[str, ...]]

    def path(self, src: str, dst: str) -> tuple[str, ...] | None:
        if src == dst:
            return ()
        return self._paths.get((src, dst))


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


def build_walks(network: Network, unavailable: frozenset[str], optimistic: bool) -> WalkTables:
    graph: dict[str, list[tuple[str, int, str]]] = defaultdict(list)
    for link in network.links:
        if not link_usable(link, unavailable, optimistic):
            continue
        graph[link.from_id].append((link.to, int(link.seconds), link.id))
        graph[link.to].append((link.from_id, int(link.seconds), link.id))

    platforms = tuple(sorted(n.id for n in network.nodes if n.kind == "platform"))
    streets = tuple(sorted(n.id for n in network.nodes if n.kind == "street"))
    needed = platforms + streets
    plat_index = {p: i for i, p in enumerate(platforms)}
    street_index = {s: i for i, s in enumerate(streets)}

    p_count, s_count = len(platforms), len(streets)
    plat_plat = np.full((p_count, p_count), INF, dtype=np.int32)
    plat_street = np.full((p_count, s_count), INF, dtype=np.int32)
    street_plat = np.full((s_count, p_count), INF, dtype=np.int32)
    street_street = np.full((s_count, s_count), INF, dtype=np.int32)
    np.fill_diagonal(plat_plat, 0)
    np.fill_diagonal(street_street, 0)

    paths: dict[tuple[str, str], tuple[str, ...]] = {}
    needed_set = set(needed)
    for src in needed:
        dist, prev = _dijkstra(graph, src)
        for dst in needed:
            if dst not in dist:
                continue
            d = dist[dst]
            if src in plat_index and dst in plat_index:
                plat_plat[plat_index[src], plat_index[dst]] = d
            elif src in plat_index and dst in street_index:
                plat_street[plat_index[src], street_index[dst]] = d
            elif src in street_index and dst in plat_index:
                street_plat[street_index[src], plat_index[dst]] = d
            elif src in street_index and dst in street_index:
                street_street[street_index[src], street_index[dst]] = d
            if src != dst and dst in needed_set:
                seq = _links_along(prev, src, dst)
                if seq is not None:
                    paths[(src, dst)] = seq

    return WalkTables(
        platforms,
        streets,
        plat_index,
        street_index,
        plat_plat,
        plat_street,
        street_plat,
        street_street,
        paths,
    )
