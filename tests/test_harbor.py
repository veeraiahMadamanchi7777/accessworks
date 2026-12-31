"""Hand-worked answers for Harbor City. Working is in the comments; nothing here was read off the engine."""
import json
import unittest
from datetime import date
from pathlib import Path

from accessworks.model import load_network
from accessworks.router import Router

FILE = Path(__file__).parent.parent / "fixtures" / "harbor.json"
P = {"G9"}  # proposed, so always unavailable until built
DAYS = [date(2030, 1, d) for d in range(1, 11)]


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.net = load_network(FILE)
        cls.r = Router(cls.net)


class Journeys(Base):
    # leave 08:00. A lifts 2+2; D, F ramps 1; B, E lifts 2; C street-mezzanine 2, mezzanine-platform 2.
    def test_all_working(self):
        want = {
            "A-D": 26,  # 8:04, train 8:10, D 8:25, ramp
            "A-E": 32,  # train 8:10, E 8:30, lift
            "B-D": 16,  # 8:02, train 8:05, D 8:15, ramp
            "D-A": 24,  # 8:01, train 8:05, A 8:20, two lifts
            "D-B": 17,  # train 8:05, B 8:15, lift
            "D-C": 14,  # train 8:05, C 8:10, two lifts
            "F-C": 20,  # 8:01, train 8:10, C 8:16, two lifts
            "F-D": 26,  # C 8:16, change 4 min, Red train at 8:20 exactly, D 8:25, ramp
            "D-F": 29,  # C 8:10, change 4 min to 8:14, Blue 8:22, F 8:28, ramp
            "E-F": 39,  # 8:02, train 8:10, C 8:20, change to 8:24, Blue 8:32, F 8:38, ramp
        }
        res = self.r.evaluate(P)
        for k, v in want.items():
            self.assertEqual((k, res.status[k], res.minutes[k]), (k, "accessible", v))
        self.assertEqual((res.status["F-G"], res.minutes["F-G"]), ("impossible", None))  # stairs only
        self.assertEqual((res.status["F-H"], res.minutes["F-H"]), ("unknown", None))  # undocumented

    def test_ride_past_and_come_back(self):
        # B1 out: board south 8:05, A 8:10, need 1 min so miss 8:10, train 8:20, D 8:35, ramp
        self.assertEqual(self.r.evaluate(P | {"B1"}).minutes["B-D"], 36)
        # B2 out: ride on to A 8:20, miss 8:20, train 8:30, B 8:35, lift
        self.assertEqual(self.r.evaluate(P | {"B2"}).minutes["D-B"], 37)
        # A's lifts do not matter to someone staying on the platform there
        self.assertEqual(self.r.evaluate(P | {"B1", "A1", "A2"}).minutes["B-D"], 36)

    def test_trace_names_the_elevators_used(self):
        t = self.r.trace("A-E", P)
        self.assertEqual(t["elevators"], ["A1", "A2", "E1"])
        self.assertEqual([l["type"] for l in t["legs"]], ["walk", "ride", "walk"])
        t = self.r.trace("B-D", P | {"B1"})
        self.assertEqual(t["elevators"], ["B2"])
        self.assertEqual([(l["from"], l["to"]) for l in t["legs"] if l["type"] == "ride"],
                         [("B.south", "A.red"), ("A.red", "D.red")])
        self.assertIsNone(self.r.trace("F-H", P))
        self.assertIsNone(self.r.trace("F-G", P))

    def test_upgrade_opens_a_stairs_only_station(self):
        res = self.r.evaluate(set())  # 8:01, train 8:10, G 8:22, new lift
        self.assertEqual((res.status["F-G"], res.minutes["F-G"]), ("accessible", 24))


class Impact(Base):
    def check(self, out, lost, extra):
        from accessworks.impact import outage_impact
        i = outage_impact(self.r, P | set(out))
        self.assertEqual((i.lost, i.extra_rider_minutes, i.became_unknown), (lost, extra, 0))
        self.assertEqual(i.not_accessible_before, 50)  # F-G 30, F-H 20
        self.assertEqual(sum(x["riders"] for x in i.rows if x["effect"] == "lost"), lost)

    def test_each_outage(self):
        for out, lost, extra in [
            ([], 0, 0),
            (["A1"], 250, 0), (["A2"], 250, 0), (["A1", "A2"], 250, 0),  # A-D 100, A-E 60, D-A 90
            (["B1"], 0, 1600), (["B2"], 0, 800), (["B1", "B2"], 120, 0),  # 20 min x 80 and x 40
            (["C1"], 350, 0),            # D-C 200, F-C 150; changing trains still works
            (["C2"], 330, 0),            # D-C 200, F-D 70, D-F 50, E-F 10
            (["C3"], 0, 0), (["C4"], 0, 0), (["C3", "C4"], 280, 0),  # twins: F-C 150, F-D 70, D-F 50, E-F 10
            (["E1"], 70, 0),             # A-E 60, E-F 10
            (["A1", "A2", "B1", "C3", "E1"], 260, 1600)]:
            with self.subTest(out=out):
                self.check(out, lost, extra)


