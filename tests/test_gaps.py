"""Added after breaking the code on purpose showed these rules were not being checked."""
import copy
import json
import random
import unittest
from datetime import date
from pathlib import Path

from accessworks.impact import outage_impact
from accessworks.model import network_from_dict
from accessworks.optimize import Problem
from accessworks.replay import Slot, build_slots
from accessworks.router import Router
from tests.smallnets import make, random_state

RAW = json.loads((Path(__file__).parent.parent / "fixtures" / "harbor.json").read_text())


class Gaps(unittest.TestCase):
    def test_lost_and_became_unknown_are_kept_apart(self):
        raw = copy.deepcopy(RAW)
        # an undocumented passage beside Anchor Quay's first lift: with A1 out, its 250 riders become unknown, not lost
        raw["links"].append({"id": "A.x", "from": "A.street", "to": "A.mezz", "kind": "unknown", "seconds": 120,
                             "elevator": None, "evidence": "unknown", "source": "made up"})
        r = Router(network_from_dict(raw))
        i = outage_impact(r, {"G9", "A1", "E1"})  # A-D 100, D-A 90 unknown; A-E 60 and E-F 10 lost through E1
        self.assertEqual((i.became_unknown, i.lost), (190, 70))
        self.assertEqual({x["demand"] for x in i.rows if x["effect"] == "became_unknown"}, {"A-D", "D-A"})

    def test_outage_covers_its_start_but_not_its_end(self):
        raw = copy.deepcopy(RAW)
        raw["outages"] = [dict(id="o", elevator="A1", start="2030-01-02T08:00:00", end="2030-01-04T08:00:00",
                               end_kind="confirmed", source="made up")]
        slots = build_slots(network_from_dict(raw), [date(2030, 1, d) for d in (1, 2, 3, 4)])
        self.assertEqual({d.day for s in slots if "A1" in s.state for d in s.dates}, {2, 3})

    def test_greedy_single_is_really_greedy(self):
        checked = 0
        for seed in range(60):
            raw, r = make(seed), random.Random(seed)
            dep = raw["demand"][0]["depart"]
            p = Problem(Router(network_from_dict(raw)), [Slot(dep, random_state(raw, r, .7), 2, ())])
            for budget in (3, 6):
                chosen, left, want = [], float(budget), []
                while True:
                    base, best = p.value(chosen), None
                    for e in p.candidates:
                        if e in chosen or p.costs[e] > left:
                            continue
                        v = p.value([*chosen, e])
                        g = (round((v.restored - base.restored) / p.costs[e], 9),
                             round((v.minutes_saved - base.minutes_saved) / p.costs[e], 9))
                        if g > (0, 0) and (best is None or (-g[0], -g[1], p.costs[e], e) < best):
                            best = (-g[0], -g[1], p.costs[e], e)
                    if best is None:
                        break
                    chosen.append(best[3])
                    left -= best[2]
                got = p.greedy_single(budget)
                self.assertEqual([s["added"][0] for s in got.steps], chosen, (seed, budget))
                checked += len(chosen) > 1
        self.assertGreater(checked, 20)

    def test_nothing_is_paid_for_twice(self):
        for seed in range(60):
            raw, r = make(seed), random.Random(seed)
            dep = raw["demand"][0]["depart"]
            p = Problem(Router(network_from_dict(raw)), [Slot(dep, random_state(raw, r, .7), 2, ())])
            for plan in (p.greedy_bundle(8), p.greedy_single(8)):
                added = [e for s in plan.steps for e in s["added"]]
                self.assertEqual(len(added), len(set(added)))
                self.assertAlmostEqual(plan.cost, sum(p.costs[e] for e in set(added)))


if __name__ == "__main__":
    unittest.main()
