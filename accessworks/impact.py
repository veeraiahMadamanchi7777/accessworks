"""Outage impact against the baseline state."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from accessworks.router import ACCESSIBLE, IMPOSSIBLE, UNKNOWN, Router


@dataclass(frozen=True)
class Impact:
    lost: float
    became_unknown: float
    extra_rider_minutes: float
    not_accessible_before: float
    rows: list


def outage_impact(router: Router, state) -> Impact:
    net = router.net
    before = router.evaluate(net.baseline_state)
    after = router.evaluate(state)
    riders = np.fromiter((d.riders for d in net.demand), dtype=np.float64, count=len(net.demand))
    departs = np.fromiter((d.depart for d in net.demand), dtype=np.int32, count=len(net.demand))

    was_ok = before.codes == ACCESSIBLE
    now_ok = after.codes == ACCESSIBLE
    lost_mask = was_ok & (after.codes == IMPOSSIBLE)
    unknown_mask = was_ok & (after.codes == UNKNOWN)
    both_ok = was_ok & now_ok
    extra = np.zeros(len(net.demand), dtype=np.float64)
    extra[both_ok] = (after.arrive[both_ok].astype(np.float64) - before.arrive[both_ok].astype(np.float64)) / 60.0

    lost = float(riders[lost_mask].sum())
    became_unknown = float(riders[unknown_mask].sum())
    extra_rider_minutes = float((riders[both_ok] * extra[both_ok]).sum())
    not_accessible_before = float(riders[~was_ok].sum())

    rows = []
    affected = np.flatnonzero(lost_mask | unknown_mask | (both_ok & (extra > 0)))
    for i in affected.tolist():
        d = net.demand[i]
        minutes_before = (int(before.arrive[i]) - int(departs[i])) / 60.0
        if lost_mask[i]:
            effect, minutes_after = "lost", None
        elif unknown_mask[i]:
            effect, minutes_after = "became_unknown", None
        else:
            effect = "extra_minutes"
            minutes_after = (int(after.arrive[i]) - int(departs[i])) / 60.0
        rows.append(
            {
                "demand": d.id,
                "riders": d.riders,
                "effect": effect,
                "minutes_before": minutes_before,
                "minutes_after": minutes_after,
            }
        )
    return Impact(lost, became_unknown, extra_rider_minutes, not_accessible_before, rows)
