"""Build an AccessWorks network from New York files already on disk."""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
UTC = timezone.utc

# Station numbers missing from the asset inventory; filled from the elevator notes.
MRN_FIX = {
    "EL787": "510",  # New Dorp
    "EL788": "510",
}

SRC_STATIONS = "data.ny.gov 39hk-dx4f"
SRC_ASSETS = "data.ny.gov 94fv-bak7"
SRC_OD = "data.ny.gov 28vm-gjqr"
SRC_PATHS = "Data Clinic station graphs (Apache-2.0)"
SRC_GTFS = "MTA GTFS subway"
SRC_OUTAGES = "Transit Lab elevator_outages (CC BY 4.0)"

_TO = re.compile(r"\s+to\s+", re.I)
_WORD4 = re.compile(r"[A-Za-z]{4,}")


def _read_csv(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def _int_id(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return str(int(float(text))) if "." in text else str(int(text))
    except ValueError:
        try:
            return str(int(text))
        except ValueError:
            return None


def _yes(value) -> bool:
    return str(value or "").strip().upper() == "YES"


def _plus(value) -> bool:
    return str(value or "").strip() == "+"


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"true", "1", "yes", "y"}


def _falsy_or_blank_upcoming(value) -> bool:
    if isinstance(value, bool):
        return not value
    text = str(value or "").strip().lower()
    return text in {"", "false", "0", "no", "n"}


def _gtfs_seconds(text: str) -> int:
    parts = str(text).strip().split(":")
    if len(parts) != 3:
        raise ValueError(text)
    h, m, s = (int(float(p)) for p in parts)
    return h * 3600 + m * 60 + s


def _parse_ymd(text: str) -> date:
    text = str(text).strip()
    if "-" in text:
        return date.fromisoformat(text[:10])
    return datetime.strptime(text, "%Y%m%d").date()


def _parse_observed(text) -> datetime:
    if isinstance(text, datetime):
        dt = text
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    raw = str(text).strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%m/%d/%Y %H:%M:%S"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    raise ValueError(raw)


def _parse_outage_start(text) -> datetime | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    for fmt in (
        "%m/%d/%Y %I:%M:%S %p",
        "%m/%d/%Y %I:%M %p",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S%z",
    ):
        try:
            dt = datetime.strptime(raw, fmt)
            if dt.tzinfo is None:
                return dt.replace(tzinfo=NY)
            return dt.astimezone(NY)
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=NY)
        return dt.astimezone(NY)
    except ValueError:
        return None


def _iso_local(dt: datetime) -> str:
    if dt.tzinfo is not None:
        dt = dt.astimezone(NY).replace(tzinfo=None)
    return dt.replace(microsecond=0).isoformat()


