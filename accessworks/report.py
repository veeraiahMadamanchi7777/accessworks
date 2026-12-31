"""Build a planning report from a network and a period of dates."""

from __future__ import annotations

import csv
import json
from datetime import date, datetime
from pathlib import Path

from accessworks.baselines import busiest_station, hours_times_riders, longest_outage, random_mean
from accessworks.model import Network
from accessworks.optimize import Problem
from accessworks.replay import build_slots
from accessworks.router import ACCESSIBLE, IMPOSSIBLE, UNKNOWN, Router

PAGE = Path(__file__).with_name("page.html")
HTML_ROWS = 40


def _as_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _json_ready(value):
    if isinstance(value, dict):
        return {str(k): _json_ready(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(v) for v in value]
    if isinstance(value, float):
        return float(value)
    if hasattr(value, "item"):
        return value.item()
    return value


def _station_name(net: Network) -> dict[str, str]:
    return {s.id: s.name for s in net.stations}


def _days_out(slots, elevator: str) -> int:
    days = 0
    for slot in slots:
        if elevator in slot.state:
            days += slot.days
    return days


def _row_key(row) -> tuple:
    return (row["demand"], row["depart"], tuple(row["dates"]), row["days"])


def _decorate_row(row, names, demand_by_id) -> dict:
    demand = demand_by_id[row["demand"]]
    out = dict(row)
    out["origin_name"] = names.get(demand.origin, demand.origin)
    out["destination_name"] = names.get(demand.destination, demand.destination)
    out["dates"] = list(row["dates"])
    out["needs"] = list(row["needs"])
    out["outages"] = list(row["outages"])
    out["outage_end_kinds"] = list(row["outage_end_kinds"])
    out["links"] = list(row["links"])
    out["evidence"] = list(row["evidence"])
    return out


def _greedy_for_budgets(problem: Problem, budget: int) -> dict[int, object]:
    full = problem.greedy_bundle(budget)
    plans = {budget: full}
    prefix_ok = True
    for b in range(1, budget):
        if prefix_ok:
            steps = []
            spent = 0.0
            for step in full.steps:
                if spent + step["cost"] <= b + 1e-9:
                    steps.append(step)
                    spent += step["cost"]
                else:
                    break
            chosen = []
            for step in steps:
                chosen.extend(step["added"])
            # Confirm the prefix is what greedy would pick at this budget.
            actual = problem.greedy_bundle(b)
            prefix_ids = tuple(sorted(chosen))
            if prefix_ids == actual.chosen and len(steps) == len(actual.steps):
                plans[b] = actual
                continue
            prefix_ok = False
            plans[b] = actual
        else:
            plans[b] = problem.greedy_bundle(b)
    return plans


def _new_rows(before_rows, after_rows):
    seen = {_row_key(r) for r in before_rows}
    return [r for r in after_rows if _row_key(r) not in seen]


def _totals(router: Router, slots, days: int) -> dict:
    net = router.net
    baseline = router.evaluate(net.baseline_state)
    riders_one_day = sum(d.riders for d in net.demand)
    accessible = 0.0
    impossible = 0.0
    unknown = 0.0
    lost = 0.0
    demand_index = {d.id: i for i, d in enumerate(net.demand)}
    for i, demand in enumerate(net.demand):
        weight = demand.riders * days
        code = int(baseline.codes[i])
        if code == ACCESSIBLE:
            accessible += weight
        elif code == IMPOSSIBLE:
            impossible += weight
        else:
            unknown += weight
    by_depart = {}
    for slot in slots:
        by_depart.setdefault(slot.depart, []).append(slot)
    for demand in net.demand:
        i = demand_index[demand.id]
        if int(baseline.codes[i]) != ACCESSIBLE:
            continue
        for slot in by_depart.get(demand.depart, []):
            if not router.evaluate(slot.state).ok[i]:
                lost += demand.riders * slot.days
    return {
        "riders": riders_one_day * days,
        "accessible_when_all_work": accessible,
        "not_accessible_even_then": impossible,
        "unknown_even_then": unknown,
        "lost": lost,
    }


def _step_free_kind(router: Router, station_id: str) -> str:
    """Whether a station has a documented step-free way when every elevator works."""
    net = router.net
    streets = [n.id for n in net.nodes if n.station == station_id and n.kind == "street"]
    platforms = [n.id for n in net.nodes if n.station == station_id and n.kind == "platform"]
    if not streets or not platforms:
        return "none"
    # Cautious: unknown and stairs unusable; all elevators available.
    known = _reachable(net, streets, optimistic=False)
    if any(p in known for p in platforms):
        return "documented"
    if any(p in _reachable(net, streets, optimistic=False, proposed=True) for p in platforms):
        return "proposed"
    hoped = _reachable(net, streets, optimistic=True)
    if any(p in hoped for p in platforms):
        return "unknown"
    return "none"


def _reachable(net: Network, starts, optimistic: bool, proposed: bool = False) -> set[str]:
    adj = {}
    for link in net.links:
        if link.kind == "stairs":
            continue
        if link.kind == "unknown" and not optimistic:
            continue
        if link.elevator in net.baseline_state and not proposed:
            continue
        adj.setdefault(link.from_id, []).append(link.to)
        adj.setdefault(link.to, []).append(link.from_id)
    seen = set(starts)
    stack = list(starts)
    while stack:
        cur = stack.pop()
        for nxt in adj.get(cur, ()):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return seen


def _station_stats(router: Router, slots, days: int) -> list[dict]:
    net = router.net
    baseline = router.evaluate(net.baseline_state)
    riders = {s.id: 0.0 for s in net.stations}
    base_ok = {s.id: 0.0 for s in net.stations}
    lost = {s.id: 0.0 for s in net.stations}
    demand_index = {d.id: i for i, d in enumerate(net.demand)}
    by_depart = {}
    for slot in slots:
        by_depart.setdefault(slot.depart, []).append(slot)
    for demand in net.demand:
        riders[demand.origin] += demand.riders * days
        riders[demand.destination] += demand.riders * days
        i = demand_index[demand.id]
        if int(baseline.codes[i]) != ACCESSIBLE:
            continue
        touch = (demand.origin, demand.destination)
        for sid in touch:
            base_ok[sid] += demand.riders * days
        for slot in by_depart.get(demand.depart, []):
            if not router.evaluate(slot.state).ok[i]:
                for sid in touch:
                    lost[sid] += demand.riders * slot.days
    out = []
    for station in net.stations:
        share = (lost[station.id] / base_ok[station.id]) if base_ok[station.id] else 0.0
        out.append(
            {
                "id": station.id,
                "name": station.name,
                "x": station.x,
                "y": station.y,
                "riders": riders[station.id],
                "baseline_accessible": base_ok[station.id],
                "lost": lost[station.id],
                "lost_share": share,
                "step_free": _step_free_kind(router, station.id),
            }
        )
    return out


def _lines(net: Network) -> list[dict]:
    node_station = {n.id: n.station for n in net.nodes}
    best = {}
    for trip in net.trips:
        seq = []
        for stop in trip.stops:
            sid = node_station.get(stop.platform)
            if sid and (not seq or seq[-1] != sid):
                seq.append(sid)
        if len(seq) < 2:
            continue
        prev = best.get(trip.line)
        if prev is None or len(seq) > len(prev):
            best[trip.line] = seq
    return [{"id": line, "name": line, "stations": seq} for line, seq in sorted(best.items())]


def _caveats(net: Network, totals: dict, plan_rows: list[dict]) -> list[str]:
    caveats = [
        "Ridership counts all riders. It is only a stand-in for disabled riders' demand, which is not measured here.",
        "This is a planning tool, not travel advice.",
    ]
    if net.made_up:
        caveats.append("This network is made-up. The numbers say nothing about a real city.")
    if any(o.end_kind == "notice_removed" for o in net.outages):
        caveats.append(
            "Some outages end when a notice was removed. A removed notice does not prove the elevator was repaired."
        )
    inferred = sum(r["restored"] for r in plan_rows if r.get("relies_on_inferred"))
    if inferred:
        caveats.append(
            f"{_fmt_num(inferred)} restored journeys rely on a path that was inferred, not documented."
        )
    if totals["unknown_even_then"]:
        caveats.append(
            f"{_fmt_num(totals['unknown_even_then'])} journeys have unknown accessibility. Unknown is not counted as restored or as lost for certain."
        )
    return caveats + list(net.notes)


def _fmt_num(value: float) -> str:
    if abs(value - round(value)) < 1e-6:
        return f"{int(round(value)):,}"
    return f"{value:,.0f}"


def build_report(net: Network, dates, budget) -> dict:
    dates = [_as_date(d) for d in dates]
    if not dates:
        raise ValueError("the period has no dates")
    budget = int(budget)
    if budget < 1:
        raise ValueError("budget must be at least 1")
    days = len(dates)
    router = Router(net)
    slots = build_slots(net, dates)
    large = len(net.demand) > 20_000
    problem = Problem(router, slots, workers=4 if large else 1)
    draws = 20 if large else 200
    names = _station_name(net)
    demand_by_id = {d.id: d for d in net.demand}
    elev_by_id = {e.id: e for e in net.elevators}
    greedy_plans = _greedy_for_budgets(problem, budget)
    n_cand = len(problem.candidates)
    totals = _totals(router, slots, days)

    plans = []
    full_rows = []
    rows_of = {}
    for b in range(1, budget + 1):
        plan = greedy_plans[b]
        steps_out = []
        chosen_so_far = []
        prev_rows = []
        for rank, step in enumerate(plan.steps, start=1):
            added = tuple(step["added"])
            chosen_so_far.extend(added)
            key = frozenset(chosen_so_far)
            if key not in rows_of:  # smaller budgets usually repeat the first steps of larger ones
                rows_of[key] = problem.rows(key)
            after_rows = rows_of[key]
            new_rows = [_decorate_row(r, names, demand_by_id) for r in _new_rows(prev_rows, after_rows)]
            prev_rows = after_rows
            earlier = frozenset(chosen_so_far) - frozenset(added)
            alone = {}
            for elev in added:
                gain = problem.value(earlier | {elev}).restored - problem.value(earlier).restored
                alone[elev] = gain
            together = False
            if len(added) > 1:
                step_gain = step["gain"].restored if hasattr(step["gain"], "restored") else step["gain"][0]
                together = all(alone[e] < step_gain - 1e-9 for e in added)
            elevators = []
            for elev in added:
                rec = elev_by_id[elev]
                elevators.append(
                    {
                        "id": rec.id,
                        "station": rec.station,
                        "station_name": names.get(rec.station, rec.station),
                        "label": rec.label,
                        "status": rec.status,
                        "days_out": _days_out(slots, rec.id),
                    }
                )
            gain = step["gain"]
            steps_out.append(
                {
                    "rank": rank,
                    "elevators": elevators,
                    "restored": float(gain.restored),
                    "minutes_saved": float(gain.minutes_saved),
                    "together": together,
                    "alone": {k: float(v) for k, v in alone.items()},
                    "rows": new_rows,
                }
            )
        comparison = {
            "accessworks": float(plan.value.restored),
            "busiest_station": float(busiest_station(problem, b).value.restored),
            "longest_outage": float(longest_outage(problem, b).value.restored),
            "hours_times_riders": float(hours_times_riders(problem, b).value.restored),
            "random": float(random_mean(problem, b, draws).restored),
            "exact": None if n_cand > 20 else float(problem.exact(b).value.restored),
        }
        plans.append(
            {
                "budget": b,
                "steps": steps_out,
                "chosen": list(plan.chosen),
                "cost": float(plan.cost),
                "restored": float(plan.value.restored),
                "minutes_saved": float(plan.value.minutes_saved),
                "comparison": comparison,
            }
        )
        if b == budget:
            full_rows = [row for step in steps_out for row in step["rows"]]

    elevators = []
    for rec in net.elevators:
        elevators.append(
            {
                "id": rec.id,
                "station": rec.station,
                "station_name": names.get(rec.station, rec.station),
                "label": rec.label,
                "status": rec.status,
                "cost": rec.cost,
                "days_out": _days_out(slots, rec.id),
            }
        )

    start, end = min(dates), max(dates)
    rep = {
        "name": net.name,
        "made_up": bool(net.made_up),
        "period": {"from": start.isoformat(), "to": end.isoformat(), "days": days},
        "budget": budget,
        "random_draws": draws,
        "caveats": _caveats(net, totals, full_rows),
        "totals": totals,
        "plans": plans,
        "stations": _station_stats(router, slots, days),
        "lines": _lines(net),
        "elevators": elevators,
    }
    return _json_ready(rep)


def _page_payload(rep: dict) -> dict:
    payload = json.loads(json.dumps(rep))
    for plan in payload["plans"]:
        for step in plan["steps"]:
            rows = list(step["rows"])
            rows.sort(key=lambda r: (-float(r["restored"]), r["demand"]))
            if len(rows) > HTML_ROWS:
                kept = rows[:HTML_ROWS]
                rest = rows[HTML_ROWS:]
                step["rows"] = kept
                step["more_rows"] = len(rest)
                step["more_journeys"] = sum(float(r["restored"]) for r in rest)
            else:
                step["more_rows"] = 0
                step["more_journeys"] = 0
    return payload


def _inject(template: str, payload: dict) -> str:
    blob = json.dumps(payload, ensure_ascii=False)
    blob = blob.replace("</", "<\\/")
    marker = '<script type="application/json" id="plan-data"></script>'
    filled = f'<script type="application/json" id="plan-data">{blob}</script>'
    if marker not in template:
        raise ValueError("page template is missing the data slot")
    return template.replace(marker, filled, 1)


def write_report(rep: dict, folder) -> None:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "plan.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    csv_path = folder / "plan.csv"
    fieldnames = [
        "budget",
        "rank",
        "elevators",
        "step_restored",
        "demand",
        "origin",
        "origin_name",
        "destination",
        "destination_name",
        "riders",
        "days",
        "depart",
        "restored",
        "status_before",
        "needs",
        "outages",
        "links",
        "evidence",
        "relies_on_inferred",
        "minutes_after",
    ]
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for plan in rep["plans"]:
            for step in plan["steps"]:
                elev = " ".join(e["id"] for e in step["elevators"])
                if not step["rows"]:
                    writer.writerow(
                        {
                            "budget": plan["budget"],
                            "rank": step["rank"],
                            "elevators": elev,
                            "step_restored": step["restored"],
                        }
                    )
                for row in step["rows"]:
                    writer.writerow(
                        {
                            "budget": plan["budget"],
                            "rank": step["rank"],
                            "elevators": elev,
                            "step_restored": step["restored"],
                            "demand": row["demand"],
                            "origin": row["origin"],
                            "origin_name": row.get("origin_name", ""),
                            "destination": row["destination"],
                            "destination_name": row.get("destination_name", ""),
                            "riders": row["riders"],
                            "days": row["days"],
                            "depart": row["depart"],
                            "restored": row["restored"],
                            "status_before": row.get("status_before", ""),
                            "needs": " ".join(row.get("needs") or []),
                            "outages": " ".join(row.get("outages") or []),
                            "links": " ".join(row.get("links") or []),
                            "evidence": " ".join(row.get("evidence") or []),
                            "relies_on_inferred": row.get("relies_on_inferred", ""),
                            "minutes_after": row.get("minutes_after", ""),
                        }
                    )

    template = PAGE.read_text(encoding="utf-8")
    html = _inject(template, _page_payload(rep))
    (folder / "index.html").write_text(html, encoding="utf-8")
