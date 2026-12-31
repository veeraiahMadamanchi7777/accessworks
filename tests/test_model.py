import copy
import json
import unittest
from pathlib import Path

from accessworks.model import NetworkError, network_from_dict

RAW = json.loads((Path(__file__).parent.parent / "fixtures" / "harbor.json").read_text())


class Rejects(unittest.TestCase):
    def bad(self, change, mentions):
        raw = copy.deepcopy(RAW)
        change(raw)
        with self.assertRaises(NetworkError) as e:
            network_from_dict(raw)
        self.assertIn(mentions, str(e.exception))

    def test_good_file_loads(self):
        n = network_from_dict(RAW)
        self.assertEqual(n.baseline_state, frozenset({"G9"}))
        self.assertTrue(n.made_up)

    def test_bad_files(self):
        def setter(key, i, field, value):
            return lambda raw: raw[key][i].__setitem__(field, value)
        cases = [
            (lambda r: r["elevators"].append(dict(r["elevators"][0])), "A1"),
            (setter("links", 0, "elevator", "ZZ9"), "A.l1"),
            (setter("links", 0, "elevator", None), "A.l1"),
            (setter("links", 0, "seconds", 29), "A.l1"),
            (setter("links", 0, "kind", "teleport"), "A.l1"),
            (setter("links", 0, "evidence", "probably"), "A.l1"),
            (setter("links", 0, "from", "nowhere"), "A.l1"),
            (setter("nodes", 0, "station", "Q"), "A.street"),
            (setter("demand", 0, "riders", -1), "A-D"),
            (setter("demand", 0, "riders", float("nan")), "A-D"),
            (setter("demand", 0, "destination", "A"), "A-D"),
            (setter("demand", 0, "origin", "Q"), "A-D"),
            (setter("elevators", 0, "cost", 0), "A1"),
            (setter("elevators", 0, "status", "maybe"), "A1"),
            (setter("outages", 1, "end", "2029-01-01T00:00:00"), "o-A2"),
            (setter("outages", 1, "elevator", "ZZ9"), "o-A2"),
            (setter("outages", 1, "end", None), "o-A2"),
            (setter("outages", 0, "end", "2030-02-01T00:00:00"), "o-A1"),
            (setter("outages", 0, "end_kind", "fixed"), "o-A1"),
            (lambda r: r["trips"][0]["stops"][1].__setitem__("arrive", r["trips"][0]["stops"][0]["depart"]), "Red-N-0600"),
            (lambda r: r["trips"][0]["stops"][1].__setitem__("depart", 1), "Red-N-0600"),
            (lambda r: r["trips"][0]["stops"][1].__setitem__("platform", "A.street"), "Red-N-0600")]
        for i, (change, mentions) in enumerate(cases):
            with self.subTest(case=i, mentions=mentions):
                self.bad(change, mentions)


if __name__ == "__main__":
    unittest.main()
