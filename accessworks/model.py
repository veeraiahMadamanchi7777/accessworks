"""Load and validate an AccessWorks network file."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping


class NetworkError(Exception):
    """Raised when a network file is not usable. The message names the offending id."""


def _fail(offender: Any, reason: str) -> None:
    raise NetworkError(f"{offender}: {reason}")


def _finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _as_int(value: Any, offender: Any, what: str) -> int:
    if not _finite_number(value) or int(value) != value:
        _fail(offender, f"{what} must be a finite integer")
    return int(value)


@dataclass(frozen=True)
class Settings:
    change_seconds: int
    max_journey_minutes: int


@dataclass(frozen=True)
class Station:
    id: str
    name: str
    x: float
    y: float


@dataclass(frozen=True)
class Node:
    id: str
    station: str
    kind: str
    label: str | None = None


@dataclass(frozen=True)
class Link:
    id: str
    from_id: str
    to: str
    kind: str
    seconds: int
    elevator: str | None
    evidence: str
    source: str

    @property
    def from_(self) -> str:
        return self.from_id


@dataclass(frozen=True)
class Elevator:
    id: str
    station: str
    status: str
    cost: float
    label: str
    source: str


@dataclass(frozen=True)
class Stop:
    platform: str
    arrive: int
    depart: int


@dataclass(frozen=True)
class Trip:
    id: str
    line: str
    stops: tuple[Stop, ...]


@dataclass(frozen=True)
class Demand:
    id: str
    origin: str
    destination: str
    depart: int
    riders: float
    source: str


@dataclass(frozen=True)
class Outage:
    id: str
    elevator: str
    start: datetime
    end: datetime | None
    end_kind: str
    source: str


@dataclass(frozen=True)
class Network:
    name: str
    made_up: bool
    settings: Settings
    stations: tuple[Station, ...]
    nodes: tuple[Node, ...]
    links: tuple[Link, ...]
    elevators: tuple[Elevator, ...]
    trips: tuple[Trip, ...]
    demand: tuple[Demand, ...]
    outages: tuple[Outage, ...]
    baseline_state: frozenset[str]
    notes: tuple[str, ...] = ()


NODE_KINDS = frozenset({"street", "mezzanine", "platform"})
LINK_KINDS = frozenset({"elevator", "ramp", "level", "stairs", "unknown"})
EVIDENCE = frozenset({"documented", "inferred", "unknown"})
ELEVATOR_STATUS = frozenset({"existing", "proposed"})
END_KINDS = frozenset({"confirmed", "notice_removed", "open"})


def _require_mapping(raw: Any, offender: str) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        _fail(offender, "expected an object")
    return raw


def _require_list(raw: Mapping[str, Any], key: str, offender: str) -> list:
    value = raw.get(key)
    if not isinstance(value, list):
        _fail(offender, f"missing list {key}")
    return value


def _unique_ids(records: Iterable[Mapping[str, Any]], kind: str) -> None:
    seen: set[str] = set()
    for rec in records:
        if not isinstance(rec, Mapping) or "id" not in rec:
            _fail(kind, "record without id")
        rid = rec["id"]
        if not isinstance(rid, str) or not rid:
            _fail(kind, "invalid id")
        if rid in seen:
            _fail(rid, f"duplicate {kind} id")
        seen.add(rid)


def _parse_settings(raw: Mapping[str, Any]) -> Settings:
    settings = raw.get("settings") or {}
    if not isinstance(settings, Mapping):
        _fail("settings", "expected an object")
    change = settings.get("change_seconds", 60)
    limit = settings.get("max_journey_minutes", 180)
    if not _finite_number(change) or change < 0 or int(change) != change:
        _fail("settings", "change_seconds must be a non-negative integer")
    if not _finite_number(limit) or limit < 0 or int(limit) != limit:
        _fail("settings", "max_journey_minutes must be a non-negative integer")
    return Settings(int(change), int(limit))


def _parse_iso(value: Any, offender: str, field: str) -> datetime:
    if not isinstance(value, str):
        _fail(offender, f"{field} must be an ISO local datetime")
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        _fail(offender, f"{field} must be an ISO local datetime")
        raise  # pragma: no cover


def network_from_dict(raw: Mapping[str, Any]) -> Network:
    raw = _require_mapping(raw, "network")
    name = raw.get("name", "")
    made_up = bool(raw.get("made_up", False))
    settings = _parse_settings(raw)

    station_recs = _require_list(raw, "stations", "stations")
    node_recs = _require_list(raw, "nodes", "nodes")
    link_recs = _require_list(raw, "links", "links")
    elev_recs = _require_list(raw, "elevators", "elevators")
    trip_recs = _require_list(raw, "trips", "trips")
    demand_recs = _require_list(raw, "demand", "demand")
    outage_recs = _require_list(raw, "outages", "outages")

    _unique_ids(station_recs, "station")
    _unique_ids(node_recs, "node")
    _unique_ids(link_recs, "link")
    _unique_ids(elev_recs, "elevator")
    _unique_ids(trip_recs, "trip")
    _unique_ids(demand_recs, "demand")
    _unique_ids(outage_recs, "outage")

    stations: list[Station] = []
    station_ids: set[str] = set()
    for rec in station_recs:
        sid = rec["id"]
        x, y = rec.get("x"), rec.get("y")
        if not _finite_number(x) or not _finite_number(y):
            _fail(sid, "station coordinates must be finite")
        stations.append(Station(sid, str(rec.get("name", sid)), float(x), float(y)))
        station_ids.add(sid)

    nodes: list[Node] = []
    node_by_id: dict[str, Node] = {}
    for rec in node_recs:
        nid = rec["id"]
        station = rec.get("station")
        kind = rec.get("kind")
        if station not in station_ids:
            _fail(nid, "dangling station")
        if kind not in NODE_KINDS:
            _fail(nid, "unknown node kind")
        label = rec.get("label")
        node = Node(nid, station, kind, None if label is None else str(label))
        nodes.append(node)
        node_by_id[nid] = node

    elevators: list[Elevator] = []
    elevator_ids: set[str] = set()
    proposed: set[str] = set()
    for rec in elev_recs:
        eid = rec["id"]
        station = rec.get("station")
        status = rec.get("status")
        cost = rec.get("cost")
        if station not in station_ids:
            _fail(eid, "dangling station")
        if status not in ELEVATOR_STATUS:
            _fail(eid, "unknown elevator status")
        if not _finite_number(cost) or cost <= 0:
            _fail(eid, "non-positive cost")
        elevators.append(
            Elevator(eid, station, status, float(cost), str(rec.get("label", eid)), str(rec.get("source", "")))
        )
        elevator_ids.add(eid)
        if status == "proposed":
            proposed.add(eid)

    links: list[Link] = []
    for rec in link_recs:
        lid = rec["id"]
        frm, to = rec.get("from"), rec.get("to")
        kind = rec.get("kind")
        evidence = rec.get("evidence")
        seconds = rec.get("seconds")
        elevator = rec.get("elevator")
        if frm not in node_by_id or to not in node_by_id:
            _fail(lid, "dangling node")
        if kind not in LINK_KINDS:
            _fail(lid, "unknown link kind")
        if evidence not in EVIDENCE:
            _fail(lid, "unknown evidence")
        if not _finite_number(seconds) or seconds < 30 or int(seconds) != seconds:
            _fail(lid, "a link needs a whole number of seconds, at least 30")
        if kind == "elevator" and not elevator:
            _fail(lid, "elevator link must name an elevator")
        if elevator is not None and elevator not in elevator_ids:
            _fail(lid, "dangling elevator")
        links.append(
            Link(
                lid,
                frm,
                to,
                kind,
                int(seconds),
                elevator,
                evidence,
                str(rec.get("source", "")),
            )
        )

    trips: list[Trip] = []
    for rec in trip_recs:
        tid = rec["id"]
        stops_raw = rec.get("stops")
        if not isinstance(stops_raw, list) or len(stops_raw) < 2:
            _fail(tid, "trip needs at least two stops")
        stops: list[Stop] = []
        for stop in stops_raw:
            if not isinstance(stop, Mapping):
                _fail(tid, "invalid stop")
            platform = stop.get("platform")
            node = node_by_id.get(platform)
            if node is None or node.kind != "platform":
                _fail(tid, "stop platform is not a platform")
            arrive = _as_int(stop.get("arrive"), tid, "arrive")
            depart = _as_int(stop.get("depart"), tid, "depart")
            if depart < arrive:
                _fail(tid, "stop departing before it arrives")
            if stops and arrive <= stops[-1].depart:
                _fail(tid, "trip hop does not take positive time")
            stops.append(Stop(platform, arrive, depart))
        trips.append(Trip(tid, str(rec.get("line", "")), tuple(stops)))

    demand: list[Demand] = []
    for rec in demand_recs:
        did = rec["id"]
        origin, destination = rec.get("origin"), rec.get("destination")
        riders = rec.get("riders")
        if origin not in station_ids or destination not in station_ids:
            _fail(did, "dangling station")
        if origin == destination:
            _fail(did, "origin equal to destination")
        if not _finite_number(riders) or riders < 0:
            _fail(did, "negative or non-finite riders")
        depart = _as_int(rec.get("depart"), did, "depart")
        demand.append(Demand(did, origin, destination, depart, float(riders), str(rec.get("source", ""))))

    outages: list[Outage] = []
    for rec in outage_recs:
        oid = rec["id"]
        elevator = rec.get("elevator")
        end_kind = rec.get("end_kind")
        if elevator not in elevator_ids:
            _fail(oid, "dangling elevator")
        if end_kind not in END_KINDS:
            _fail(oid, "unknown end_kind")
        start = _parse_iso(rec.get("start"), oid, "start")
        end_raw = rec.get("end")
        if end_kind == "open":
            if end_raw is not None:
                _fail(oid, "open outage must not have an end")
            end = None
        else:
            if end_raw is None:
                _fail(oid, "outage without open end_kind must have an end")
            end = _parse_iso(end_raw, oid, "end")
            if end < start:
                _fail(oid, "outage ending before it starts")
        outages.append(Outage(oid, elevator, start, end, end_kind, str(rec.get("source", ""))))

    return Network(
        name=str(name),
        made_up=made_up,
        settings=settings,
        stations=tuple(stations),
        nodes=tuple(nodes),
        links=tuple(links),
        elevators=tuple(elevators),
        trips=tuple(trips),
        demand=tuple(demand),
        outages=tuple(outages),
        baseline_state=frozenset(proposed),
        notes=tuple(str(n) for n in raw.get("notes") or ()),
    )


def load_network(path: str | Path) -> Network:
    with open(path, encoding="utf-8") as fh:
        return network_from_dict(json.load(fh))
