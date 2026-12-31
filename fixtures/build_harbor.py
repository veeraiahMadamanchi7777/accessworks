"""Writes harbor.json: a made-up eight-station network small enough to solve by hand.

Red line, every 10 min: A 0, B 5, C 10, D 15, E 20 and the reverse from E.
Blue line, every 10 min: F 0, C 6, G 12, H 18 and the reverse from H.
Hand-worked answers live in tests/test_harbor.py.
"""
import json
from pathlib import Path

M = 60
def link(i, a, b, kind, mins, elev=None, evidence="documented"):
    return dict(id=i, **{"from": a, "to": b}, kind=kind, seconds=mins * M, elevator=elev,
                evidence=evidence, source="made up")

stations = [dict(id=i, name=n, x=x, y=y) for i, n, x, y in [
    ("A", "Anchor Quay", 0, 0), ("B", "Bell Street", 2, 0), ("C", "Central", 4, 0),
    ("D", "Dock Road", 6, 0), ("E", "East Pier", 8, 0),
    ("F", "Foundry", 4, 3), ("G", "Garden Hill", 4, -2), ("H", "Harbor Park", 4, -4)]]

def node(i, st, kind, label): return dict(id=i, station=st, kind=kind, label=label)
nodes = [node(s + ".street", s, "street", "street") for s in "ABCDEFGH"]
nodes += [node(s + ".mezz", s, "mezzanine", "mezzanine") for s in "AC"]
nodes += [node(s + ".red", s, "platform", "Red line, both directions") for s in "ACDE"]
nodes += [node("B.north", "B", "platform", "Red line toward East Pier"),
          node("B.south", "B", "platform", "Red line toward Anchor Quay")]
nodes += [node(s + ".blue", s, "platform", "Blue line, both directions") for s in "CFGH"]

links = [
    link("A.l1", "A.street", "A.mezz", "elevator", 2, "A1"),
    link("A.l2", "A.mezz", "A.red", "elevator", 2, "A2"),
    link("B.l1", "B.street", "B.north", "elevator", 2, "B1"),
    link("B.l2", "B.street", "B.south", "elevator", 2, "B2"),
    link("C.l1", "C.street", "C.mezz", "elevator", 2, "C1"),
    link("C.l2", "C.mezz", "C.red", "elevator", 2, "C2"),
    link("C.l3", "C.mezz", "C.blue", "elevator", 2, "C3"),
    link("C.l4", "C.mezz", "C.blue", "elevator", 2, "C4"),
    link("D.l1", "D.street", "D.red", "ramp", 1),
    link("E.l1", "E.street", "E.red", "elevator", 2, "E1"),
    link("F.l1", "F.street", "F.blue", "ramp", 1),
    link("G.l0", "G.street", "G.blue", "stairs", 1),
    link("G.l1", "G.street", "G.blue", "elevator", 2, "G9"),
    link("H.l1", "H.street", "H.blue", "unknown", 2, None, "unknown")]

elevators = [dict(id=e, station=e[0], status="proposed" if e == "G9" else "existing", cost=1,
                  label=l, source="made up") for e, l in [
    ("A1", "street to mezzanine"), ("A2", "mezzanine to Red line"),
    ("B1", "street to Red line toward East Pier"), ("B2", "street to Red line toward Anchor Quay"),
    ("C1", "street to mezzanine"), ("C2", "mezzanine to Red line"),
    ("C3", "mezzanine to Blue line, north shaft"), ("C4", "mezzanine to Blue line, south shaft"),
    ("E1", "street to Red line"), ("G9", "proposed: street to Blue line")]]

ROUTES = {
    "Red-N": ("Red", [("A.red", 0), ("B.north", 5), ("C.red", 10), ("D.red", 15), ("E.red", 20)]),
    "Red-S": ("Red", [("E.red", 0), ("D.red", 5), ("C.red", 10), ("B.south", 15), ("A.red", 20)]),
    "Blue-E": ("Blue", [("F.blue", 0), ("C.blue", 6), ("G.blue", 12), ("H.blue", 18)]),
    "Blue-W": ("Blue", [("H.blue", 0), ("G.blue", 6), ("C.blue", 12), ("F.blue", 18)])}
trips = []
for name, (line, stops) in ROUTES.items():
    for start in range(6 * 60, 12 * 60, 10):
        trips.append(dict(id=f"{name}-{start // 60:02d}{start % 60:02d}", line=line,
            stops=[dict(platform=p, arrive=(start + m) * M, depart=(start + m) * M) for p, m in stops]))

demand = [dict(id=f"{o}-{d}", origin=o, destination=d, depart=8 * 3600, riders=r, source="made up")
          for o, d, r in [("A", "D", 100), ("A", "E", 60), ("B", "D", 80), ("D", "A", 90), ("D", "B", 40),
                          ("D", "C", 200), ("F", "C", 150), ("F", "D", 70), ("D", "F", 50),
                          ("F", "G", 30), ("F", "H", 20), ("E", "F", 10)]]

def out(e, first, last, kind="confirmed"):  # inclusive days of a made-up month
    return dict(id=f"o-{e}", elevator=e, start=f"2030-01-{first:02d}T00:00:00",
                end=None if kind == "open" else f"2030-01-{last + 1:02d}T00:00:00",
                end_kind=kind, source="made up")
outages = [out("A1", 1, 10, "open"), out("A2", 1, 5), out("B1", 1, 2), out("C3", 1, 10),
           out("E1", 3, 10, "notice_removed")]

net = dict(name="Harbor City", made_up=True,
           settings=dict(change_seconds=60, max_journey_minutes=180), stations=stations, nodes=nodes,
           links=links, elevators=elevators, trips=trips, demand=demand, outages=outages)
Path(__file__).with_name("harbor.json").write_text(json.dumps(net, indent=1) + "\n")
