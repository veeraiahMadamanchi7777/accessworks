"""Command line for AccessWorks."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

from accessworks.impact import outage_impact
from accessworks.model import NetworkError, load_network
from accessworks.nyc import build
from accessworks.report import build_report, write_report
from accessworks.router import Router


class Parser(argparse.ArgumentParser):
    def error(self, message):
        sys.stderr.write(str(message).splitlines()[0] + "\n")
        raise SystemExit(2)


def _fail(message: str) -> None:
    sys.stderr.write(str(message).splitlines()[0] + "\n")
    raise SystemExit(2)


def _parse_date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        _fail(f"bad date {text}")
        raise


def _daterange(start: date, end: date, weekdays: bool):
    if end < start:
        _fail("the end date is before the start date")
    days = []
    cur = start
    while cur <= end:
        if not weekdays or cur.weekday() < 5:
            days.append(cur)
        cur += timedelta(days=1)
    if not days:
        _fail("the period has no dates")
    return days


def cmd_impact(args) -> None:
    path = Path(args.network)
    if not path.is_file():
        _fail(f"cannot read network {args.network}")
    try:
        net = load_network(path)
    except (OSError, json.JSONDecodeError, NetworkError) as exc:
        _fail(str(exc))
    ids = [part.strip() for part in str(args.out).split(",") if part.strip()]
    known = {e.id for e in net.elevators}
    for eid in ids:
        if eid not in known:
            _fail(f"unknown elevator {eid}")
    state = set(net.baseline_state) | set(ids)
    impact = outage_impact(Router(net), state)
    print(f"lost {impact.lost:g}")
    print(f"became unknown {impact.became_unknown:g}")
    print(f"extra rider-minutes {impact.extra_rider_minutes:g}")
    print(f"not accessible before {impact.not_accessible_before:g}")


def cmd_replay(args) -> None:
    path = Path(args.network)
    if not path.is_file():
        _fail(f"cannot read network {args.network}")
    try:
        net = load_network(path)
    except (OSError, json.JSONDecodeError, NetworkError) as exc:
        _fail(str(exc))
    try:
        budget = int(args.budget)
    except (TypeError, ValueError):
        _fail("budget must be a whole number")
        raise
    if budget < 1:
        _fail("budget must be at least 1")
    start = _parse_date(args.start)
    end = _parse_date(args.end)
    days = _daterange(start, end, args.weekdays)
    try:
        rep = build_report(net, days, budget)
        write_report(rep, Path(args.outdir))
    except (OSError, ValueError, NetworkError) as exc:
        _fail(str(exc))
    print(f"wrote plan for {rep['name']} to {args.outdir}")


def cmd_nyc(args) -> None:
    folder = Path(args.folder)
    if not folder.is_dir():
        _fail(f"cannot read folder {args.folder}")
    day = _parse_date(args.date)
    hours = []
    for part in str(args.hours).split(","):
        part = part.strip()
        if not part:
            continue
        try:
            hours.append(int(part))
        except ValueError:
            _fail(f"bad hour {part}")
    if not hours:
        _fail("need at least one hour")
    try:
        raw, report = build(folder, day, hours=tuple(hours))
    except (OSError, ValueError, KeyError) as exc:
        _fail(str(exc))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out} ({report.get('stations', 0)} stations, {report.get('trips_kept', 0)} trips)")


def main(argv=None) -> None:
    parser = Parser(prog="accessworks")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_imp = sub.add_parser("impact")
    p_imp.add_argument("network")
    p_imp.add_argument("--out", required=True)
    p_imp.set_defaults(func=cmd_impact)

    p_rep = sub.add_parser("replay")
    p_rep.add_argument("network")
    p_rep.add_argument("--from", dest="start", required=True)
    p_rep.add_argument("--to", dest="end", required=True)
    p_rep.add_argument("--budget", required=True)
    p_rep.add_argument("--outdir", required=True)
    p_rep.add_argument("--weekdays", action="store_true")
    p_rep.set_defaults(func=cmd_replay)

    p_nyc = sub.add_parser("nyc")
    p_nyc.add_argument("folder")
    p_nyc.add_argument("--date", required=True)
    p_nyc.add_argument("--hours", default="8")
    p_nyc.add_argument("--out", required=True)
    p_nyc.set_defaults(func=cmd_nyc)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
