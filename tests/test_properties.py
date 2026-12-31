"""Rules that must hold on any network, checked on random ones, plus agreement with the independent oracle."""
import copy
import random
import unittest

from accessworks.model import network_from_dict
from accessworks.router import Router
from fixtures.gridport import make_city, periods
from tests.oracle import Oracle, best_set
from tests.smallnets import make, random_state

SEEDS = range(120)


def usable_sets(raw, state, link_ids):
    links = {l["id"]: l for l in raw["links"]}
    for i in link_ids:
        l = links[i]
        yield l["kind"] not in ("stairs", "unknown") and (l["elevator"] is None or l["elevator"] not in state)


class Routing(unittest.TestCase):
    def test_agrees_with_oracle(self):
        seen = {"accessible": 0, "impossible": 0, "unknown": 0}
        for seed in SEEDS:
            raw, r = make(seed), random.Random(seed)
            router, oracle = Router(network_from_dict(raw)), Oracle(raw)
            for _ in range(4):
                s = random_state(raw, r)
                res = router.evaluate(s)
                for d in raw["demand"]:
                    want = oracle.answer(d, s)
                    seen[want[0]] += 1
                    self.assertEqual((res.status[d["id"]], res.minutes[d["id"]]), want, (seed, d["id"], sorted(s)))
        self.assertGreater(min(seen.values()), 200, seen)  # the test must exercise every status

    def test_answers_do_not_depend_on_what_was_asked_before(self):
        # The router reuses arrival times from states with more elevators out; a fresh router cannot.
        nets = [(make(seed), 6, 6) for seed in range(60)] + [(make_city(seed), 30, 8) for seed in (300, 301, 302)]
        changed = 0
        for raw, most, steps in nets:
            r, net = random.Random(1), network_from_dict(raw)
            ids = sorted(e["id"] for e in raw["elevators"])
            state, warm = frozenset(r.sample(ids, min(most, len(ids)))), Router(net)
            before = warm.evaluate(state).arrive.tolist()
            for _ in range(steps):
                state -= frozenset(r.sample(sorted(state), min(len(state), r.choice((1, 1, 2)))))
                got = warm.evaluate(state).arrive.tolist()
                self.assertEqual(got, Router(net).evaluate(state).arrive.tolist())
                changed += got != before
                before = got
        self.assertGreater(changed, 40)

    def test_a_route_is_never_reused_where_it_does_not_work(self):
        # Two routes of equal length through different elevators, and a slower third way.
        checked = 0
        for seed in SEEDS:
            raw, r = make(seed), random.Random(seed)
            # Twin every elevator: the same journey time through another machine.
            for e in list(raw["elevators"]):
                raw["elevators"].append(dict(e, id=e["id"] + "-twin"))
            for l in list(raw["links"]):
                if l["elevator"]:
                    raw["links"].append(dict(l, id=l["id"] + "-twin", elevator=l["elevator"] + "-twin"))
            router = Router(network_from_dict(raw))
            for _ in range(6):
                s = random_state(raw, r)
                result = router.evaluate(s)
                for d in raw["demand"]:
                    t = router.trace(d["id"], s)
                    if t:
                        self.assertTrue(all(usable_sets(raw, s, t["links"])), (seed, d["id"]))
                        last = t["legs"][-1]["arrive"] if t["legs"] else d["depart"]
                        self.assertEqual((last - d["depart"]) / 60, result.minutes[d["id"]], (seed, d["id"]))
                        checked += 1
        self.assertGreater(checked, 500)

    def test_repair_never_makes_any_journey_worse(self):
        order = {"impossible": 0, "unknown": 1, "accessible": 2}
        for seed in SEEDS:
            raw, r = make(seed), random.Random(seed)
            router = Router(network_from_dict(raw))
            s = random_state(raw, r, .6)
            for e in sorted(s):
                a, b = router.evaluate(s), router.evaluate(s - {e})
                for d in a.status:
                    self.assertGreaterEqual(order[b.status[d]], order[a.status[d]], (seed, e, d))
                    if a.minutes[d] is not None:
                        self.assertLessEqual(b.minutes[d], a.minutes[d], (seed, e, d))

    def test_traces_are_real_journeys(self):
        rides = 0
        for seed in SEEDS:
            raw, r = make(seed), random.Random(seed)
            router, s = Router(network_from_dict(raw)), random_state(raw, r, .2)
            res = router.evaluate(s)
            trips = {t["id"]: t for t in raw["trips"]}
            links = {l["id"]: l for l in raw["links"]}
            st = {n["id"]: n for n in raw["nodes"]}
            for d in raw["demand"]:
                t = router.trace(d["id"], s)
                if res.status[d["id"]] != "accessible":
                    self.assertIsNone(t)
                    continue
                self.assertEqual(t["minutes"], res.minutes[d["id"]])
                self.assertTrue(all(usable_sets(raw, s, t["links"])))
                self.assertEqual([links[i]["elevator"] for i in t["links"] if links[i]["elevator"]], t["elevators"])
                self.assertEqual(t["relies_on_inferred"], any(links[i]["evidence"] == "inferred" for i in t["links"]))
                now, at, prev = d["depart"], {n for n in st if st[n]["station"] == d["origin"] and st[n]["kind"] == "street"}, None
                for leg in t["legs"]:
                    self.assertGreaterEqual(leg["depart"], now)
                    if leg["type"] == "walk":
                        for i in leg["links"]:
                            a, b = links[i]["from"], links[i]["to"]
                            at = {y for x, y in ((a, b), (b, a)) if x in at}
                            self.assertTrue(at, (seed, d["id"]))
                        self.assertEqual(leg["arrive"] - leg["depart"], sum(links[i]["seconds"] for i in leg["links"]))
                    else:
                        rides += 1
                        self.assertIn(leg["from"], at)
                        if prev == "ride":
                            self.assertGreaterEqual(leg["depart"], now + 60)
                        stops = trips[leg["trip"]]["stops"]
                        i = [k for k, x in enumerate(stops) if x["platform"] == leg["from"] and x["depart"] == leg["depart"]]
                        j = [k for k, x in enumerate(stops) if x["platform"] == leg["to"] and x["arrive"] == leg["arrive"]]
                        self.assertTrue(any(a < b for a in i for b in j))
                        at = {leg["to"]}
                    now, prev = leg["arrive"], leg["type"]
                self.assertEqual(now, t["arrive"])
                self.assertTrue(any(st[n]["station"] == d["destination"] and st[n]["kind"] == "street" for n in at))
        self.assertGreater(rides, 300)

    def test_order_of_the_file_does_not_matter(self):
        for seed in range(30):
            raw = make(seed)
            s = random_state(raw, random.Random(seed))
            other = copy.deepcopy(raw)
            for k in ("nodes", "links", "trips", "demand", "elevators", "stations"):
                random.Random(seed + 1).shuffle(other[k])
            a, b = (Router(network_from_dict(x)).evaluate(s) for x in (raw, other))
            self.assertEqual((a.status, a.minutes), (b.status, b.minutes))

    def test_demand_cannot_change_a_route(self):
        raw = make(5)
        one = dict(raw, demand=raw["demand"][:1])
        i, s = raw["demand"][0]["id"], random_state(raw, random.Random(1))
        self.assertEqual(Router(network_from_dict(raw)).evaluate(s).status[i],
                         Router(network_from_dict(one)).evaluate(s).status[i])


