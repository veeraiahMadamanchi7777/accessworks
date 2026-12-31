"""Gridport: seeded made-up cities of 36 stations, five lines and 90 days of outages.

Every constant here is a guess chosen before any method was compared, and has not been changed to suit a result.
Failures are independent of ridership. Real systems may differ in ways that matter, so a win here is a check that
the method works as intended, not evidence about New York.
"""
import random
from datetime import datetime, timedelta

START = datetime(2030, 1, 1)
DAYS, TRAIN_DAYS = 90, 60
DEPARTS = (8 * 3600 + 7 * 60, 17 * 3600 + 37 * 60)


def make_city(seed):
    r = random.Random(f"gridport-{seed}")
    # three north-south lines of 8 stations crossed by two east-west lines of 9: 24 + 18 - 6 shared = 36
    at, lines = {}, {}
    for v, x in enumerate((2, 6, 10)):
        lines[f"V{v + 1}"] = [(x, y) for y in range(8)]
    for h, y in enumerate((2, 5)):
        lines[f"H{h + 1}"] = [(x, y) for x in (0, 1, 2, 4, 6, 8, 10, 11, 12)]
    for pts in lines.values():
        for p in pts:
            at.setdefault(p, f"S{len(at) + 1:02d}")
    serving = {s: [l for l, pts in lines.items() if p in pts] for p, s in at.items()}
    where = {s: p for p, s in at.items()}
    nodes, links, elevs, plat = [], [], [], {}

    def link(a, b, kind, st, secs, evidence="documented"):
        def one(e):
            links.append(dict(id=f"{a}~{b}" + (f"~{e}" if e else ""), **{"from": a, "to": b}, kind=kind, seconds=secs,
                              elevator=e, evidence=evidence, source="made up"))
        if kind != "elevator":
            return one(None)
        for _ in range(2 if r.random() < .15 else 1):  # 15% of shafts have a twin
            e = f"{st}-{sum(x['station'] == st for x in elevs) + 1}"
            elevs.append(dict(id=e, station=st, status="existing", cost=1,
                              label=f"{a.split('.')[1]} to {b.split('.', 1)[1]}", source="made up"))
            one(e)

    for s, ls in serving.items():
        street = f"{s}.street"
        nodes.append(dict(id=street, station=s, kind="street"))
        roll, big = r.random(), len(ls) > 1
        access = "stairs" if roll < (.2 if big else .4) else "unknown" if roll < (.2 if big else .4) + .05 else "elevator"
        shape = "deep" if big else r.choices(["island", "mezz-island", "sides", "mezz-sides"], [25, 30, 25, 20])[0]
        hub = street
        if shape in ("deep", "mezz-island", "mezz-sides"):
            hub = f"{s}.mezzanine"
            nodes.append(dict(id=hub, station=s, kind="mezzanine"))
            link(street, hub, access, s, 90, "unknown" if access == "unknown" else "documented")
        for l in ls:
            island = shape in ("island", "mezz-island") or (big and r.random() < .5)
            for side in ("",) if island else ("+", "-"):
                p = f"{s}.{l}{side}"
                nodes.append(dict(id=p, station=s, kind="platform", label=f"line {l}{side}"))
                link(hub, p, access, s, 90, "unknown" if access == "unknown" else "documented")
                for d in side or "+-":
                    plat[s, l, d] = p
    trips = []
    for l, pts in lines.items():
        off = r.randrange(0, 480, 60)
        for d, path in (("+", pts), ("-", pts[::-1])):
            for dep in DEPARTS:
                for k in range(-2, 22):  # every 8 minutes around each departure time
                    t, stops = dep - dep % 480 + off + k * 480, []
                    for i, p in enumerate(path):
                        if i:
                            t += 90 + 45 * (abs(p[0] - path[i - 1][0]) + abs(p[1] - path[i - 1][1]))
                        stops.append(dict(platform=plat[at[p], l, d], arrive=t, depart=t + 20))
                        t += 20
                    trips.append(dict(id=f"{l}{d}{dep}{k:+d}", line=l, stops=stops))
    weight = {s: r.lognormvariate(0, .8) * (2 if len(ls) > 1 else 1) for s, ls in serving.items()}
    demand = []
    for dep in DEPARTS:
        for a in serving:
            for b in serving:
                if a != b:
                    dist = abs(where[a][0] - where[b][0]) + abs(where[a][1] - where[b][1])
                    n = round(40 * weight[a] * weight[b] * r.uniform(.5, 1.5) / (1 + dist / 6))
                    if n:
                        demand.append(dict(id=f"{a}>{b}@{dep}", origin=a, destination=b, depart=dep, riders=n,
                                           source="made up"))
    outages = []
    for e in elevs:
        t, rate = 0.0, r.lognormvariate(-3.6, .9)  # failures per day; varies a lot between machines
        if r.random() < .08:  # a long planned closure
            a = r.uniform(-20, 80)
            spans = [(max(a, 0), a + r.uniform(30, 100))]
        else:
            spans = []
            while (t := t + r.expovariate(rate)) < DAYS:
                n = r.lognormvariate(-.2, 1.1)  # days out
                spans.append((t, t + n))
                t += n
        for a, b in spans:
            still = b >= DAYS
            outages.append(dict(id=f"o{len(outages) + 1}", elevator=e["id"],
                                start=(START + timedelta(minutes=round(a * 1440))).isoformat(),
                                end=None if still else (START + timedelta(minutes=round(b * 1440) + 1)).isoformat(),
                                end_kind="open" if still else r.choice(["confirmed", "notice_removed"]), source="made up"))
    return dict(name=f"Gridport {seed}", made_up=True, settings=dict(change_seconds=60, max_journey_minutes=120),
                stations=[dict(id=s, name=f"Station {s[1:]}", x=p[0], y=p[1]) for s, p in where.items()],
                nodes=nodes, links=links, elevators=elevs, trips=trips, demand=demand, outages=outages)


def periods():
    d = [(START + timedelta(days=i)).date() for i in range(DAYS)]
    return d[:TRAIN_DAYS], d[TRAIN_DAYS:]
