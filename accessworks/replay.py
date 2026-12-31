"""Turn a period of service dates into weighted elevator states."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from accessworks.model import Network


@dataclass(frozen=True)
class Slot:
    depart: int
    state: frozenset
    days: int
    dates: tuple


def _as_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value)
    raise TypeError(f"unsupported date {value!r}")


def _instant(day: date, depart: int) -> datetime:
    return datetime.combine(day, time.min) + timedelta(seconds=int(depart))


def _covers(outage, instant: datetime) -> bool:
    if instant < outage.start:
        return False
    if outage.end is None:
        return True
    return instant < outage.end


def build_slots(net: Network, dates) -> list[Slot]:
    days = [_as_date(d) for d in dates]
    departs = sorted({d.depart for d in net.demand})
    proposed = frozenset(net.baseline_state)
    merged: dict[tuple[int, frozenset], list] = {}
    order: list[tuple[int, frozenset]] = []

    for day in days:
        for depart in departs:
            instant = _instant(day, depart)
            down = set(proposed)
            for outage in net.outages:
                if _covers(outage, instant):
                    down.add(outage.elevator)
            state = frozenset(down)
            key = (depart, state)
            bucket = merged.get(key)
            if bucket is None:
                merged[key] = [1, [day]]
                order.append(key)
            else:
                bucket[0] += 1
                bucket[1].append(day)

    slots = []
    for depart, state in order:
        count, slot_dates = merged[(depart, state)]
        slots.append(Slot(depart, state, count, tuple(slot_dates)))
    return slots