class Optimizing(unittest.TestCase):
    def problems(self, seeds):
        from accessworks.optimize import Problem
        from accessworks.replay import Slot
        for seed in seeds:
            raw, r = make(seed), random.Random(seed)
            states = []
            for dep in sorted({d["depart"] for d in raw["demand"]}):
                for _ in range(2):
                    s = random_state(raw, r, .5)
                    if (dep, s) not in [x[:2] for x in states]:
                        states.append((dep, s, r.randint(1, 5)))
            cands = sorted(set().union(*(s for _, s, _ in states)))
            if not 2 <= len(cands) <= 9:
                continue
            yield seed, raw, states, cands, Problem(Router(network_from_dict(raw)),
                                                    [Slot(a, b, c, ()) for a, b, c in states])

    def test_exact_matches_plain_enumeration(self):
        n = 0
        for seed, raw, states, cands, p in self.problems(range(60)):
            costs = {e["id"]: e["cost"] for e in raw["elevators"]}
            self.assertEqual(p.candidates, cands)
            for budget in (2, 4):
                pick, restored, minutes = best_set(raw, states, cands, costs, budget)
                got = p.exact(budget)
                self.assertEqual(got.chosen, pick, (seed, budget))
                self.assertAlmostEqual(got.value.restored, restored)
                self.assertAlmostEqual(got.value.minutes_saved, minutes)
                self.assertLessEqual(got.cost, budget)
                n += restored > 0
        self.assertGreater(n, 20)

    def test_no_method_beats_exact_or_the_budget(self):
        from accessworks.baselines import busiest_station, hours_times_riders, longest_outage, random_mean
        for seed, raw, states, cands, p in self.problems(range(60)):
            best = p.exact(4)
            every = p.value(cands)
            for m in (p.greedy_single, p.greedy_bundle, busiest_station, longest_outage, hours_times_riders):
                plan = m(4) if m.__name__.startswith("greedy") else m(p, 4)
                self.assertLessEqual(plan.cost, 4)
                self.assertEqual(plan.value, p.value(plan.chosen))
                self.assertLessEqual(tuple(round(v, 6) for v in plan.value), tuple(round(v, 6) for v in best.value))
                self.assertLessEqual(plan.value.restored, every.restored + 1e-6)
            self.assertLessEqual(random_mean(p, 4, draws=20).restored, best.value.restored + 1e-6)

    def test_rows_always_sum_to_the_headline(self):
        for seed, raw, states, cands, p in self.problems(range(60)):
            for R in (cands, cands[::2], cands[1::2]):
                self.assertAlmostEqual(sum(x["restored"] for x in p.rows(R)), p.value(R).restored)

    def test_worker_processes_change_nothing(self):
        from accessworks.baselines import random_mean
        from accessworks.optimize import Problem
        from accessworks.replay import build_slots
        net = network_from_dict(make_city(300))
        slots = build_slots(net, periods()[0][:20])
        one, many = Problem(Router(net), slots), Problem(Router(net), slots, workers=2)
        self.assertEqual(many.greedy_bundle(3), one.greedy_bundle(3))
        self.assertEqual(random_mean(many, 3, 20), random_mean(one, 3, 20))
        self.assertIsNotNone(many._pool)
        many._pool.terminate()

    def test_steps_sum_to_the_total(self):
        for seed, raw, states, cands, p in self.problems(range(40)):
            plan = p.greedy_bundle(5)
            self.assertAlmostEqual(sum(s["gain"].restored for s in plan.steps), plan.value.restored)
            self.assertEqual(sorted(e for s in plan.steps for e in s["added"]), list(plan.chosen))


if __name__ == "__main__":
    unittest.main()