def _utc_to_ny(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(NY)


def _routes(text: str) -> set[str]:
    return {tok for tok in str(text or "").replace(",", " ").split() if tok}


def _words4(text: str) -> set[str]:
    return {w.lower() for w in _WORD4.findall(text or "")}


def _place_kind(typ: str) -> str:
    t = (typ or "").strip()
    if t == "Elevator":
        return "elevator"
    if t == "Street":
        return "street"
    if t == "Train":
        return "train"
    if t == "Platform":
        return "platform"
    return "mezzanine"


def _landing_kind_from_place(kind: str) -> str | None:
    if kind == "street":
        return "street"
    if kind == "mezzanine":
        return "mezzanine"
    if kind == "platform":
        return "platform"
    return None


class _Net:
    def __init__(self):
        self.stations = []
        self.nodes = []
        self.links = []
        self.elevators = []
        self.trips = []
        self.demand = []
        self.outages = []
        self._node_ids = set()
        self._link_n = 0
        self._station_ids = set()

    def add_station(self, sid, name, x, y):
        if sid in self._station_ids:
            return
        self._station_ids.add(sid)
        self.stations.append({"id": sid, "name": name, "x": float(x), "y": float(y)})

    def add_node(self, nid, station, kind, label=None):
        if nid in self._node_ids:
            return nid
        self._node_ids.add(nid)
        rec = {"id": nid, "station": station, "kind": kind}
        if label is not None:
            rec["label"] = label
        self.nodes.append(rec)
        return nid

    def add_link(self, frm, to, kind, seconds, elevator, evidence, source):
        if frm not in self._node_ids or to not in self._node_ids or frm == to:
            return None
        for existing in self.links:
            if {existing["from"], existing["to"]} == {frm, to} and existing.get("elevator") == elevator and existing["kind"] == kind:
                return existing["id"]
        self._link_n += 1
        lid = f"L{self._link_n}"
        self.links.append(
            {
                "id": lid,
                "from": frm,
                "to": to,
                "kind": kind,
                "seconds": int(seconds),
                "elevator": elevator,
                "evidence": evidence,
                "source": source,
            }
        )
        return lid

    def pair_links(self, nodes, kind, seconds, elevator, evidence, source):
        ids = list(nodes)
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                self.add_link(ids[i], ids[j], kind, seconds, elevator, evidence, source)


def _load_stations(folder: Path):
    rows = _read_csv(folder / "stations.csv")
    members = []
    for rec in rows:
        sid = _int_id(rec.get("station_id"))
        cid = _int_id(rec.get("complex_id"))
        gid = str(rec.get("gtfs_stop_id") or "").strip()
        if not sid or not cid or not gid:
            continue
        members.append(
            {
                "gtfs_stop_id": gid,
                "station_id": sid,
                "complex_id": cid,
                "stop_name": str(rec.get("stop_name") or gid).strip(),
                "ada": str(rec.get("ada") or "").strip(),
                "ada_northbound": str(rec.get("ada_northbound") or "").strip(),
                "ada_southbound": str(rec.get("ada_southbound") or "").strip(),
                "structure": str(rec.get("structure") or "").strip(),
                "borough": str(rec.get("borough") or "").strip(),
                "daytime_routes": _routes(rec.get("daytime_routes")),
                "north_direction_label": str(rec.get("north_direction_label") or ""),
                "south_direction_label": str(rec.get("south_direction_label") or ""),
                "lat": float(rec["gtfs_latitude"]) if rec.get("gtfs_latitude") not in (None, "") else 0.0,
                "lon": float(rec["gtfs_longitude"]) if rec.get("gtfs_longitude") not in (None, "") else 0.0,
            }
        )
    by_complex = defaultdict(list)
    by_mrn = {}
    by_gtfs = {}
    for m in members:
        by_complex[m["complex_id"]].append(m)
        by_mrn[m["station_id"]] = m
        by_gtfs[m["gtfs_stop_id"]] = m
    return members, by_complex, by_mrn, by_gtfs


def _load_elevators(folder: Path, by_mrn, report):
    path = folder / "assets.csv"
    rows = _read_csv(path)
    has_revenue = bool(rows) and "revenue_machine" in rows[0]
    has_status = bool(rows) and "service_status" in rows[0]
    kept = []
    ignored = 0
    missing_station = 0
    for rec in rows:
        kind = str(rec.get("elevator_or_escalator") or "").strip()
        if kind != "Elevator":
            ignored += 1
            continue
        if not _yes(rec.get("ada_compliant")):
            ignored += 1
            continue
        if has_revenue and not _yes(rec.get("revenue_machine")):
            ignored += 1
            continue
        status = str(rec.get("service_status") or "")
        if has_status and status.startswith("Removed"):
            ignored += 1
            continue
        code = str(rec.get("equipment_code") or "").strip()
        mrn = _int_id(rec.get("station_mrn"))
        if not mrn:
            mrn = _int_id(MRN_FIX.get(code))
        if not mrn or mrn not in by_mrn:
            missing_station += 1
            continue
        member = by_mrn[mrn]
        kept.append(
            {
                "id": code,
                "station_mrn": mrn,
                "complex_id": member["complex_id"],
                "gtfs_stop_id": member["gtfs_stop_id"],
                "street_access": rec.get("street_access"),
                "direction": str(rec.get("elevator_direction_serviced") or "").strip(),
                "mezz1": rec.get("elevator_mezzanine_1_access"),
                "mezz2": rec.get("elevator_mezzanine_2_access"),
                "platform": rec.get("elevator_platform_access"),
                "notes": str(rec.get("notes") or ""),
                "landings": str(rec.get("elevator_number_of_landings") or "").strip(),
                "label": str(rec.get("notes") or code).strip() or code,
            }
        )
    report["elevators_ignored"] = ignored
    report["elevators_missing_station"] = missing_station
    report["elevators_kept"] = len(kept)
    return kept


def _field_landings(elev) -> set[str]:
    lands = set()
    if _yes(elev["street_access"]):
        lands.add("street")
    if _plus(elev["mezz1"]):
        lands.add("mezzanine1")
    if _plus(elev["mezz2"]):
        lands.add("mezzanine2")
    if _plus(elev["platform"]):
        lands.add("platform")
    return lands


def _coarse(lands: set[str]) -> set[str]:
    out = set()
    for item in lands:
        if item.startswith("mezzanine"):
            out.add("mezzanine")
        else:
            out.add(item)
    return out


def _side_landings(text: str, left: bool) -> set[str]:
    t = text.lower()
    lands = set()
    if "mezz" in t:
        lands.add("mezzanine")
    if "platform" in t:
        lands.add("platform")
    if left and not lands:
        lands.add("street")
    return lands


def _notes_landings(notes: str) -> set[str] | None:
    if not notes or not _TO.search(notes):
        return None
    left, right = _TO.split(notes, maxsplit=1)
    lands = _side_landings(left, True) | _side_landings(right, False)
    if "street" not in lands and "street" in right.lower() and "mezz" not in right.lower() and "platform" not in right.lower():
        lands.add("street")
    if len(lands) < 2:
        return None
    return lands


def _inventory_landings(elev, report):
    fields = _field_landings(elev)
    notes = _notes_landings(elev["notes"])
    field_nodes = set()
    if "street" in fields:
        field_nodes.add("street")
    if "mezzanine1" in fields:
        field_nodes.add("mezzanine")
    if "mezzanine2" in fields:
        field_nodes.add("mezzanine2")
    if "platform" in fields:
        field_nodes.add("platform")

    if notes is None:
        report["elevators_notes_unused"] = report.get("elevators_notes_unused", 0) + 1
        if elev["landings"] == "2" and {"street", "platform"} <= fields and len(fields) > 2:
            return {"street", "platform"}, "inferred"  # three places claimed for a machine with two landings
        return field_nodes, "documented"

    if _coarse(fields) == notes or not fields:
        return field_nodes if field_nodes else _notes_to_nodes(notes, fields), "documented"

    report["elevators_notes_disagree"] = report.get("elevators_notes_disagree", 0) + 1
    return _notes_to_nodes(notes, fields), "inferred"


def _notes_to_nodes(notes: set[str], fields: set[str]) -> set[str]:
    nodes = set()
    if "street" in notes:
        nodes.add("street")
    if "mezzanine" in notes:
        if "mezzanine2" in fields and "mezzanine1" not in fields:
            nodes.add("mezzanine2")
        else:
            nodes.add("mezzanine")
    if "platform" in notes:
        nodes.add("platform")
    return nodes


# 34 St-Penn Station (7 Av): the 1 has side platforms and the 2/3 share an island, but the timetable gives them one stop.
LINE_GROUPS = {"128": {"1": "local", "2": "express", "3": "express"}}
ELEVATOR_GROUP = {"EL214": "local", "EL215": "express", "EL216": "local"}  # from their notes

_BOUND = re.compile(r"([a-z0-9 .&,/]+?)-bound(?: [a-z0-9/]+)? platform|platforms? for ([a-z0-9 .&,/]+?)-bound", re.I)
_UPDOWN = re.compile(r"\b(uptown|downtown)(?: [a-z0-9/]+)? platform", re.I)


def _notes_directions(elev, member, service) -> set[str]:
    """Directions the notes name for the platform itself, such as "to Manhattan-bound platform"."""
    notes = elev["notes"]
    if "both directions" in notes.lower():
        return {"N", "S"}
    found = {"N" if w.lower() == "uptown" else "S" for w in _UPDOWN.findall(notes)}
    for match in _BOUND.findall(notes):
        phrase = re.split(r"\bto\b|\band\b|,|&", " ".join(match).lower())[-1].strip()
        for line in member["daytime_routes"]:
            for d in "NS":
                later = service.later_stops(member["gtfs_stop_id"] + d, line)
                words = set(re.findall(r"[a-z0-9]+", phrase))
                if any(m["borough"] == BOROUGHS.get(phrase) or
                       (words and words <= set(re.findall(r"[a-z0-9]+", m["stop_name"].lower()))) for m in later):
                    found.add(d)
    return found


def _end_of_line(member, service) -> bool:
    return any(not any(service.later_stops(member["gtfs_stop_id"] + d, line) for line in member["daytime_routes"])
               for d in "NS")


def _direction_platforms(elev, member, service, report) -> tuple[list[str], str]:
    """Platform nodes an elevator reaches, and "documented", "inferred" or "unknown"."""
    field = {"Northbound": {"N"}, "Southbound": {"S"}, "Both": {"N", "S"}}.get(elev["direction"], set())
    notes = _notes_directions(elev, member, service)
    use, evidence = field, "documented"
    if not field:
        use, evidence = {"N", "S"}, "unknown"
    elif len(field) == 2 and len(notes) == 1 and not _end_of_line(member, service):
        # "Both" often describes the station, not the platform: believing it would invent a backup elevator
        use, evidence = notes, "inferred"
        report["elevators_direction_from_notes"] = report.get("elevators_direction_from_notes", 0) + 1
    elif len(field) == 1 and notes and not notes & field:
        use, evidence = field, "unknown"
        report["elevators_direction_conflict"] = report.get("elevators_direction_conflict", 0) + 1
    group = ELEVATOR_GROUP.get(elev["id"])
    return [f"{member['gtfs_stop_id']}{d}" + (f":{group}" if group else "") for d in sorted(use)], evidence


def _ensure_member_nodes(net: _Net, member, need_mezz=False, need_mezz2=False):
    mrn = member["station_id"]
    cid = member["complex_id"]
    gid = member["gtfs_stop_id"]
    net.add_node(f"{mrn}.street", cid, "street", f"{member['stop_name']} street")
    if need_mezz:
        net.add_node(f"{mrn}.mezzanine", cid, "mezzanine", f"{member['stop_name']} mezzanine")
    if need_mezz2:
        net.add_node(f"{mrn}.mezzanine2", cid, "mezzanine", f"{member['stop_name']} mezzanine 2")
    net.add_node(f"{gid}N", cid, "platform", f"{member['stop_name']} northbound")
    net.add_node(f"{gid}S", cid, "platform", f"{member['stop_name']} southbound")


def _apply_inventory(net: _Net, members, elevators, service, report):
    by_mrn_e = defaultdict(list)
    for e in elevators:
        by_mrn_e[e["station_mrn"]].append(e)
    for member in members:
        _ensure_member_nodes(net, member)
        mrn = member["station_id"]
        for elev in by_mrn_e.get(mrn, []):
            nodes, evidence = _inventory_landings(elev, report)
            need_m = "mezzanine" in nodes
            need_m2 = "mezzanine2" in nodes
            _ensure_member_nodes(net, member, need_mezz=need_m, need_mezz2=need_m2)
            landing_nodes = []
            if "street" in nodes:
                landing_nodes.append(f"{mrn}.street")
            if "mezzanine" in nodes:
                landing_nodes.append(f"{mrn}.mezzanine")
            if "mezzanine2" in nodes:
                landing_nodes.append(f"{mrn}.mezzanine2")
            plats, reach = [], evidence
            if "platform" in nodes:
                plats, direction = _direction_platforms(elev, member, service, report)
                reach = "unknown" if direction == "unknown" else "inferred" if "inferred" in (direction, evidence) else evidence
                for p in plats:
                    net.add_node(p, member["complex_id"], "platform", p)
            net.pair_links(landing_nodes, "elevator", 90, elev["id"], evidence, SRC_ASSETS)
            for p in plats:
                for a in landing_nodes:
                    net.add_link(a, p, "unknown" if reach == "unknown" else "elevator", 90, elev["id"], reach, SRC_ASSETS)
            if len(plats) == 2 and reach != "unknown":  # one platform landing used by both directions: an island
                net.add_link(*plats, "level", 30, None, "inferred", SRC_ASSETS)
    # join member streets inside a complex
    by_c = defaultdict(list)
    for m in members:
        by_c[m["complex_id"]].append(m)
    for cid, group in by_c.items():
        if len(group) < 2:
            continue
        streets = [f"{m['station_id']}.street" for m in group]
        for i in range(len(streets)):
            for j in range(i + 1, len(streets)):
                net.add_link(streets[i], streets[j], "unknown", 120, None, "unknown", SRC_STATIONS)
                report["complex_street_joins"] = report.get("complex_street_joins", 0) + 1


def _graph_covers(cid, members, elevators, graph_elev_ids) -> bool:
    current = [e["id"] for e in elevators if e["complex_id"] == cid]
    if not any(e in graph_elev_ids for e in current) and not any(
        True for _ in []
    ):
        # coverage: graph mentions a current elevator of the complex, or (handled below) places
        pass
    appears = any(eid in graph_elev_ids for eid in current)
    if not appears:
        return False
    multi = len(members) > 1
    every = all(eid in graph_elev_ids for eid in current) if current else False
    return multi or every


def _load_paths(folder: Path):
    path = folder / "paths.csv"
    if not path.exists():
        return []
    return _read_csv(path)


def _apply_graph(net: _Net, cid, members, elevators, edges, service, report):
    current = {e["id"]: e for e in elevators if e["complex_id"] == cid}
    member_for_line = {}
    for m in members:
        for line in m["daytime_routes"]:
            member_for_line.setdefault(line, m)

    # Assign places to this complex. Edges were pre-filtered to this complex.
    places = {}  # (name) -> kind
    elev_landings = defaultdict(set)  # elev -> set of place names
    train_on = defaultdict(list)  # platform place -> train labels
    level_edges = []

    def remember(name, kind):
        if name not in places:
            places[name] = kind

    for rec in edges:
        a, at, b, bt = rec["from"], rec["from_type"], rec["to"], rec["to_type"]
        ak, bk = _place_kind(at), _place_kind(bt)
        if ak == "train" or bk == "train":
            plat = a if ak == "platform" else b if bk == "platform" else None
            lab = a if ak == "train" else b if bk == "train" else None
            if plat and lab:
                remember(plat, "platform")
                train_on[plat].append(lab)
            continue
        if ak == "elevator" or bk == "elevator":
            eid = a if ak == "elevator" else b
            other = b if ak == "elevator" else a
            okind = bk if ak == "elevator" else ak
            if eid not in current:
                report["graph_elevators_ignored"] = report.get("graph_elevators_ignored", 0) + 1
                continue
            remember(other, okind if okind != "elevator" else "mezzanine")
            elev_landings[eid].add(other)
            continue
        remember(a, ak)
        remember(b, bk)
        level_edges.append((a, b))

    def node_id(place):
        kind = places[place]
        if kind == "platform":
            return f"{cid}:{place}"
        if kind == "street":
            return f"{cid}:street:{place}"
        return f"{cid}:mezz:{place}"

    def node_kind(place):
        kind = places[place]
        return "platform" if kind == "platform" else ("street" if kind == "street" else "mezzanine")

    for place, kind in places.items():
        if kind == "train":
            continue
        net.add_node(node_id(place), cid, node_kind(place), place)

    if not any(places[p] == "street" for p in places):
        # still need a street for routing
        fallback = members[0]
        net.add_node(f"{fallback['station_id']}.street", cid, "street", f"{fallback['stop_name']} street")

    for a, b in level_edges:
        if a not in places or b not in places:
            continue
        if places[a] == "train" or places[b] == "train":
            continue
        net.add_link(node_id(a), node_id(b), "level", 60, None, "inferred", SRC_PATHS)

    # (member station, line, direction) -> platforms that the graph says those trains use
    services = defaultdict(set)
    for plat, labels in train_on.items():
        for label in labels:
            line = label.split("-", 1)[0].strip()
            member = member_for_line.get(line)
            direction = member and _train_direction(label, member, service)
            if not direction:
                report["train_labels_ignored"] = report.get("train_labels_ignored", 0) + 1
                continue
            services[member["station_id"], line, direction].add(f"{cid}:{plat}")
    for eid, lands in elev_landings.items():
        elev = current[eid]
        landing_nodes = []
        graph_kinds = set()
        for place in lands:
            if place not in places:
                continue
            landing_nodes.append(node_id(place))
            lk = _landing_kind_from_place(places[place])
            if lk:
                graph_kinds.add(lk)
        field_kinds = _coarse(_field_landings(elev))
        evidence = "documented" if field_kinds == graph_kinds and field_kinds else "inferred"
        # Does MTA's own record send this elevator to a platform for the other direction? Then trust neither.
        member = next(m for m in members if m["station_id"] == elev["station_mrn"])
        said = _notes_directions(elev, member, service) or {"Northbound": {"N"}, "Southbound": {"S"}}.get(elev["direction"], set())
        doubted = set()
        for node in landing_nodes:
            served = {d for (mrn, _, d), plats in services.items() if mrn == elev["station_mrn"] and node in plats}
            if said and served and not said & served:
                doubted.add(node)
                report["graph_links_doubted"] = report.get("graph_links_doubted", 0) + 1
        for i, a in enumerate(landing_nodes):
            for b in landing_nodes[i + 1:]:
                odd = a in doubted or b in doubted
                net.add_link(a, b, "unknown" if odd else "elevator", 90, eid, "unknown" if odd else evidence, SRC_PATHS)

    return services


BOROUGHS = {"manhattan": "M", "bronx": "Bx", "queens": "Q", "brooklyn": "Bk"}
SPELLING = {"brigton beach": "brighton beach", "pelham bay parkway": "pelham bay park"}


def _train_direction(label: str, member, service) -> str | None:
    """N or S for a graph label such as "F-jamaica".

    The timetable decides first: the direction whose later stops are in that borough or have that name.
    The station list's direction labels are only a fallback, because some contradict each other.
    """
    if "-" not in label:
        return None
    line, word = (x.strip() for x in label.split("-", 1))
    word = SPELLING.get(word.lower(), word.lower())
    if word in ("north", "south"):
        return word[0].upper()
    hits = set()
    for direction in "NS":
        later = service.later_stops(member["gtfs_stop_id"] + direction, line)
        if word in BOROUGHS:
            found = any(m["borough"] == BOROUGHS[word] for m in later)
        else:
            phrases = [_words4(x) for x in re.split(r",|\band\b", word)]
            found = any(ph and ph <= _words4(m["stop_name"]) for ph in phrases for m in later)
        if found:
            hits.add(direction)
    if not hits:
        hits = {d for d, key in (("N", "north_direction_label"), ("S", "south_direction_label"))
                if _words4(word) & _words4(member[key])}
    return hits.pop() if len(hits) == 1 else None


# Stations whose note says only the local platform is step-free, by timetable stop, with the local lines.
LOCAL_ONLY = {"626": {"6", "6X"}}  # 86 St (Lexington Av): "Uptown local only"


def _assign_graph_edges(path_rows, elevators, report):
    """Split path rows into complexes. Returns {complex_id: [rows]} and graph elevator ids."""
    by_elev = {e["id"]: e for e in elevators}
    graph_elev_ids = set()
    # place key: (station_name, place) -> set of complexes
    place_c = defaultdict(set)
    parsed = []
    for rec in path_rows:
        item = {
            "station_name": str(rec.get("station_name") or ""),
            "from": str(rec.get("from") or ""),
            "from_type": str(rec.get("from_type") or ""),
            "to": str(rec.get("to") or ""),
            "to_type": str(rec.get("to_type") or ""),
        }
        parsed.append(item)
        for end, typ in ((item["from"], item["from_type"]), (item["to"], item["to_type"])):
            if _place_kind(typ) == "elevator":
                graph_elev_ids.add(end)
                elev = by_elev.get(end)
                if elev:
                    other = item["to"] if end == item["from"] else item["from"]
                    place_c[(item["station_name"], other)].add(elev["complex_id"])

    changed = True
    while changed:
        changed = False
        for item in parsed:
            ak, bk = _place_kind(item["from_type"]), _place_kind(item["to_type"])
            if ak == "elevator" or bk == "elevator" or ak == "train" or bk == "train":
                continue
            ka = (item["station_name"], item["from"])
            kb = (item["station_name"], item["to"])
            union = place_c[ka] | place_c[kb]
            if len(union) == 1:
                c = next(iter(union))
                if c not in place_c[ka]:
                    place_c[ka].add(c)
                    changed = True
                if c not in place_c[kb]:
                    place_c[kb].add(c)
                    changed = True

    by_complex = defaultdict(list)
    dropped = 0
    for item in parsed:
        ak, bk = _place_kind(item["from_type"]), _place_kind(item["to_type"])
        cid = None
        if ak == "elevator" or bk == "elevator":
            eid = item["from"] if ak == "elevator" else item["to"]
            elev = by_elev.get(eid)
            if elev:
                cid = elev["complex_id"]
            else:
                dropped += 1
                continue
        else:
            ca = place_c[(item["station_name"], item["from"] if ak != "train" else item["to"])]
            cb = place_c[(item["station_name"], item["to"] if bk != "train" else item["from"])]
            if ak == "train":
                ca = place_c[(item["station_name"], item["to"])]
            if bk == "train":
                cb = place_c[(item["station_name"], item["from"])]
            union = (ca | cb) if ak != "train" and bk != "train" else (ca or cb)
            if ak != "train" and bk != "train":
                union = ca | cb
                if ca and cb and ca != cb and len(ca | cb) != 1:
                    union = ca & cb if (ca & cb) else set()
                    if len(ca) == 1:
                        union = ca
                    elif len(cb) == 1:
                        union = cb
                    elif len(ca | cb) == 1:
                        union = ca | cb
                    else:
                        union = set()
            if len(union) == 1:
                cid = next(iter(union))
            else:
                dropped += 1
                continue
        by_complex[cid].append(item)
    report["graph_edges_dropped"] = dropped
    return by_complex, graph_elev_ids


def _known_connected(net: _Net, starts, goal) -> bool:
    adj = defaultdict(list)
    for lk in net.links:
        if lk["kind"] in ("stairs", "unknown"):
            continue
        adj[lk["from"]].append(lk["to"])
        adj[lk["to"]].append(lk["from"])
    seen = set(starts)
    stack = list(starts)
    while stack:
        cur = stack.pop()
        if cur == goal:
            return True
        for nxt in adj[cur]:
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return goal in seen


def _street_nodes(net: _Net, cid) -> list[str]:
    return [n["id"] for n in net.nodes if n["station"] == cid and n["kind"] == "street"]


def _services_on(z: zipfile.ZipFile, service_date: date) -> set[str]:
    names = set(z.namelist())
    running = set()
    weekday = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"][service_date.weekday()]
    if "calendar.txt" in names:
        text = z.read("calendar.txt").decode("utf-8-sig")
        for rec in csv.DictReader(io.StringIO(text)):
            start = _parse_ymd(rec["start_date"])
            end = _parse_ymd(rec["end_date"])
            if start <= service_date <= end and str(rec.get(weekday, "0")).strip() == "1":
                running.add(rec["service_id"])
    if "calendar_dates.txt" in names:
        text = z.read("calendar_dates.txt").decode("utf-8-sig")
        for rec in csv.DictReader(io.StringIO(text)):
            if _parse_ymd(rec["date"]) != service_date:
                continue
            kind = str(rec.get("exception_type") or "").strip()
            if kind == "1":
                running.add(rec["service_id"])
            elif kind == "2":
                running.discard(rec["service_id"])
    return running


class _Service:
    """Every trip on one service date, with zero-time hops removed."""

    def __init__(self, folder: Path, service_date: date, by_gtfs, report):
        self.by_gtfs = by_gtfs
        with zipfile.ZipFile(folder / "gtfs_subway.zip") as z:
            def table(name):
                return csv.DictReader(io.TextIOWrapper(z.open(name), "utf-8-sig", newline=""))
            running = _services_on(z, service_date)
            routes = {r["route_id"]: (r.get("route_short_name") or r["route_id"]).strip() for r in table("routes.txt")}
            self.line = {r["trip_id"]: routes.get(r["route_id"], r["route_id"])
                         for r in table("trips.txt") if r["service_id"] in running}
            rows = defaultdict(list)
            for r in table("stop_times.txt"):
                if r["trip_id"] in self.line:
                    rows[r["trip_id"]].append((int(r["stop_sequence"]), r["stop_id"].strip(),
                                               _gtfs_seconds(r["arrival_time"]), _gtfs_seconds(r["departure_time"])))
        self.trips, removed = {}, 0
        for tid, stops in rows.items():
            kept = []
            for _, stop, arrive, depart in sorted(stops):
                if kept and arrive <= kept[-1][2]:
                    removed += 1
                    continue
                kept.append((stop, arrive, depart))
            if len(kept) > 1:
                self.trips[tid] = kept
        report["zero_time_stops_removed"] = removed
        self._later = defaultdict(set)
        for tid, stops in self.trips.items():
            for i, (stop, _, _) in enumerate(stops):
                self._later[stop, self.line[tid]].update(x[0][:-1] for x in stops[i + 1:])

    def later_stops(self, stop_id: str, line: str) -> list[dict]:
        return [self.by_gtfs[x] for x in self._later.get((stop_id, line), ()) if x in self.by_gtfs]

    def calls(self) -> list[tuple[str, str]]:
        return sorted({(stop, self.line[tid]) for tid, stops in self.trips.items() for stop, _, _ in stops})


def _place_stops(net: _Net, service: _Service, members, by_gtfs, graph, elevators, report) -> dict:
    """Decide which platform node each (stop id, line) uses, and check it against the accessibility flags."""
    with_elevators = {e["complex_id"] for e in elevators}
    calls = defaultdict(set)
    for stop, line in service.calls():
        if stop[:-1] in by_gtfs and stop[-1] in "NS":
            calls[stop].add(line)
        else:
            report["stops_unknown_station"] = report.get("stops_unknown_station", 0) + 1
    placed = {}
    for m in members:
        cid, mrn = m["complex_id"], m["station_id"]
        for direction, flag in (("N", m["ada_northbound"]), ("S", m["ada_southbound"])):
            stop = m["gtfs_stop_id"] + direction
            used = defaultdict(set)  # node -> lines
            for line in calls[stop] or {""}:
                node = stop
                if flag == "0":
                    pass
                elif m["gtfs_stop_id"] in LOCAL_ONLY and line not in LOCAL_ONLY[m["gtfs_stop_id"]]:
                    node = f"{stop}:express"
                elif m["gtfs_stop_id"] in LINE_GROUPS and line:
                    node = f"{stop}:{LINE_GROUPS[m['gtfs_stop_id']].get(line, 'other')}"
                elif cid in graph:
                    services = graph[cid]
                    exact = services.get((mrn, line, direction), set())
                    others = set().union(*(v for (k, _, d), v in services.items() if (k, d) == (mrn, direction)))
                    options = exact or others
                    if len(options) == 1:
                        node = next(iter(options))
                    else:  # nothing listed, or several platforms and no way to choose
                        report["stops_not_in_graph"] = report.get("stops_not_in_graph", 0) + 1
                used[node].add(line)
                placed[stop, line] = node
            for node in sorted(used):
                net.add_node(node, cid, "platform", f"{m['stop_name']} {', '.join(sorted(used[node]))} {direction}")
                _check_flag(net, m, node, "0" if node.endswith(":express") else flag, cid in with_elevators, report)
    return placed


def _check_flag(net: _Net, m, node, flag, has_elevators, report):
    streets = _street_nodes(net, m["complex_id"])
    street = f"{m['station_id']}.street"
    if street not in streets:
        if streets:
            street = streets[0]
        else:
            net.add_node(street, m["complex_id"], "street")
            streets = [street]

    def join(kind, seconds, evidence, count):
        net.add_link(street, node, kind, seconds, None, evidence, SRC_STATIONS)
        report[count] = report.get(count, 0) + 1

    if flag == "0":
        touched = False
        for lk in net.links:
            if lk["kind"] in ("elevator", "level") and node in (lk["from"], lk["to"]):
                lk["kind"] = lk["evidence"] = "unknown"
                touched = True
        if touched:
            report["elevator_links_doubted_by_flag"] = report.get("elevator_links_doubted_by_flag", 0) + 1
        else:
            join("stairs", 60, "documented", "stairs_only_platforms")
    elif flag == "1" and _known_connected(net, streets, node):
        pass
    elif flag == "1" and not has_elevators and m["structure"] in ("At Grade", "Open Cut"):
        join("ramp", 60, "inferred", "ramps_inferred")
    else:
        join("unknown", 90, "unknown", "unknown_access_links")


def _window_trips(service: _Service, placed, hours, window_minutes, report) -> list[dict]:
    start = min(hours) * 3600
    end = max(start + int(window_minutes) * 60, (max(hours) + 1) * 3600)
    out = []
    for tid, stops in service.trips.items():
        if stops[-1][1] < start or stops[0][2] > end:
            continue
        line = service.line[tid]
        out.append({"id": tid, "line": line,
                    "stops": [{"platform": placed[x, line], "arrive": a, "depart": d} for x, a, d in stops if (x, line) in placed]})
    report["trips_kept"] = len(out)
    report["trips_outside_window"] = len(service.trips) - len(out)
    return [t for t in out if len(t["stops"]) > 1]


def _load_demand(folder: Path, hours, departures_per_hour, complexes, report):
    rows = _read_csv(folder / "od.csv")
    hour_set = {int(h) for h in hours}
    demand = []
    same = 0.0
    unknown = 0.0
    other_hour = 0
    n = max(int(departures_per_hour), 1)
    seq = 0
    for rec in rows:
        try:
            hour = int(float(rec.get("hour_of_day")))
        except (TypeError, ValueError):
            continue
        if hour not in hour_set:
            other_hour += 1
            continue
        origin = _int_id(rec.get("origin_station_complex_id"))
        dest = _int_id(rec.get("destination_station_complex_id"))
        try:
            riders = float(rec.get("estimated_average_ridership") or 0)
        except ValueError:
            continue
        if origin == dest:
            same += riders
            continue
        if origin not in complexes or dest not in complexes:
            unknown += riders
            continue
        share = riders / n
        for i in range(n):
            # centred in equal parts of the hour
            depart = hour * 3600 + int((i + 0.5) * 3600 / n)
            seq += 1
            demand.append(
                {
                    "id": f"d{seq}",
                    "origin": origin,
                    "destination": dest,
                    "depart": depart,
                    "riders": share,
                    "source": SRC_OD,
                }
            )
    report["riders_same_complex_dropped"] = same
    report["riders_unknown_complex_dropped"] = unknown
    report["od_rows_other_hour"] = other_hour
    report["demand_records"] = len(demand)
    return demand


def _load_outages(folder: Path, elevator_ids, report):
    path = folder / "outages.csv"
    if not path.exists():
        report["outages_file_missing"] = 1
        return []
    rows = _read_csv(path)
    kept_rows = []
    unknown_elev = 0
    skipped = 0
    for rec in rows:
        if str(rec.get("equipment_type") or "").strip() != "EL":
            skipped += 1
            continue
        if not _truthy(rec.get("ada")):
            skipped += 1
            continue
        if not _falsy_or_blank_upcoming(rec.get("is_upcoming")):
            skipped += 1
            continue
        eq = str(rec.get("equipment") or "").strip()
        if eq not in elevator_ids:
            unknown_elev += 1
            continue
        try:
            observed = _parse_observed(rec.get("observed_at"))
        except ValueError:
            skipped += 1
            continue
        kept_rows.append(
            {
                "observed": observed,
                "event": str(rec.get("event") or "").strip().lower(),
                "equipment": eq,
                "outage_start": str(rec.get("outage_start") or "").strip(),
            }
        )
    report["outages_unknown_elevator"] = unknown_elev
    report["outages_rows_skipped"] = skipped

    # baseline snapshots: observed times of baseline events, by UTC date
    baselines = []
    baseline_keys_at = defaultdict(set)  # observed datetime -> set of (eq, start)
    for rec in kept_rows:
        if rec["event"] == "baseline":
            baseline_keys_at[rec["observed"]].add((rec["equipment"], rec["outage_start"]))
    baseline_times = sorted(baseline_keys_at)

    groups = defaultdict(list)
    for rec in kept_rows:
        groups[(rec["equipment"], rec["outage_start"])].append(rec)

    outages = []
    dropped_end = 0
    seq = 0
    for (eq, start_text), events in groups.items():
        events.sort(key=lambda r: r["observed"])
        start_local = _parse_outage_start(start_text)
        if start_local is None:
            start_local = _utc_to_ny(events[0]["observed"])
        others = [e for e in events if e["event"] != "removed"]
        last_other = max((e["observed"] for e in others), default=None)
        removed = [e for e in events if e["event"] == "removed"]
        end_local = None
        end_kind = "open"
        if last_other is not None:
            after = [e for e in removed if e["observed"] > last_other]
        else:
            after = list(removed)
        if after:
            after.sort(key=lambda r: r["observed"])
            end_local = _utc_to_ny(after[0]["observed"])
            end_kind = "notice_removed"
        else:
            last_seen = max(e["observed"] for e in events)
            last_day = last_seen.astimezone(UTC).date()
            for bt in baseline_times:
                if bt.astimezone(UTC).date() <= last_day:
                    continue
                present = (eq, start_text) in baseline_keys_at[bt]
                if not present:
                    end_local = _utc_to_ny(bt)
                    end_kind = "notice_removed"
                    break
        if end_local is not None and end_local <= start_local:
            dropped_end += 1
            continue
        seq += 1
        rec = {
            "id": f"o{seq}",
            "elevator": eq,
            "start": _iso_local(start_local),
            "end": None if end_kind == "open" else _iso_local(end_local),
            "end_kind": end_kind,
            "source": SRC_OUTAGES,
        }
        outages.append(rec)
    report["outages_end_not_after_start"] = dropped_end
    report["outages_kept"] = len(outages)
    return outages


def _availability_crosscheck(folder: Path, report):
    path = folder / "availability.csv"
    if not path.exists():
        report["availability_missing"] = 1
        return
    rows = _read_csv(path)
    report["availability_rows"] = len(rows)
    report["availability_note"] = "monthly totals cannot be replayed"


def build(folder, service_date, hours=(8,), departures_per_hour=2, window_minutes=180):
    folder = Path(folder)
    if isinstance(service_date, str):
        service_date = date.fromisoformat(service_date)
    hours = tuple(int(h) for h in hours)
    report = {
        "service_date": service_date.isoformat(),
        "hours": list(hours),
        "departures_per_hour": int(departures_per_hour),
        "window_minutes": int(window_minutes),
    }

    members, by_complex, by_mrn, by_gtfs = _load_stations(folder)
    report["member_stations"] = len(members)
    report["complexes"] = len(by_complex)

    elevators = _load_elevators(folder, by_mrn, report)
    elev_ids = {e["id"] for e in elevators}

    service = _Service(folder, service_date, by_gtfs, report)
    net = _Net()
    for cid, group in by_complex.items():
        names = []
        for m in group:
            if m["stop_name"] not in names:
                names.append(m["stop_name"])
        lat = sum(m["lat"] for m in group) / len(group)
        lon = sum(m["lon"] for m in group) / len(group)
        net.add_station(cid, " / ".join(names), lon, lat)

    path_rows = _load_paths(folder)
    report["paths_file"] = bool(path_rows)
    graph_info = {}
    graph_elev_ids = set()
    edges_by_c = {}
    if path_rows:
        edges_by_c, graph_elev_ids = _assign_graph_edges(path_rows, elevators, report)

    inventory_members = []
    graph_complexes = []
    for cid, group in by_complex.items():
        current_ids = [e["id"] for e in elevators if e["complex_id"] == cid]
        # "covers the complex": graph has edges assigned to it or its elevators
        covers = bool(path_rows) and (cid in edges_by_c or any(eid in graph_elev_ids for eid in current_ids))
        multi = len(group) > 1
        every = bool(current_ids) and all(eid in graph_elev_ids for eid in current_ids)
        if covers and (multi or every):
            graph_complexes.append(cid)
        else:
            inventory_members.extend(group)

    report["complexes_using_graph"] = len(graph_complexes)
    report["complexes_using_inventory"] = len(by_complex) - len(graph_complexes)

    for e in elevators:
        net.elevators.append(
            {
                "id": e["id"],
                "station": e["complex_id"],
                "status": "existing",
                "cost": 1,
                "label": e["label"],
                "source": SRC_ASSETS,
            }
        )

    if inventory_members:
        inv_elev = [e for e in elevators if e["complex_id"] not in set(graph_complexes)]
        _apply_inventory(net, inventory_members, inv_elev, service, report)

    for cid in graph_complexes:
        graph_info[cid] = _apply_graph(net, cid, by_complex[cid], elevators, edges_by_c.get(cid, []), service, report)

    # stations with no members handled; complexes with no elevators still need nodes
    for cid, group in by_complex.items():
        if cid in graph_info:
            continue
        if any(m in inventory_members for m in group):
            continue
        _apply_inventory(net, group, [], service, report)

    placed = _place_stops(net, service, members, by_gtfs, graph_info, elevators, report)
    net.trips = _window_trips(service, placed, hours, window_minutes, report)

    complexes = set(by_complex)
    net.demand = _load_demand(folder, hours, departures_per_hour, complexes, report)
    net.outages = _load_outages(folder, elev_ids, report)
    _availability_crosscheck(folder, report)

    raw = {
        "name": "New York City subway",
        "made_up": False,
        "notes": [
            f"Ridership is one average October 2026 Wednesday, hour(s) starting {', '.join(f'{h}:00' for h in hours)}, applied to every day. "
            "It is not the whole day or the whole year.",
            f"The timetable is the one for {service_date:%d %B %Y}, applied to every day.",
            "Every elevator ride is assumed to take 90 seconds. Elevator locations come from MTA's inventory and, in big "
            "complexes, from volunteer-checked Data Clinic maps made around 2021. Nobody visited the stations.",
            "Where records are missing or contradict each other, the way is marked unknown, so some real step-free journeys are not counted.",
            "Data obtained from the MTA, data.ny.gov, Transit Lab (CC BY 4.0) and Data Clinic (Apache-2.0), who do not endorse this.",
        ],
        "settings": {"change_seconds": 60, "max_journey_minutes": 180},
        "stations": net.stations,
        "nodes": net.nodes,
        "links": net.links,
        "elevators": net.elevators,
        "trips": net.trips,
        "demand": net.demand,
        "outages": net.outages,
    }
    report["stations"] = len(net.stations)
    report["nodes"] = len(net.nodes)
    report["links"] = len(net.links)
    report["elevators"] = len(net.elevators)
    return raw, report