class Choosing(Base):
    def setUp(self):
        from accessworks.optimize import Problem
        from accessworks.replay import Slot
        self.Problem, self.Slot = Problem, Slot

    def one_day(self, out, **kw):
        s = self.Slot(8 * 3600, frozenset(P | set(out)), 1, (DAYS[0],))
        return self.Problem(self.r, [s], **kw)

    def test_two_lifts_on_one_path_are_worthless_alone(self):
        p = self.one_day(["A1", "A2", "B1", "C3", "E1"])
        self.assertEqual(tuple(p.value({"A1"})), (0, 0))
        self.assertEqual(tuple(p.value({"A2"})), (0, 0))
        self.assertEqual(tuple(p.value({"A1", "A2"})), (190, 0))
        self.assertEqual(tuple(p.value({"B1"})), (0, 1600))
        self.assertEqual(tuple(p.value({"A1", "A2", "E1"})), (260, 0))

    def test_exact_and_greedy(self):
        from accessworks.optimize import gap
        p = self.one_day(["A1", "A2", "B1", "C3", "E1"])
        self.assertEqual(p.exact(1).chosen, ("G9",))      # the upgrade restores F-G 30, E1 only E-F 10
        self.assertEqual(p.exact(2).chosen, ("A1", "A2"))
        self.assertEqual(p.exact(3).chosen, ("A1", "A2", "E1"))
        single = p.greedy_single(2)
        self.assertEqual((single.chosen, single.value.restored), (("E1", "G9"), 40))
        self.assertAlmostEqual(gap(p.exact(2), single), 150 / 190)
        bundle = p.greedy_bundle(2)
        self.assertEqual((bundle.chosen, bundle.value.restored), (("A1", "A2"), 190))
        self.assertEqual(gap(p.exact(2), bundle), 0)

    def test_budget_uses_costs(self):
        p = self.one_day(["A1", "A2", "E1"], costs={"A1": 2, "A2": 2, "E1": 1, "G9": 3})
        self.assertEqual(p.exact(3).chosen, ("G9",))      # 30 for 3 beats E1's 10 for 1
        self.assertEqual(p.exact(4).chosen, ("A1", "A2"))  # 190 beats E1 + G9 = 40
        self.assertEqual(p.exact(0).chosen, ())
        for m in (p.greedy_single, p.greedy_bundle):
            self.assertLessEqual(m(3).cost, 3)

    def test_baselines(self):
        from accessworks.baselines import busiest_station, longest_outage, random_mean
        p = self.one_day(["A1", "A2", "B1", "C3", "E1"])
        # riders at stations: C 350, A 250, B 120, E 70, G 30. Ties broken by id.
        b = busiest_station(p, 2)
        self.assertEqual((b.chosen, b.value.restored), (("A1", "C3"), 0))
        self.assertEqual(longest_outage(p, 2).chosen, ("A1", "A2"))  # all one day: id order
        self.assertEqual(random_mean(p, 2, draws=50, seed=1), random_mean(p, 2, draws=50, seed=1))


class Replay(Base):
    # A1 days 1-10, A2 1-5, B1 1-2, C3 1-10, E1 3-10
    def setUp(self):
        from accessworks.optimize import Problem
        from accessworks.replay import build_slots
        self.slots = build_slots(self.net, DAYS)
        self.p = Problem(self.r, self.slots)

    def test_slots(self):
        got = {(s.depart, frozenset(s.state - P)): s.days for s in self.slots}
        t = 8 * 3600
        self.assertEqual(got, {(t, frozenset({"A1", "A2", "B1", "C3"})): 2,
                               (t, frozenset({"A1", "A2", "C3", "E1"})): 3,
                               (t, frozenset({"A1", "C3", "E1"})): 5})
        self.assertTrue(all(P <= s.state and len(s.dates) == s.days for s in self.slots))

    def test_values(self):
        for R, want in [("A2", 0), ("C3", 0), ("E1", 80),       # E-F 10 x 8 days
                        ("A1", 950),                             # days 6-10: 190 x 5
                        ("A1 A2", 2020),                         # 190 x 10 + A-E 60 x days 1-2
                        ("A1 E1", 1330),                         # days 6-10: 250 x 5; E-F 80
                        ("A1 A2 E1", 2580), ("G9", 300)]:        # 250 x 10 + 80; F-G 30 x 10
            with self.subTest(R=R):
                self.assertEqual(self.p.value(set(R.split())).restored, want)
        self.assertEqual(self.p.value({"B1"}).minutes_saved, 3200)

    def test_best_plans(self):
        self.assertEqual(self.p.exact(2).chosen, ("A1", "A2"))
        self.assertEqual(self.p.exact(4).chosen, ("A1", "A2", "E1", "G9"))
        self.assertEqual(self.p.greedy_bundle(4).value.restored, 2880)

    def test_rows_add_up_and_point_to_inputs(self):
        R = {"A1", "A2", "E1"}
        rows = self.p.rows(R)
        self.assertEqual(sum(x["restored"] for x in rows), 2580)
        ids = {o["id"] for o in json.loads(FILE.read_text())["outages"]}
        demand = {d["id"]: d["riders"] for d in json.loads(FILE.read_text())["demand"]}
        for x in rows:
            self.assertEqual(x["riders"], demand[x["demand"]])
            self.assertEqual(x["restored"], x["riders"] * x["days"])
            self.assertTrue(x["outages"] and set(x["outages"]) <= ids)
            self.assertTrue(set(x["needs"]) <= R and x["needs"])
            self.assertTrue(x["links"])
            self.assertIn("relies_on_inferred", x)
        e_f = [x for x in rows if x["demand"] == "E-F"]
        self.assertEqual((sum(x["days"] for x in e_f), {o for x in e_f for o in x["outages"]}), (8, {"o-E1"}))
        # the notice for E1 merely vanished; the audit row has to carry that
        self.assertTrue(all("notice_removed" in x["outage_end_kinds"] for x in e_f))


if __name__ == "__main__":
    unittest.main()
