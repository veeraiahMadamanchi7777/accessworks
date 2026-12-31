"""Random small networks, deliberately messy: loops, unknown links, shared elevators, street links, odd timetables."""
import random


def make(seed):
    r = random.Random(seed)
    n = r.randint(4, 7)
    S = [f"S{i}" for i in range(n)]
    nodes, links, elevs = [], [], []

    def add_link(a, b, kind, elev=None):
        links.append(dict(id=f"l{len(links)}", **{"from": a, "to": b}, kind=kind,
                          seconds=r.choice([30, 45, 60, 90, 120, 180]), elevator=elev,
                          evidence="unknown" if kind == "unknown" else r.choice(["documented", "inferred"]),
                          source="made up"))

    def new_elev(s, proposed=0.12):
        e = f"e{len(elevs)}"
        elevs.append(dict(id=e, station=s, status="proposed" if r.random() < proposed else "existing",
                          cost=r.choice([1, 1, 2, 3]), label=e, source="made up"))
        return e

    def join(a, b, s):
        k = r.random()
        if k < .62:
            add_link(a, b, "elevator", new_elev(s))
            if r.random() < .2:
                add_link(a, b, "elevator", new_elev(s, 0))
        elif k < .78:
            add_link(a, b, r.choice(["ramp", "level"]))
        elif k < .88:
            add_link(a, b, "stairs")
        else:
            add_link(a, b, "unknown", new_elev(s) if r.random() < .4 else None)

    plats = {}
    for s in S:
        nodes.append(dict(id=s + ".st", station=s, kind="street"))
        plats[s] = [f"{s}.p{i}" for i in range(r.choice([1, 2, 2, 3]))]
        nodes += [dict(id=p, station=s, kind="platform") for p in plats[s]]
        hub = s + ".st"
        if r.random() < .5:
            hub = s + ".mz"
            nodes.append(dict(id=hub, station=s, kind="mezzanine"))
            join(s + ".st", hub, s)
        for p in plats[s]:
            join(hub, p, s)
        els = [l["elevator"] for l in links if l["elevator"] and l["from"].startswith(s)]
        if els and hub.endswith("mz") and r.random() < .3:
            add_link(s + ".st", plats[s][0], "elevator", r.choice(els))
    if r.random() < .3:
        a, b = r.sample(S, 2)
        add_link(a + ".st", b + ".st", "level")
    trips = []
    for line in range(r.randint(2, 3)):
        path = r.sample(S, r.randint(3, n))
        for sense, p in (("f", path), ("b", path[::-1])):
            use = [r.choice(plats[s]) for s in p]
            hops = [r.randint(2, 7) * 60 for _ in p[1:]]
            t = 8 * 3600 + r.randint(-5, 5) * 60
            for k in range(r.randint(2, 6)):
                now, stops = t, []
                for i, q in enumerate(use):
                    dwell = r.choice([0, 0, 30])
                    stops.append(dict(platform=q, arrive=now, depart=now + dwell))
                    if i < len(hops):
                        now += dwell + hops[i]
                trips.append(dict(id=f"L{line}{sense}{k}", line=f"L{line}", stops=stops))
                t += r.randint(4, 15) * 60
    r.shuffle(trips)
    demand = []
    for o in S:
        for d in S:
            if o != d and r.random() < .7:
                demand.append(dict(id=f"{o}>{d}", origin=o, destination=d, depart=8 * 3600 + r.choice([0, 600]),
                                   riders=r.randint(1, 50), source="made up"))
    if not demand:
        demand.append(dict(id="x", origin=S[0], destination=S[1], depart=8 * 3600, riders=1, source="made up"))
    return dict(name=f"random {seed}", made_up=True,
                settings=dict(change_seconds=60, max_journey_minutes=r.choice([25, 45, 180])),
                stations=[dict(id=s, name=s, x=i, y=0) for i, s in enumerate(S)], nodes=nodes, links=links,
                elevators=elevs, trips=trips, demand=demand, outages=[])


def random_state(raw, r, p=.35):
    return frozenset(e["id"] for e in raw["elevators"] if e["status"] == "proposed" or r.random() < p)
